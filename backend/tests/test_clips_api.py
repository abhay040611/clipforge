"""Phase 6 API: candidate -> automatic edit job -> clip v1 (AI) -> manual EDL edit (v2) -> export; music upload."""
import subprocess

import httpx
import pytest

from tests.helpers import csrf, user_client
from tests.test_jobs import credits, run, speech_video, submit, uploaded  # noqa: F401

pytestmark = pytest.mark.usefixtures("api")


def _upload(c, path, kind, rights=True, project=None):
    pid = project or c.post("/api/v1/projects", json={"name": "assets"}, headers=csrf(c)).json()["id"]
    data = path.read_bytes()
    r = c.post("/api/v1/uploads", headers=csrf(c), json={"project_id": pid, "filename": path.name,
                                                         "size_bytes": len(data), "kind": kind,
                                                         "rights_confirmed": rights})
    if r.status_code != 201:
        return r, None
    t = r.json()
    assert httpx.put(t["url"], content=data, headers=t["headers"], timeout=60).status_code == 200
    return c.post(f"/api/v1/uploads/{t['asset_id']}/complete", headers=csrf(c)), t["asset_id"]


def test_music_upload_needs_rights_and_real_audio(tmp_path):
    c = user_client("mus@example.com")
    wav = tmp_path / "bed.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=220:duration=5", str(wav)], check=True)
    r, _ = _upload(c, wav, "music", rights=False)
    assert r.status_code == 422 and "rights" in r.text
    r, aid = _upload(c, wav, "music")
    assert r.status_code == 200 and r.json()["status"] == "validated"
    fake = tmp_path / "fake.mp3"
    fake.write_bytes(b"not audio at all " * 200)
    r, _ = _upload(c, fake, "music")
    assert r.status_code == 422


def test_auto_edit_versions_and_export(speech_video, migrated):  # noqa: F811
    c, other = user_client("eda@example.com"), user_client("odd@example.com")
    aid = uploaded(c, speech_video)
    assert run(submit(c, kind="analyze", asset_id=aid).json()["id"]) == "succeeded"
    mj = submit(c, kind="moments", asset_id=aid, preset="podcast_viral", count=2).json()
    assert run(mj["id"]) == "succeeded"
    cand = c.get(f"/api/v1/jobs/{mj['id']}/candidates").json()[0]

    assert other.post("/api/v1/clips", headers=csrf(other), json={"candidate_id": cand["id"]}).status_code == 404
    before = credits(c)["balance"]
    ej = c.post("/api/v1/clips", headers=csrf(c), json={"candidate_id": cand["id"], "aspect": "9:16",
                                                       "language_mode": "source"}).json()
    assert ej["kind"] == "edit" and run(ej["id"]) == "succeeded", c.get(f"/api/v1/jobs/{ej['id']}").json()
    res = c.get(f"/api/v1/jobs/{ej['id']}").json()["result"]
    assert res["qc_passed"] and res["version"] == 1 and res["framing"]["samples"] > 0
    assert credits(c)["balance"] < before

    clip = c.get(f"/api/v1/clips/{res['clip_id']}").json()
    assert clip["current_version"] == 1 and clip["versions"][0]["author"] == "ai"
    assert clip["exports"][0]["qc_passed"] and other.get(f"/api/v1/clips/{clip['id']}").status_code == 404
    edl = clip["edl"]
    assert edl["source"]["asset_id"] == aid and edl["captions"]["words"]

    # manual edit -> version 2
    edl["captions"]["template"] = "boxed"
    edl["titles"] = [{"t": 0, "d": 1.5, "text": "My own title", "style": "card"}]
    r = c.put(f"/api/v1/clips/{clip['id']}/edl", headers=csrf(c), json={"edl": edl, "base_version": 1})
    assert r.status_code == 200 and r.json()["current_version"] == 2 and r.json()["versions"][1]["author"] == "user"
    # stale editor tab -> 409; invalid EDL -> 422; switching to another source -> 422; others' assets -> 404
    assert c.put(f"/api/v1/clips/{clip['id']}/edl", headers=csrf(c),
                 json={"edl": edl, "base_version": 1}).status_code == 409
    bad = {**edl, "segments": []}
    assert c.put(f"/api/v1/clips/{clip['id']}/edl", headers=csrf(c),
                 json={"edl": bad, "base_version": 2}).status_code == 422
    moved = {**edl, "source": {**edl["source"], "asset_id": "00000000-0000-0000-0000-000000000000"}}
    assert c.put(f"/api/v1/clips/{clip['id']}/edl", headers=csrf(c),
                 json={"edl": moved, "base_version": 2}).status_code == 422
    oaid = uploaded(other, speech_video)
    stolen = {**edl, "broll": [{"t": 1, "d": 1, "asset_id": oaid, "license": "user_upload"}]}
    assert c.put(f"/api/v1/clips/{clip['id']}/edl", headers=csrf(c),
                 json={"edl": stolen, "base_version": 2}).status_code == 404
    assert other.put(f"/api/v1/clips/{clip['id']}/edl", headers=csrf(other),
                     json={"edl": edl, "base_version": 2}).status_code == 404

    # export version 2
    xj = c.post(f"/api/v1/clips/{clip['id']}/export", headers=csrf(c), json={}).json()
    assert xj["kind"] == "export" and run(xj["id"]) == "succeeded", c.get(f"/api/v1/jobs/{xj['id']}").json()
    xres = c.get(f"/api/v1/jobs/{xj['id']}").json()["result"]
    assert xres["version"] == 2 and xres["qc_passed"]
    ex = c.get(f"/api/v1/exports/{xres['export_id']}").json()
    assert ex["qc"]["passed"] and httpx.get(ex["url"], timeout=60).status_code == 200
    assert other.get(f"/api/v1/exports/{xres['export_id']}").status_code == 404
    assert c.get(f"/api/v1/clips/{clip['id']}/versions/1").json()["author"] == "ai"
