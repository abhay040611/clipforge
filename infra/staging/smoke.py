"""Staging smoke test (Phase 12 exit test): the whole product path through the TLS proxy, with certificate checks.

    backend\\.venv\\Scripts\\python.exe infra/staging/smoke.py --video work/e2e/talk.mp4

Needs the staging stack running (DEPLOYMENT.md, "Staging"). Talks to it only the way a user/operator would: HTTPS
on the public ports (TLS verified against Caddy's staging CA), `docker compose exec` for operator commands, and the
mail sink's files for the verification email. Prints one line per check and a JSON summary; exits 1 on any failure.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import uuid
from email import policy
from email.parser import BytesParser
from pathlib import Path

import httpx

INFRA = Path(__file__).resolve().parents[1]
STATE = INFRA / "staging" / "state"
COMPOSE = ["docker", "compose", "-f", str(INFRA / "compose.prod.yml"), "--env-file", str(INFRA / "prod" / "prod.env"),
           "--profile", "staging"]
results: list[dict] = []


def check(name: str, ok: bool, detail="") -> bool:
    results.append({"check": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)
    return ok


def compose(*args, input_: str | None = None) -> str:
    r = subprocess.run([*COMPOSE, *args], capture_output=True, text=True, input=input_)
    if r.returncode:
        raise RuntimeError(f"compose {' '.join(args[:3])} failed: {r.stderr[-400:]}")
    return r.stdout


def env() -> dict:
    out = {}
    for line in (INFRA / "prod" / "prod.env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.split("   #")[0].strip()
    return out


def wait_job(c, job_id, timeout=900):
    end = time.time() + timeout
    while time.time() < end:
        j = c.get(f"/api/v1/jobs/{job_id}").json()
        if j["status"] in ("succeeded", "failed", "cancelled"):
            return j
        time.sleep(2)
    raise TimeoutError(job_id)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", default=str(INFRA.parent / "work" / "e2e" / "talk.mp4"))
    a = ap.parse_args()
    e = env()
    app = f"https://{e['APP_HOST']}:{e['APP_PORT']}"
    STATE.mkdir(parents=True, exist_ok=True)
    ca = STATE / "caddy-root.crt"
    cid = compose("ps", "-q", "proxy").strip()
    subprocess.run(["docker", "cp", f"{cid}:/data/caddy/pki/authorities/local/root.crt", str(ca)], check=True,
                   capture_output=True)
    t0 = time.time()

    # ---- TLS + web
    try:
        httpx.get(app, timeout=10)  # system trust store: the staging CA must NOT be trusted implicitly
        check("TLS refused without the staging CA", False, "connected without verification")
    except httpx.ConnectError as ex:
        check("TLS refused without the staging CA", "CERTIFICATE_VERIFY_FAILED" in str(ex) or "certificate" in str(ex).lower())
    c = httpx.Client(base_url=app, verify=str(ca), timeout=30, follow_redirects=False)
    r = c.get("/")
    check("landing page over HTTPS", r.status_code == 200 and "ClipForge" in r.text, f"{r.status_code}, {r.http_version}")
    h = r.headers
    check("HSTS header", "max-age=31536000" in h.get("strict-transport-security", ""))
    check("CSP header", "default-src 'self'" in h.get("content-security-policy", "") and
          f"https://{e['STORAGE_HOST']}:{e['STORAGE_PORT']}" in h.get("content-security-policy", ""))
    check("no Server header", "server" not in {k.lower() for k in h.keys()} or "caddy" not in h.get("server", "").lower())
    hp = httpx.get(f"http://{e['APP_HOST']}:{e['HTTP_PORT']}/", timeout=10, follow_redirects=False)
    check("plain HTTP redirects to HTTPS", hp.status_code in (301, 308) and hp.headers.get("location", "").startswith("https://"),
          f"{hp.status_code} -> {hp.headers.get('location')}")
    hl = c.get("/api/v1/health").json()
    check("API health through the proxy", hl.get("status") == "ok", hl.get("schema_revision"))
    check("API docs off in production", c.get("/api/docs").status_code == 404 and c.get("/api/openapi.json").status_code == 404)
    m = c.get("/metrics")
    check("/metrics not exposed by the proxy", "clipforge_http_requests_total" not in m.text, f"{m.status_code}")

    # ---- account through real SMTP (STARTTLS, verified) -> mail sink
    email, password = f"staging-{uuid.uuid4().hex[:8]}@example.com", "Staging-Deploy-Check-2026!"
    assert c.post("/api/v1/auth/signup", json={"email": email, "password": password}).status_code == 202
    token, link_ok = None, False
    for _ in range(30):
        for f in sorted((STATE / "mail").glob("*.eml"), reverse=True):
            msg = BytesParser(policy=policy.default).parsebytes(f.read_bytes())  # decodes quoted-printable
            part = msg.get_body(preferencelist=("plain",))
            body = part.get_content() if part else ""
            if email in str(msg["To"]) and "verify-email?token=" in body:
                token = re.search(r"verify-email\?token=([\w-]+)", body).group(1)
                link_ok = f"{app}/verify-email?token=" in body
                break
        if token:
            break
        time.sleep(1)
    check("verification email delivered over SMTP+STARTTLS", bool(token))
    check("email link points at the public HTTPS address", bool(token) and link_ok)
    assert c.post("/api/v1/auth/verify-email", json={"token": token}).status_code == 200
    r = c.post("/api/v1/auth/login", json={"email": email, "password": password})
    check("login", r.status_code == 200)
    sc = r.headers.get_list("set-cookie")
    check("session cookie Secure + HttpOnly", any("cf_session=" in s and "Secure" in s and "HttpOnly" in s for s in sc))
    csrf = {"X-CSRF-Token": c.cookies.get("cf_csrf")}
    out = compose("exec", "-T", "api", "python", "-m", "app.cli", "make-admin", email)
    check("make-admin via the ops CLI", '"role": "admin"' in out)

    # ---- upload straight to storage (HTTPS), analyse, find moments, auto-edit, export
    data = Path(a.video).read_bytes()
    pid = c.post("/api/v1/projects", json={"name": "staging smoke"}, headers=csrf).json()["id"]
    up = c.post("/api/v1/uploads", headers=csrf, json={"project_id": pid, "filename": "talk.mp4", "size_bytes": len(data)}).json()
    check("presigned upload URL is on the public storage address", up["url"].startswith(f"https://{e['STORAGE_HOST']}:{e['STORAGE_PORT']}/"))
    put = httpx.put(up["url"], content=data, headers=up["headers"], verify=str(ca), timeout=120)
    check("browser-style upload to storage over HTTPS", put.status_code == 200, f"{len(data) / 1e6:.1f} MB")
    done = c.post(f"/api/v1/uploads/{up['asset_id']}/complete", headers=csrf)
    check("upload validated by the API (ffprobe over the internal URL)", done.status_code == 200, done.json().get("status"))
    t_an = time.time()
    job = c.post("/api/v1/jobs", headers=csrf, json={"kind": "analyze", "asset_id": up["asset_id"],
                                                     "auto_moments": {"preset": "podcast_viral", "count": 2}}).json()
    j = wait_job(c, job["id"])
    check("analysis on the GPU worker", j["status"] == "succeeded" and (j.get("result") or {}).get("device") == "cuda",
          f"{j['status']}, device={(j.get('result') or {}).get('device')}, {time.time() - t_an:.0f} s")
    mom = None
    for _ in range(60):
        mom = next((x for x in c.get("/api/v1/jobs").json() if x["kind"] == "moments"), None)
        if mom and mom["status"] in ("succeeded", "failed"):
            break
        time.sleep(2)
    check("moments job chained automatically", mom and mom["status"] == "succeeded")
    cands = c.get(f"/api/v1/jobs/{mom['id']}/candidates").json()
    check("clip candidates", len(cands) >= 1, f"{len(cands)}")
    t_ed = time.time()
    edit = c.post("/api/v1/clips", headers=csrf, json={"candidate_id": cands[0]["id"], "aspect": "9:16"}).json()
    ej = wait_job(c, edit["id"])
    res = ej.get("result") or {}
    check("automatic edit + render on the render worker", ej["status"] == "succeeded" and res.get("qc_passed"),
          f"{ej['status']}, QC {res.get('qc_passed')}, {res.get('duration_s')} s clip, {time.time() - t_ed:.0f} s")
    ex = c.get(f"/api/v1/exports/{res['export_id']}").json()
    vid = httpx.get(ex["url"], verify=str(ca), timeout=120)
    clip = STATE / "smoke_clip.mp4"
    clip.write_bytes(vid.content)
    probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height:format=duration",
                                       "-of", "json", str(clip)], capture_output=True, text=True).stdout or "{}")
    v = next((s for s in probe.get("streams", []) if s.get("width")), {})
    check("export downloads over HTTPS and is a 1080x1920 H.264 video",
          vid.status_code == 200 and v.get("codec_name") == "h264" and (v.get("width"), v.get("height")) == (1080, 1920),
          f"{len(vid.content) / 1e6:.1f} MB, {float(probe.get('format', {}).get('duration', 0)):.1f} s")
    srt = httpx.get(ex["srt_url"], verify=str(ca), timeout=30) if ex.get("srt_url") else None
    check("caption sidecar (SRT)", srt is not None and srt.status_code == 200 and "-->" in srt.text)
    pv = {}
    for _ in range(60):
        pv = c.get(f"/api/v1/assets/{up['asset_id']}/preview").json()
        if pv.get("proxy"):
            break
        time.sleep(2)
    check("editor proxy made in the background", pv.get("proxy") is True, f"{pv.get('width')}x{pv.get('height')}")

    # ---- operations
    ah = c.get("/api/v1/admin/health").json()
    workers = (ah.get("workers") or {}).get("workers", [])
    check("admin health: database, redis, storage, workers, ffmpeg",
          all(ah[k]["ok"] for k in ("database", "redis", "storage", "workers", "disk")) and ah["ffmpeg"]["ok"]
          and any(w.startswith("gpu@") for w in workers) and any(w.startswith("cpu@") for w in workers), ", ".join(workers))
    enc = compose("exec", "-T", "worker-cpu", "python", "-c", "from app.editing import encoders; print(encoders.choose())")
    check("render worker can use NVENC inside its container", enc.strip().endswith("nvenc"), enc.strip())
    prom = f"http://127.0.0.1:{e.get('PROMETHEUS_PORT', '9090')}"
    time.sleep(20)  # one scrape interval
    q = httpx.get(f"{prom}/api/v1/query", params={"query": 'sum(clipforge_jobs{status="succeeded"})'}, timeout=10).json()
    val = float(q["data"]["result"][0]["value"][1]) if q["data"]["result"] else 0
    check("Prometheus scrapes job metrics", val >= 3, f"succeeded jobs = {val:.0f}")
    up_ = httpx.get(f"{prom}/api/v1/query", params={"query": 'up{job="clipforge-api"}'}, timeout=10).json()
    check("Prometheus target up", up_["data"]["result"] and up_["data"]["result"][0]["value"][1] == "1")
    rules = httpx.get(f"{prom}/api/v1/rules", timeout=10).json()["data"]["groups"]
    n_rules = sum(len(g["rules"]) for g in rules)
    firing = [r_["name"] for g in rules for r_ in g["rules"] if r_.get("state") == "firing"]
    check("alert rules loaded, none firing", n_rules >= 9 and not firing, f"{n_rules} rules, firing: {firing}")
    gf = f"http://127.0.0.1:{e.get('GRAFANA_PORT', '3001')}"
    d = httpx.get(f"{gf}/api/dashboards/uid/clipforge-overview", auth=("admin", e["GRAFANA_ADMIN_PASSWORD"]), timeout=10)
    check("Grafana dashboard provisioned", d.status_code == 200 and d.json()["dashboard"]["title"] == "ClipForge overview")
    b = json.loads(compose("exec", "-T", "backup", "python", "-m", "app.cli", "backup").strip().splitlines()[-1])
    check("database backup", b.get("bytes", 0) > 0 and len(b.get("sha256", "")) == 64, f"{b.get('file')} {b.get('bytes')} bytes")
    rc = json.loads(compose("exec", "-T", "backup", "python", "-m", "app.cli", "restore-check"))
    check("backup restores into a fresh database and matches", rc.get("ok") is True,
          f"users {rc['rows_restored']['users']}, exports {rc['rows_restored']['exports']}, {rc['restore_seconds']} s")

    summary = {"passed": sum(r_["ok"] for r_ in results), "failed": sum(not r_["ok"] for r_ in results),
               "seconds": round(time.time() - t0), "checks": results}
    (STATE / "smoke_result.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("passed", "failed", "seconds")}))
    sys.exit(1 if summary["failed"] else 0)


if __name__ == "__main__":
    main()
