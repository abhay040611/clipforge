"""Operations CLI (Phase 12). Run inside the API image (or the backend venv):

    python -m app.cli bootstrap                 # after migrations: billing plans + storage bucket/CORS (idempotent)
    python -m app.cli make-admin <email>        # give an existing, verified account the admin role (audited)
    python -m app.cli backup [--every-hours 24] # pg_dump -> BACKUP_DIR (+ BACKUP_BUCKET), keep BACKUP_KEEP_DAYS
    python -m app.cli restore-check [dump]      # restore the latest dump into a scratch database and verify it
    python -m app.cli restore <dump> --into <db> # restore into an empty database (runbooks/backup-restore.md)

Passwords never go on a command line: pg_dump/pg_restore get them through the PGPASSWORD environment variable.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.core.config import get_settings


def _pg_env(db: str | None = None) -> tuple[dict, list[str]]:
    from sqlalchemy.engine import make_url
    url = make_url(get_settings().sqlalchemy_url(db=db))
    env = {**os.environ, "PGPASSWORD": url.password or ""}
    return env, ["-h", url.host or "localhost", "-p", str(url.port or 5432), "-U", url.username or "postgres"]


def bootstrap() -> dict:
    from app.billing.seed import seed
    from app.db import session as dbs
    from app.services import storage
    dbs.engine()
    with dbs._factory() as db:
        out = seed(db)
        db.commit()
    storage.ensure_bucket()
    return {"billing": out, "bucket": storage.bucket()}


def make_admin(email: str) -> dict:
    from app.api.auth import find_user
    from app.db import session as dbs
    from app.services.audit import audit
    dbs.engine()
    with dbs._factory() as db:
        u = find_user(db, email)
        if not u or u.status != "active":
            raise SystemExit("No active account with that email.")
        if not u.email_verified_at:
            raise SystemExit("Verify the account's email first.")
        old, u.role = u.role, "admin"
        audit(db, "admin.user_role", None, "user", u.id, None, old=old, new="admin", via="cli")
        db.commit()
        return {"user_id": str(u.id), "role": "admin", "was": old}


def backup_dir() -> Path:
    d = Path(os.environ.get("BACKUP_DIR", "/backups"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def backup() -> dict:
    s = get_settings()
    env, conn = _pg_env()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = backup_dir() / f"clipforge-{stamp}.dump"
    tmp = out.with_suffix(".partial")
    db = s.sqlalchemy_url().rsplit("/", 1)[1].split("?")[0]
    t0 = time.perf_counter()
    subprocess.run(["pg_dump", *conn, "-d", db, "-Fc", "--no-owner", "--no-privileges", "-f", str(tmp)], env=env,
                   check=True, capture_output=True)
    tmp.replace(out)
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    out.with_suffix(".sha256").write_text(f"{digest}  {out.name}\n", encoding="utf-8")
    info = {"file": out.name, "bytes": out.stat().st_size, "sha256": digest, "seconds": round(time.perf_counter() - t0, 2)}
    bucket = os.environ.get("BACKUP_BUCKET")
    if bucket:  # off-machine copy (a different bucket, ideally a different provider/account than the media)
        from app.services import storage
        c = storage.s3()
        try:
            c.head_bucket(Bucket=bucket)
        except Exception:  # noqa: BLE001
            c.create_bucket(Bucket=bucket)
        c.upload_file(str(out), bucket, f"db/{out.name}")
        c.upload_file(str(out.with_suffix(".sha256")), bucket, f"db/{out.name[:-5]}.sha256")
        info["uploaded"] = f"s3://{bucket}/db/{out.name}"
    info["pruned"] = prune()
    return info


def prune() -> list[str]:
    keep = float(os.environ.get("BACKUP_KEEP_DAYS", "14"))
    cutoff = time.time() - keep * 86400
    gone = []
    for p in sorted(backup_dir().glob("clipforge-*.dump")):
        if p.stat().st_mtime < cutoff:
            p.unlink()
            p.with_suffix(".sha256").unlink(missing_ok=True)
            gone.append(p.name)
    bucket = os.environ.get("BACKUP_BUCKET")
    if bucket:
        from app.services import storage
        c = storage.s3()
        limit = datetime.now(timezone.utc) - timedelta(days=keep)
        for o in c.list_objects_v2(Bucket=bucket, Prefix="db/").get("Contents", []):
            if o["LastModified"] < limit:
                c.delete_object(Bucket=bucket, Key=o["Key"])
                gone.append(o["Key"])
    return gone


# Settings newer pg_dump/pg_restore emit that an older server rejects (client 17 vs server 16 in the images). Only
# these exact SET lines are dropped; every other statement must succeed (ON_ERROR_STOP).
_NEWER_SETTINGS = (b"SET transaction_timeout = 0;",)


def restore(dump: Path, into: str) -> float:
    """pg_restore (as SQL) | drop settings the server doesn't know | psql with ON_ERROR_STOP. Returns seconds."""
    env, conn = _pg_env()
    t0 = time.perf_counter()
    sql = subprocess.run(["pg_restore", "--no-owner", "--no-privileges", "-f", "-", str(dump)], env=env, check=True,
                         capture_output=True).stdout
    lines = [ln for ln in sql.splitlines() if ln.strip() not in _NEWER_SETTINGS]
    r = subprocess.run(["psql", *conn, "-d", into, "-v", "ON_ERROR_STOP=1", "-q", "-X", "-1"], env=env,
                       input=b"\n".join(lines) + b"\n", capture_output=True)
    if r.returncode:
        raise RuntimeError(f"restore failed: {r.stderr.decode(errors='replace')[-500:]}")
    return round(time.perf_counter() - t0, 2)


def restore_check(dump: str | None = None) -> dict:
    """Restore into a scratch database, then compare it with the live database. Drops the scratch database after."""
    from sqlalchemy import create_engine, text
    path = Path(dump) if dump else max(backup_dir().glob("clipforge-*.dump"), key=lambda p: p.stat().st_mtime)
    want = path.with_suffix(".sha256")
    if want.exists():
        assert want.read_text().split()[0] == hashlib.sha256(path.read_bytes()).hexdigest(), "checksum mismatch"
    s = get_settings()
    scratch = "clipforge_restore_check"
    admin = create_engine(s.sqlalchemy_url(db="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE "{scratch}"'))
    try:
        seconds = restore(path, scratch)
        tables = ("users", "projects", "media_assets", "jobs", "clips", "clip_versions", "exports", "credit_ledger",
                  "payments", "invoices", "audit_logs")

        def snapshot(url):
            e = create_engine(url)
            with e.connect() as c:
                rev = c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                counts = {t: c.execute(text(f"SELECT count(*) FROM {t}")).scalar_one() for t in tables}
                # credit state survives the restore: each account's balance/held equal its latest ledger row
                bad = c.execute(text(
                    "SELECT count(*) FROM credit_accounts a JOIN LATERAL (SELECT balance_after, held_after FROM "
                    "credit_ledger l WHERE l.user_id = a.user_id ORDER BY l.id DESC LIMIT 1) last ON true "
                    "WHERE a.balance <> last.balance_after OR a.held <> last.held_after")).scalar_one()
            e.dispose()
            return rev, counts, bad
        rev_r, counts_r, bad_r = snapshot(s.sqlalchemy_url(db=scratch))
        rev_l, counts_l, _ = snapshot(s.sqlalchemy_url())
        return {"dump": path.name, "restore_seconds": seconds, "schema_revision": rev_r,
                "same_revision_as_live": rev_r == rev_l, "credit_accounts_inconsistent": bad_r,
                "rows_restored": counts_r, "rows_live_now": counts_l,
                "ok": rev_r == rev_l and bad_r == 0 and counts_r["users"] > 0}
    finally:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)'))
        admin.dispose()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m app.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("bootstrap")
    m = sub.add_parser("make-admin")
    m.add_argument("email")
    b = sub.add_parser("backup")
    b.add_argument("--every-hours", type=float, default=0, help="keep running and back up on this interval")
    r = sub.add_parser("restore-check")
    r.add_argument("dump", nargs="?")
    rr = sub.add_parser("restore", help="restore a dump into an EMPTY database (see docs/runbooks/backup-restore.md)")
    rr.add_argument("dump")
    rr.add_argument("--into", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "bootstrap":
        print(json.dumps(bootstrap()))
    elif a.cmd == "make-admin":
        print(json.dumps(make_admin(a.email)))
    elif a.cmd == "restore":
        print(json.dumps({"restored_into": a.into, "seconds": restore(Path(a.dump), a.into)}))
    elif a.cmd == "restore-check":
        print(json.dumps(restore_check(a.dump), indent=1))
    elif a.cmd == "backup":
        while True:
            try:
                print(json.dumps(backup()), flush=True)
            except Exception as e:  # noqa: BLE001 - a scheduled backup logs and tries again next time
                print(json.dumps({"backup_failed": f"{e.__class__.__name__}: {str(e)[:300]}"}), flush=True)
                if not a.every_hours:
                    sys.exit(1)
            if not a.every_hours:
                break
            time.sleep(a.every_hours * 3600)


if __name__ == "__main__":
    main()
