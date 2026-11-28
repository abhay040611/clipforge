"""Phase 10: security sweeps and hardening. Real Postgres/Redis/S3."""
import re
import uuid

import pytest
from fastapi.routing import APIRoute
from pydantic import ValidationError

from app.main import app
from app.schemas.edl import EDL
from app.services import jobs as jobsvc
from tests.helpers import PW, client, csrf, login, user_client
from tests.test_jobs import credits, speech_video, sql, submit, uploaded  # noqa: F401 (speech_video is a fixture)

pytestmark = pytest.mark.usefixtures("api")

# Routes that work without signing in (everything else must answer 401 to an anonymous caller)
PUBLIC = {
    ("GET", "/api/v1/health"), ("GET", "/api/v1/auth/providers"), ("GET", "/api/v1/billing/plans"),
    ("POST", "/api/v1/auth/signup"), ("POST", "/api/v1/auth/login"), ("POST", "/api/v1/auth/logout"),
    ("POST", "/api/v1/auth/verify-email"), ("POST", "/api/v1/auth/resend-verification"),
    ("POST", "/api/v1/auth/forgot-password"), ("POST", "/api/v1/auth/reset-password"),
    ("GET", "/api/v1/auth/google/start"), ("GET", "/api/v1/auth/google/callback"),
    ("POST", "/api/v1/webhooks/{provider}"),
}


def _walk(rs):
    for r in rs:
        if isinstance(r, APIRoute):
            yield r
        elif hasattr(r, "original_router"):  # FastAPI wraps included routers
            yield from _walk(r.original_router.routes)


def routes():
    for r in _walk(app.routes):
        if r.path.startswith("/api/v1"):
            for m in r.methods - {"HEAD", "OPTIONS"}:
                yield m, r.path


def concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", lambda m: "1" if m.group(0) == "{version}" else str(uuid.uuid4()), path)


def test_public_allowlist_is_current():
    assert PUBLIC <= set(routes()), PUBLIC - set(routes())


def test_every_private_route_refuses_anonymous_callers():
    c = client()
    checked = 0
    for method, path in routes():
        if (method, path) in PUBLIC:
            continue
        r = c.request(method, concrete(path), json={})
        assert r.status_code == 401, (method, path, r.status_code)
        checked += 1
    assert checked > 50


def test_every_admin_route_refuses_normal_users():
    u = user_client("normal@example.com")
    checked = 0
    for method, path in routes():
        if path.startswith("/api/v1/admin"):
            r = u.request(method, concrete(path), json={}, headers=csrf(u))
            assert r.status_code == 403, (method, path, r.status_code)
            checked += 1
    assert checked >= 15


def test_support_can_read_but_not_write_admin(migrated):
    s = user_client("support@example.com")
    sql(migrated, "UPDATE users SET role='support' WHERE email='support@example.com'")
    for path in ("/api/v1/admin/health", "/api/v1/admin/jobs", "/api/v1/admin/flags", "/api/v1/admin/errors",
                 "/api/v1/admin/analytics"):
        assert s.get(path).status_code == 200, path
    assert s.put("/api/v1/admin/flags/uploads_enabled", json={"enabled": False}, headers=csrf(s)).status_code == 403
    assert s.post("/api/v1/admin/jobs/reap", headers=csrf(s)).status_code == 403


def test_oversized_bodies_are_refused():
    c = user_client("big@example.com")
    big = b'{"name": "' + b"x" * (5 * 1024 * 1024) + b'"}'
    r = c.post("/api/v1/projects", content=big, headers={**csrf(c), "Content-Type": "application/json"})
    assert r.status_code == 413
    # no Content-Length (chunked): counted as it streams
    r = c.post("/api/v1/projects", content=iter([big[:3_000_000], big[3_000_000:]]),
               headers={**csrf(c), "Content-Type": "application/json"})
    assert r.status_code == 413
    assert c.post("/api/v1/projects", json={"name": "ok"}, headers=csrf(c)).status_code == 201


def _edl(**over):
    base = {"aspect": "9:16", "preset": "talking_head",
            "source": {"asset_id": str(uuid.uuid4()), "fps": 30, "duration_s": 300.0},
            "segments": [{"src_in": 0.0, "src_out": 5.0}]}
    return {**base, **over}


def test_edl_size_limits():
    EDL.model_validate(_edl())  # the baseline is valid
    segs = [{"src_in": i * 0.1, "src_out": i * 0.1 + 0.05} for i in range(2001)]
    EDL.model_validate(_edl(segments=segs[:2000]))  # at the limit: fine
    with pytest.raises(ValidationError):
        EDL.model_validate(_edl(segments=segs))
    title = {"t": 0, "d": 1, "text": "t"}
    EDL.model_validate(_edl(titles=[title] * 50))
    with pytest.raises(ValidationError):
        EDL.model_validate(_edl(titles=[title] * 51))


def test_sessions_list_and_revoke(migrated):
    a = user_client("sess@example.com")
    b = client()
    assert login(b, "sess@example.com").status_code == 200
    rows = a.get("/api/v1/me/sessions").json()
    assert len(rows) == 2 and sum(r["current"] for r in rows) == 1
    other = next(r for r in rows if not r["current"])
    assert "token" not in str(rows).lower()
    # someone else cannot see or revoke my sessions
    x = user_client("intruder@example.com")
    assert x.delete(f"/api/v1/me/sessions/{other['id']}", headers=csrf(x)).status_code == 404
    assert b.get("/api/v1/me").status_code == 200
    # I revoke the other device: it is signed out
    assert a.delete(f"/api/v1/me/sessions/{other['id']}", headers=csrf(a)).status_code == 200
    assert b.get("/api/v1/me").status_code == 401
    assert a.get("/api/v1/me").status_code == 200
    assert sql(migrated, "SELECT count(*) FROM audit_logs WHERE action='auth.session_revoked'")[0][0] == 1
    # revoking the current session signs me out
    cur = next(r for r in a.get("/api/v1/me/sessions").json() if r["current"])
    assert a.delete(f"/api/v1/me/sessions/{cur['id']}", headers=csrf(a)).status_code == 200
    assert a.get("/api/v1/me").status_code == 401


def test_account_deletion_survives_storage_failure(migrated, monkeypatch):
    from app.services import storage
    c = user_client("gone@example.com", verify=False)

    def boom(prefix):
        raise RuntimeError("storage down")
    monkeypatch.setattr(storage, "delete_prefix", boom)
    r = c.request("DELETE", "/api/v1/me", headers=csrf(c), json={"password": PW, "confirm": "DELETE"})
    assert r.status_code == 200
    assert sql(migrated, "SELECT count(*) FROM users WHERE email='gone@example.com'")[0][0] == 0
    (meta,), = sql(migrated, "SELECT metadata FROM audit_logs WHERE action='account.media_cleanup_failed'")[0:1]
    assert "storage down" in meta["error"]


def test_feature_flags_enforced_and_audited(migrated):
    adm = user_client("boss@example.com")
    sql(migrated, "UPDATE users SET role='admin' WHERE email='boss@example.com'")
    flags = {f["key"]: f for f in adm.get("/api/v1/admin/flags").json()}
    assert set(flags) == {"signups_enabled", "uploads_enabled", "ai_moments_enabled"}
    assert all(f["enabled"] for f in flags.values())
    assert adm.put("/api/v1/admin/flags/nope", json={"enabled": False}, headers=csrf(adm)).status_code == 404

    assert adm.put("/api/v1/admin/flags/signups_enabled", json={"enabled": False}, headers=csrf(adm)).status_code == 200
    r = client().post("/api/v1/auth/signup", json={"email": "late@example.com", "password": PW})
    assert r.status_code == 403
    assert adm.put("/api/v1/admin/flags/uploads_enabled", json={"enabled": False}, headers=csrf(adm)).status_code == 200
    pid = adm.post("/api/v1/projects", json={"name": "p"}, headers=csrf(adm)).json()["id"]
    r = adm.post("/api/v1/uploads", headers=csrf(adm), json={"project_id": pid, "filename": "a.mp4", "size_bytes": 1000})
    assert r.status_code == 503
    for k in ("signups_enabled", "uploads_enabled"):
        adm.put(f"/api/v1/admin/flags/{k}", json={"enabled": True}, headers=csrf(adm))
    assert client().post("/api/v1/auth/signup", json={"email": "late@example.com", "password": PW}).status_code == 202
    assert sql(migrated, "SELECT count(*) FROM audit_logs WHERE action='admin.flag'")[0][0] == 4


def test_reaper_fails_stuck_jobs_and_returns_credits(speech_video, migrated):  # noqa: F811
    from app.api.admin_ops import reap_stuck
    from app.db import session as dbs
    c = user_client("stuck@example.com")
    asset = uploaded(c, speech_video)
    fresh = submit(c, kind="analyze", asset_id=asset).json()
    old_q = submit(c, kind="analyze", asset_id=asset, idempotency_key="b").json()
    old_r = submit(c, kind="analyze", asset_id=asset, idempotency_key="c").json()
    assert credits(c)["held"] == 3
    sql(migrated, "UPDATE jobs SET created_at = now() - interval '2 hours' WHERE id = :i", i=old_q["id"])
    sql(migrated, "UPDATE jobs SET status='running', started_at = now() - interval '2 hours' WHERE id = :i", i=old_r["id"])
    sql(migrated, "UPDATE job_events SET created_at = now() - interval '2 hours' WHERE job_id = :i", i=old_r["id"])
    with dbs._factory() as db:
        out = reap_stuck(db)
    assert out["reaped"] == 2 and set(out["job_ids"]) == {old_q["id"], old_r["id"]}
    assert c.get(f"/api/v1/jobs/{old_q['id']}").json()["status"] == "failed"
    assert c.get(f"/api/v1/jobs/{old_r['id']}").json()["error_code"] == "stuck"
    assert c.get(f"/api/v1/jobs/{fresh['id']}").json()["status"] == "queued"
    assert credits(c)["held"] == 1 and credits(c)["balance"] == 30
    with dbs._factory() as db:  # idempotent: nothing left to reap, no double release
        assert reap_stuck(db)["reaped"] == 0
    assert credits(c)["held"] == 1
    assert jobsvc.run_job(old_q["id"]) == "skipped"


def test_admin_endpoints_shape(migrated):
    adm = user_client("ops@example.com")
    sql(migrated, "UPDATE users SET role='admin' WHERE email='ops@example.com'")
    h = adm.get("/api/v1/admin/health").json()
    assert h["database"]["ok"] and h["redis"]["ok"] and h["storage"]["ok"]
    assert h["database"]["schema_revision"] and set(h["payments"]) == {"razorpay", "stripe"}
    assert h["ai_provider"]["configured"] is False  # tests run with LLM_PROVIDER=none
    a = adm.get("/api/v1/admin/analytics?days=7").json()
    assert a["totals"]["users"] >= 1 and a["new_users"] and isinstance(a["ai_cost_usd"], float)
    e = adm.get("/api/v1/admin/errors").json()
    assert e == {"failed_jobs": [], "events": [], "unprocessed_webhooks": 0}
    assert adm.get("/api/v1/admin/jobs").json() == []
    u = adm.get("/api/v1/usage").json()
    assert u["totals"] == {"credits_used": 0, "minutes_analysed": 0, "exports": 0}


def test_safe_download_name():
    f = jobsvc._safe_download_name
    assert f('Why "this" works / really?\r\n') == "Why this works  really.mp4"
    assert f("../../etc/passwd") == "....etcpasswd.mp4"
    assert f("   ") == "clip.mp4" and f("नमस्ते दुनिया") == "नमस्ते दुनिया.mp4"
    assert len(f("x" * 500)) == 84
