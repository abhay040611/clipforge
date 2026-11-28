"""Phase 4: jobs, credits, engine integration. Real Postgres/Redis/S3, real ffmpeg + whisper (GPU if available)."""
import subprocess
import threading
import time
import uuid
from pathlib import Path

import httpx
import psutil
import pytest
from sqlalchemy import create_engine, text

from app.services import jobs as jobsvc
from tests.helpers import csrf, user_client

pytestmark = pytest.mark.usefixtures("api")
NARRATION = Path(__file__).resolve().parents[2] / "samples" / "narration.wav"


@pytest.fixture(scope="session")
def speech_video(tmp_path_factory):
    """~58.5 s: narration, 3 s of silence, narration again, over a moving test pattern (1280x720, 30 fps)."""
    out = tmp_path_factory.mktemp("speech") / "talk.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-i", str(NARRATION), "-i", str(NARRATION),
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=3",
        "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
        "-filter_complex", "[0:a]aresample=48000[a0];[1:a]aresample=48000[a1];[a0][2:a][a1]concat=n=3:v=0:a=1[a]",
        "-map", "3:v", "-map", "[a]", "-shortest", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", str(out)], check=True)
    return out


def sql(migrated, q, **kw):
    eng = create_engine(migrated)
    with eng.begin() as c:
        r = c.execute(text(q), kw)
        rows = r.fetchall() if r.returns_rows else None
    eng.dispose()
    return rows


def uploaded(c, path: Path) -> str:
    pid = c.post("/api/v1/projects", json={"name": "jobs"}, headers=csrf(c)).json()["id"]
    data = path.read_bytes()
    t = c.post("/api/v1/uploads", headers=csrf(c), json={"project_id": pid, "filename": path.name,
                                                         "size_bytes": len(data)}).json()
    assert httpx.put(t["url"], content=data, headers=t["headers"], timeout=60).status_code == 200
    r = c.post(f"/api/v1/uploads/{t['asset_id']}/complete", headers=csrf(c))
    assert r.status_code == 200, r.text
    return t["asset_id"]


def submit(c, **body):
    return c.post("/api/v1/jobs", headers=csrf(c), json=body)


def run(job_id: str) -> str:
    return jobsvc.run_job(job_id)


def credits(c):
    return c.get("/api/v1/credits").json()


# ------------------------------------------------------------------ analyze
def test_analyze_end_to_end_with_credits(speech_video, migrated):
    c = user_client("ana@example.com")
    aid = uploaded(c, speech_video)
    assert credits(c)["available"] == 30
    r = submit(c, kind="analyze", asset_id=aid)
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["status"] == "queued" and job["credits_held"] == 1
    assert credits(c) | {"ledger": None} == {"balance": 30, "held": 1, "available": 29, "ledger": None}

    assert run(job["id"]) == "succeeded"
    j = c.get(f"/api/v1/jobs/{job['id']}").json()
    assert j["status"] == "succeeded" and j["progress"] == 1.0 and j["attempts"] == 1
    res = j["result"]
    assert res["language"] == "en" and res["words"] > 60 and res["silences"] >= 1
    assert res["analysis_key"].startswith("users/") and "/artifact/" in res["analysis_key"]
    assert credits(c)["balance"] == 29 and credits(c)["held"] == 0
    stages = [s for (s,) in sql(migrated, "SELECT stage FROM job_events WHERE job_id = :j ORDER BY id", j=job["id"])]
    assert stages[0] == "queued" and "transcribe" in stages and stages[-1] == "succeeded"
    # progress only moves forward
    prog = [p for (p,) in sql(migrated, "SELECT progress FROM job_events WHERE job_id = :j AND progress IS NOT NULL "
                                         "ORDER BY id", j=job["id"])]
    assert prog == sorted(prog)
    assert run(job["id"]) == "skipped"  # duplicate delivery does nothing


def test_same_file_two_users_isolated_transcripts(speech_video, migrated):
    """E1 regression: the engine keyed transcripts by file name; the platform must not."""
    a, b = user_client("amy@example.com"), user_client("ben@example.com")
    ja = submit(a, kind="analyze", asset_id=uploaded(a, speech_video)).json()
    jb = submit(b, kind="analyze", asset_id=uploaded(b, speech_video)).json()
    assert run(ja["id"]) == run(jb["id"]) == "succeeded"
    ka = a.get(f"/api/v1/jobs/{ja['id']}").json()["result"]["analysis_key"]
    kb = b.get(f"/api/v1/jobs/{jb['id']}").json()["result"]["analysis_key"]
    (ua,), = sql(migrated, "SELECT id FROM users WHERE email='amy@example.com'")
    (ub,), = sql(migrated, "SELECT id FROM users WHERE email='ben@example.com'")
    assert ka.startswith(f"users/{ua}/") and kb.startswith(f"users/{ub}/") and ka != kb
    assert sql(migrated, "SELECT count(*) FROM transcripts")[0][0] == 2
    # and the other user can't see the job
    assert b.get(f"/api/v1/jobs/{ja['id']}").status_code == 404
    assert b.post(f"/api/v1/jobs/{ja['id']}/cancel", headers=csrf(b)).status_code == 404
    assert b.get(f"/api/v1/jobs/{ja['id']}/outputs").status_code == 404
    assert all(j["id"] != ja["id"] for j in b.get("/api/v1/jobs").json())


# ------------------------------------------------------------------ render
def test_render_clips_after_analysis(speech_video):
    c = user_client("cal@example.com")
    aid = uploaded(c, speech_video)
    assert submit(c, kind="render", asset_id=aid, clips=[{"start": 0, "end": 20}]).status_code == 202
    first = c.get("/api/v1/jobs").json()[0]
    assert run(first["id"]) == "failed"
    assert c.get(f"/api/v1/jobs/{first['id']}").json()["error_code"] == "needs_analysis"
    assert credits(c)["held"] == 0 and credits(c)["balance"] == 30  # failed job charged nothing

    assert run(submit(c, kind="analyze", asset_id=aid).json()["id"]) == "succeeded"
    job = submit(c, kind="render", asset_id=aid, clips=[{"start": 1, "end": 26, "title": "first"},
                                                        {"start": 32, "end": 58, "title": "second"}]).json()
    assert job["credits_held"] == 2
    assert run(job["id"]) == "succeeded", {k: v for k, v in c.get(f"/api/v1/jobs/{job['id']}").json().items() if k in ("error_code", "error", "stage")}
    outs = c.get(f"/api/v1/jobs/{job['id']}/outputs").json()
    assert [o["title"] for o in outs] == ["first", "second"]
    for o in outs:
        assert o["qc_passed"], o["qc"]
        assert 5 < o["duration_s"] <= 27
        data = httpx.get(o["url"], timeout=60).content
        tmp = Path(jobsvc.get_settings().worker_scratch) / f"check-{uuid.uuid4()}.mp4"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        info = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                               "stream=width,height", "-of", "csv=p=0", str(tmp)], capture_output=True, text=True)
        tmp.unlink()
        assert info.stdout.strip() == "1080,1920"
        assert httpx.get(o["thumbnail_url"], timeout=30).status_code == 200
    assert credits(c)["balance"] == 30 - 1 - 2


def test_seeked_render_matches_unseeked(speech_video, tmp_path):
    """E5: input seeking must not shift picture or sound. Same keeps rendered with and without seek."""
    from engine import render as erender
    from app.pipeline import engine_adapter as ea
    preset = ea.load_preset()
    preset["captions"]["enabled"] = False
    keeps = erender.snap([[33.0, 38.0], [40.0, 44.0]], preset["fps"])
    outs = []
    for seek in (0.0, 31.0):
        out = tmp_path / f"s{int(seek)}.mp4"
        with ea.engine_call():
            erender.render(speech_video, keeps, preset, tmp_path, out, None, True, gain_db=0.0, seek=seek)
        outs.append(out)

    def frames(p):
        return subprocess.run(["ffmpeg", "-v", "error", "-i", str(p), "-vf", "scale=64:114,format=gray",
                               "-f", "rawvideo", "-"], capture_output=True).stdout

    def pcm(p):
        return subprocess.run(["ffmpeg", "-v", "error", "-i", str(p), "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                              capture_output=True).stdout
    fa, fb = frames(outs[0]), frames(outs[1])
    assert len(fa) == len(fb) and len(fa) > 0
    diff = sum(abs(x - y) for x, y in zip(fa, fb)) / len(fa)
    assert diff < 2.0, f"picture differs (mean abs diff {diff:.2f})"
    import array
    aa, ab = array.array("h", pcm(outs[0])), array.array("h", pcm(outs[1]))
    n = min(len(aa), len(ab))
    assert abs(len(aa) - len(ab)) < 8000 * 0.03
    err = sum(abs(aa[i] - ab[i]) for i in range(0, n, 7)) / (n / 7)
    ref = sum(abs(aa[i]) for i in range(0, n, 7)) / (n / 7)
    assert err < 0.1 * ref, f"audio differs ({err:.0f} vs level {ref:.0f})"


# ------------------------------------------------------------------ cancel / retry / failures
def _ffmpeg_children() -> list[psutil.Process]:
    return [p for p in psutil.Process().children(recursive=True) if "ffmpeg" in (p.name() or "").lower()]


def test_cancel_running_job_kills_ffmpeg_and_releases_credits(speech_video):
    c = user_client("dan@example.com")
    aid = uploaded(c, speech_video)
    assert run(submit(c, kind="analyze", asset_id=aid).json()["id"]) == "succeeded"
    before = credits(c)
    job = submit(c, kind="render", asset_id=aid, clips=[{"start": 0, "end": 58}] * 3).json()
    result = {}
    t = threading.Thread(target=lambda: result.setdefault("status", run(job["id"])))
    t.start()
    deadline = time.time() + 120
    while time.time() < deadline and not _ffmpeg_children():
        time.sleep(0.2)
    assert _ffmpeg_children(), "render never started ffmpeg"
    assert c.get(f"/api/v1/jobs/{job['id']}").json()["status"] == "running"
    r = c.post(f"/api/v1/jobs/{job['id']}/cancel", headers=csrf(c))
    assert r.status_code == 200 and r.json()["cancel_requested"]
    t0 = time.time()
    t.join(30)
    assert not t.is_alive() and result["status"] == "cancelled"
    assert time.time() - t0 < 10, "cancel took too long"
    time.sleep(0.5)
    assert _ffmpeg_children() == [], "ffmpeg still running after cancel"
    j = c.get(f"/api/v1/jobs/{job['id']}").json()
    assert j["status"] == "cancelled" and j["result"] is None
    after = credits(c)
    assert after["balance"] == before["balance"] and after["held"] == 0
    assert c.post(f"/api/v1/jobs/{job['id']}/cancel", headers=csrf(c)).status_code == 409
    assert not Path(jobsvc.get_settings().worker_scratch, job["id"]).exists()  # temp files cleaned


def test_cancel_queued_job_is_immediate(speech_video):
    c = user_client("eve@example.com")
    job = submit(c, kind="analyze", asset_id=uploaded(c, speech_video)).json()
    assert credits(c)["held"] == 1
    assert c.post(f"/api/v1/jobs/{job['id']}/cancel", headers=csrf(c)).json()["status"] == "cancelled"
    assert credits(c)["held"] == 0 and credits(c)["balance"] == 30
    assert run(job["id"]) == "skipped"  # a worker that receives it later does nothing
    # retry a cancelled job: new hold, runs fine
    assert c.post(f"/api/v1/jobs/{job['id']}/retry", headers=csrf(c)).json()["status"] == "queued"
    assert credits(c)["held"] == 1
    assert run(job["id"]) == "succeeded" and credits(c) | {"ledger": 0} == {"balance": 29, "held": 0,
                                                                              "available": 29, "ledger": 0}


def test_transient_failures_retry_then_fail_and_release(speech_video, migrated):
    c = user_client("fay@example.com")
    aid = uploaded(c, speech_video)
    job = submit(c, kind="analyze", asset_id=aid).json()
    from app.services import storage
    (key,), = sql(migrated, "SELECT storage_key FROM media_assets WHERE id = :a", a=aid)
    storage.delete(key)  # storage loses the object -> download fails (transient)
    statuses = []
    for _ in range(5):
        statuses.append(run(job["id"]))
        if c.get(f"/api/v1/jobs/{job['id']}").json()["status"] != "queued":
            break
    j = c.get(f"/api/v1/jobs/{job['id']}").json()
    assert j["status"] == "failed" and j["error_code"] == "transient" and j["attempts"] == 3
    assert credits(c)["held"] == 0 and credits(c)["balance"] == 30
    assert c.post(f"/api/v1/jobs/{job['id']}/retry", headers=csrf(c)).status_code == 409  # attempts exhausted
    holds = sql(migrated, "SELECT count(*) FROM credit_ledger WHERE job_id = :j AND kind = 'hold'", j=job["id"])[0][0]
    settles = sql(migrated, "SELECT count(*) FROM credit_ledger WHERE job_id = :j AND kind IN ('release','capture')",
                  j=job["id"])[0][0]
    assert holds == settles == 3


def test_insufficient_credits_rejected(speech_video, migrated):
    c = user_client("gus@example.com")
    aid = uploaded(c, speech_video)
    (uid,), = sql(migrated, "SELECT id FROM users WHERE email='gus@example.com'")
    from app.db import session as dbs
    from app.services import credits as cr
    with dbs._factory() as db:
        cr.grant(db, uid, -30, key="test-drain", kind="admin_adjust", note="drain")
        db.commit()
    r = submit(c, kind="analyze", asset_id=aid)
    assert r.status_code == 402 and "needs 1" in r.json()["detail"]
    assert c.get("/api/v1/jobs").json() == []


def test_concurrent_submissions_cannot_overspend(speech_video, migrated):
    c = user_client("hal@example.com")
    aid = uploaded(c, speech_video)
    (uid,), = sql(migrated, "SELECT id FROM users WHERE email='hal@example.com'")
    from app.db import session as dbs
    from app.services import credits as cr
    with dbs._factory() as db:
        cr.grant(db, uid, -27, key="test-leave-3", kind="admin_adjust", note="leave 3")
        db.commit()
    codes = []
    barrier = threading.Barrier(8)

    def go():
        barrier.wait()
        codes.append(submit(c, kind="analyze", asset_id=aid).status_code)
    threads = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [202] * 3 + [402] * 5
    bal = credits(c)
    assert bal["balance"] == 3 and bal["held"] == 3 and bal["available"] == 0


def test_idempotent_submission(speech_video):
    c = user_client("ida@example.com")
    aid = uploaded(c, speech_video)
    a = submit(c, kind="analyze", asset_id=aid, idempotency_key="k-1").json()
    b = submit(c, kind="analyze", asset_id=aid, idempotency_key="k-1").json()
    assert a["id"] == b["id"] and credits(c)["held"] == 1


@pytest.mark.parametrize("clips,code", [
    (None, 422), ([], 422), ([{"start": 10, "end": 11}], 422), ([{"start": 0, "end": 500}], 422),
    ([{"start": 55, "end": 90}], 422), ([{"start": 0, "end": 10}] * 21, 422)])
def test_render_validation(speech_video, clips, code):
    c = user_client("jon@example.com")
    body = {"kind": "render", "asset_id": uploaded(c, speech_video)}
    if clips is not None:
        body["clips"] = clips
    assert c.post("/api/v1/jobs", headers=csrf(c), json=body).status_code == code


def test_sse_stream_ends_with_final_state(speech_video):
    c = user_client("kim@example.com")
    job = submit(c, kind="analyze", asset_id=uploaded(c, speech_video)).json()
    assert run(job["id"]) == "succeeded"
    body = c.get(f"/api/v1/jobs/{job['id']}/events").text
    assert "event: progress" in body and body.rstrip().splitlines()[-1].startswith("data:")
    assert "event: end" in body and '"status": "succeeded"' in body


def test_admin_credit_adjustment_idempotent_and_rbac(migrated):
    u, adm = user_client("lou@example.com"), user_client("max@example.com")
    sql(migrated, "UPDATE users SET role='admin' WHERE email='max@example.com'")
    (uid,), = sql(migrated, "SELECT id FROM users WHERE email='lou@example.com'")
    body = {"amount": 100, "note": "goodwill", "idempotency_key": "ticket-42"}
    assert u.post(f"/api/v1/admin/users/{uid}/credits", headers=csrf(u), json=body).status_code == 403
    r1 = adm.post(f"/api/v1/admin/users/{uid}/credits", headers=csrf(adm), json=body).json()
    r2 = adm.post(f"/api/v1/admin/users/{uid}/credits", headers=csrf(adm), json=body).json()
    assert r1["applied"] and not r2["applied"] and r2["balance"] == 130


def test_engine_sys_exit_becomes_engine_error():
    from app.pipeline import engine_adapter as ea
    from engine import presets
    with pytest.raises(ea.EngineError):
        with ea.engine_call():
            presets.load("no-such-type")


def test_runner_returns_stdout_of_non_ffmpeg_tools(speech_video):
    """Regression: the progress runner dropped ffprobe's stdout, so the engine's QC probe got empty JSON."""
    import json as _json
    from app.pipeline.runner import ProgressRunner
    r = ProgressRunner(lambda: False)
    out = r(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", str(speech_video)])
    assert float(_json.loads(out.stdout)["format"]["duration"]) > 50
    err = r(["ffmpeg", "-hide_banner", "-i", str(speech_video), "-t", "1", "-af", "volumedetect", "-f", "null", "-"])
    assert "mean_volume" in err.stderr  # engine parses ffmpeg filter output from stderr


def test_worker_crash_fails_job_and_releases_credits(speech_video, monkeypatch):
    """Regression: an exception outside run_job's handling left the job queued forever with credits held."""
    from app.services import jobs as js
    from app.workers import celery_app as wk
    c = user_client("noa@example.com")
    job = submit(c, kind="analyze", asset_id=uploaded(c, speech_video)).json()
    monkeypatch.setattr(js, "run_job", lambda _id: (_ for _ in ()).throw(ImportError("boom")))
    assert wk.run_job_task.run(job["id"]) == "failed"
    j = c.get(f"/api/v1/jobs/{job['id']}").json()
    assert j["status"] == "failed" and j["error_code"] == "internal" and "boom" in j["error"]
    assert credits(c)["held"] == 0 and credits(c)["balance"] == 30


def test_moments_candidates_then_render_from_candidates(speech_video, migrated):
    """Phase 5 end to end: analyze -> moments (heuristic; tests never call a paid API) -> candidates -> render."""
    c, other = user_client("moe@example.com"), user_client("zed@example.com")
    aid = uploaded(c, speech_video)
    assert submit(c, kind="moments", asset_id=aid).status_code == 202
    early = c.get("/api/v1/jobs").json()[0]
    assert run(early["id"]) == "failed" and c.get(f"/api/v1/jobs/{early['id']}").json()["error_code"] == "needs_analysis"
    assert submit(c, kind="moments", asset_id=aid, preset="nope").status_code == 422

    assert run(submit(c, kind="analyze", asset_id=aid).json()["id"]) == "succeeded"
    before = credits(c)["balance"]
    mj = submit(c, kind="moments", asset_id=aid, preset="educational", count=3).json()
    assert run(mj["id"]) == "succeeded"
    j = c.get(f"/api/v1/jobs/{mj['id']}").json()
    assert j["result"]["method"] == "heuristic" and j["result"]["count"] >= 1 and j["result"]["ai_cost_usd"] == 0
    assert credits(c)["balance"] == before - 1
    cands = c.get(f"/api/v1/jobs/{mj['id']}/candidates").json()
    assert [x["rank"] for x in cands] == list(range(1, len(cands) + 1))
    top = cands[0]
    assert set(top["scores"]) == set(__import__("app.intelligence.presets", fromlist=["x"]).DIMENSIONS)
    assert top["score_label"].startswith("editorial estimate") and top["transcript"] and top["hooks"]
    assert top["end"] > top["start"] and top["method"] == "heuristic"

    # isolation: another user can't read or render these candidates
    assert other.get(f"/api/v1/jobs/{mj['id']}/candidates").status_code == 404
    oaid = uploaded(other, speech_video)
    r = other.post("/api/v1/jobs", headers=csrf(other), json={"kind": "render", "asset_id": oaid,
                                                              "candidate_ids": [top["id"]]})
    assert r.status_code == 404

    rj = c.post("/api/v1/jobs", headers=csrf(c), json={"kind": "render", "asset_id": aid,
                                                      "candidate_ids": [top["id"]]}).json()
    assert run(rj["id"]) == "succeeded"
    out = c.get(f"/api/v1/jobs/{rj['id']}/outputs").json()
    assert len(out) == 1 and out[0]["qc_passed"] and abs(out[0]["start"] - top["start"]) < 0.01
