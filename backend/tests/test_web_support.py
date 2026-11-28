"""Phase 7 backend support: resumable uploads, browser CORS, dashboard, brand kit, auto-chain, profile, providers."""
import httpx
import pytest

from app.services import storage
from tests.helpers import client, csrf, user_client
from tests.test_jobs import run, speech_video, submit  # noqa: F401

pytestmark = pytest.mark.usefixtures("api")


def _start(c, size, name="big.mp4"):
    pid = c.post("/api/v1/projects", json={"name": "p"}, headers=csrf(c)).json()["id"]
    r = c.post("/api/v1/uploads", headers=csrf(c), json={"project_id": pid, "filename": name, "size_bytes": size,
                                                         "multipart": True})
    assert r.status_code == 201, r.text
    return pid, r.json()


def _put_part(c, aid, n, data):
    url = c.post(f"/api/v1/uploads/{aid}/parts", headers=csrf(c), json={"part_numbers": [n]}).json()["urls"][str(n)]
    r = httpx.put(url, content=data, timeout=60, headers={"Origin": "http://localhost:3000"})
    assert r.status_code == 200, r.text
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"  # browser can do this too
    return r.headers["etag"]


def test_resumable_upload_survives_interruption(speech_video):  # noqa: F811
    c = user_client("res@example.com")
    data = speech_video.read_bytes()
    part = storage.PART_SIZE
    assert len(data) > part, "test video must span at least two parts"
    _, t = _start(c, len(data))
    aid = t["asset_id"]
    assert t["method"] == "MULTIPART" and t["parts"] == -(-len(data) // part)
    _put_part(c, aid, 1, data[:part])
    # ... browser tab closed here; later: ask which parts are stored, upload the rest
    done = c.get(f"/api/v1/uploads/{aid}/parts").json()["parts"]
    assert [p["n"] for p in done] == [1] and done[0]["size"] == part
    for n in range(2, t["parts"] + 1):
        _put_part(c, aid, n, data[(n - 1) * part:n * part])
    r = c.post(f"/api/v1/uploads/{aid}/complete", headers=csrf(c), json={})
    assert r.status_code == 200 and r.json()["status"] == "validated", r.text
    got = httpx.get(c.get(f"/api/v1/assets/{aid}/download").json()["url"], timeout=60).content
    assert got == data


def test_incomplete_multipart_rejected_and_abort(speech_video):  # noqa: F811
    c = user_client("inc@example.com")
    data = speech_video.read_bytes()
    _, t = _start(c, len(data))
    aid = t["asset_id"]
    _put_part(c, aid, 1, data[:storage.PART_SIZE])
    r = c.post(f"/api/v1/uploads/{aid}/complete", headers=csrf(c), json={})
    assert r.status_code == 400 and "missing" in r.text
    assert c.get(f"/api/v1/assets/{aid}").json()["status"] == "pending"  # still resumable
    assert c.post(f"/api/v1/uploads/{aid}/parts", headers=csrf(c), json={"part_numbers": [999]}).status_code in (409, 422)
    other = user_client("snoop@example.com")
    assert other.get(f"/api/v1/uploads/{aid}/parts").status_code == 404
    assert c.request("DELETE", f"/api/v1/uploads/{aid}", headers=csrf(c)).status_code == 200
    assert c.get(f"/api/v1/assets/{aid}").json()["status"] == "rejected"


def test_analyze_auto_chains_moments_dashboard_and_exports(speech_video):  # noqa: F811
    from tests.test_jobs import uploaded
    c = user_client("dash@example.com")
    aid = uploaded(c, speech_video)
    assert submit(c, kind="analyze", asset_id=aid, auto_moments={"preset": "nope"}).status_code == 422
    j = submit(c, kind="analyze", asset_id=aid, auto_moments={"preset": "educational", "count": 2}).json()
    d = c.get("/api/v1/dashboard").json()
    assert d["videos_processed"] == 1 and d["credits"]["held"] == 1 and len(d["active_jobs"]) == 1
    assert run(j["id"]) == "succeeded"
    jobs = c.get("/api/v1/jobs").json()
    mj = next(x for x in jobs if x["kind"] == "moments")  # chained automatically
    assert mj["status"] == "queued" and run(mj["id"]) == "succeeded"
    assert c.get(f"/api/v1/jobs/{mj['id']}/candidates").json()
    d = c.get("/api/v1/dashboard").json()
    assert d["active_jobs"] == [] and d["source_minutes"] > 0.9 and d["recent_projects"]
    assert c.get("/api/v1/exports").json() == []


def test_brand_kit_profile_and_providers():
    c = user_client("brand@example.com")
    assert c.get("/api/v1/brand-kit").json()["caption_template"] == "bold_pop"
    body = {"preset": "educational", "aspect": "1:1", "caption_template": "karaoke", "language_mode": "hinglish_latin",
            "captions": True}
    assert c.put("/api/v1/brand-kit", headers=csrf(c), json=body).json() == body
    assert c.get("/api/v1/brand-kit").json() == body
    assert c.put("/api/v1/brand-kit", headers=csrf(c), json={**body, "preset": "x"}).status_code == 422
    assert c.patch("/api/v1/me", headers=csrf(c), json={"display_name": "  Abby  "}).json()["display_name"] == "Abby"
    p = client().get("/api/v1/auth/providers").json()
    assert p["password"] is True and isinstance(p["google"], bool)


def test_file_mail_backend(tmp_path, monkeypatch):
    from app.core.config import get_settings
    from app.services import mail
    monkeypatch.setattr(get_settings(), "mail_backend", "file")
    monkeypatch.setattr(get_settings(), "mail_dir", str(tmp_path))
    mail.send("a@example.com", "Hi", "token=abc")
    files = list(tmp_path.glob("*.txt"))
    assert len(files) == 1 and "token=abc" in files[0].read_text(encoding="utf-8")
    monkeypatch.setattr(get_settings(), "env", "production")
    with pytest.raises(RuntimeError):
        mail.send("a@example.com", "Hi", "x")
