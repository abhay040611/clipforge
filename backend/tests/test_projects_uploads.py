"""Projects, uploads (real presigned PUT to S3 + ffprobe validation), user isolation, RBAC."""
import subprocess
import uuid

import httpx
import pytest
from sqlalchemy import create_engine, text

from tests.helpers import client, csrf, user_client

pytestmark = pytest.mark.usefixtures("api")


@pytest.fixture(scope="session")
def tiny_video(tmp_path_factory):
    out = tmp_path_factory.mktemp("media") / "tiny.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30:duration=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", str(out)], check=True)
    return out


def project(c, name="Podcast ep 1"):
    r = c.post("/api/v1/projects", json={"name": name}, headers=csrf(c))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def upload(c, pid, data: bytes, filename="ep1.mp4", declared=None):
    r = c.post("/api/v1/uploads", headers=csrf(c),
               json={"project_id": pid, "filename": filename, "size_bytes": declared or len(data)})
    assert r.status_code == 201, r.text
    t = r.json()
    put = httpx.put(t["url"], content=data, headers=t["headers"], timeout=30)
    assert put.status_code == 200, put.text
    return t["asset_id"], c.post(f"/api/v1/uploads/{t['asset_id']}/complete", headers=csrf(c))


def test_upload_validates_real_video(tiny_video):
    c = user_client("pat@example.com")
    pid = project(c)
    aid, r = upload(c, pid, tiny_video.read_bytes())
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["status"] == "validated" and a["width"] == 320 and a["height"] == 240 and a["has_audio"]
    assert 1.9 < a["duration_s"] < 2.2
    d = c.get(f"/api/v1/assets/{aid}/download").json()
    got = httpx.get(d["url"], timeout=30)
    assert got.status_code == 200 and got.content == tiny_video.read_bytes()
    assert "X-Amz-Signature" in d["url"] and "X-Amz-Expires=900" in d["url"]
    assert c.post(f"/api/v1/uploads/{aid}/complete", headers=csrf(c)).status_code == 409


def test_fake_video_rejected_and_deleted(migrated):
    c = user_client("quinn@example.com")
    pid = project(c)
    aid, r = upload(c, pid, b"this is not a video at all, just text pretending" * 100, "evil.mp4")
    assert r.status_code == 422
    assert c.get(f"/api/v1/assets/{aid}").json()["status"] == "rejected"
    from app.services import storage
    eng = create_engine(migrated)
    with eng.connect() as conn:
        key = conn.execute(text("SELECT storage_key FROM media_assets WHERE id = :i"), {"i": aid}).scalar_one()
    eng.dispose()
    assert storage.head(key) is None


@pytest.mark.parametrize("payload", [
    b"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nhttp://169.254.169.254/latest/meta-data/\n#EXT-X-ENDLIST\n",
    b"ffconcat version 1.0\nfile 'http://127.0.0.1:55432/'\n",
    b"<?xml version='1.0'?><MPD xmlns='urn:mpeg:dash:schema:mpd:2011'></MPD>",
])
def test_playlist_disguised_as_video_rejected(payload):
    """SSRF guard: playlists would make ffprobe fetch internal URLs; they must be refused before probing."""
    c = user_client("ssrf@example.com")
    _, r = upload(c, project(c), payload, "innocent.mp4")
    assert r.status_code == 422


def test_sniffer_accepts_real_containers(tiny_video):
    from app.api.projects import sniff_container
    assert sniff_container(tiny_video.read_bytes()[:64]) == "mov"
    assert sniff_container(b"\x1a\x45\xdf\xa3" + b"\0" * 60) == "matroska"
    assert sniff_container(b"RIFF\0\0\0\0AVI LIST") == "avi"
    assert sniff_container(b"#EXTM3U\n") is None


def test_size_mismatch_rejected(tiny_video):
    c = user_client("rita@example.com")
    _, r = upload(c, project(c), tiny_video.read_bytes(), declared=10)
    assert r.status_code == 422


@pytest.mark.parametrize("name", ["virus.exe", "notes.txt", "clip.mp4.php", "noext"])
def test_disallowed_extensions(name):
    c = user_client("sam@example.com")
    r = c.post("/api/v1/uploads", headers=csrf(c), json={"project_id": project(c), "filename": name, "size_bytes": 10})
    assert r.status_code == 415


def test_path_traversal_filename_never_reaches_storage(migrated):
    c = user_client("tara@example.com")
    r = c.post("/api/v1/uploads", headers=csrf(c),
               json={"project_id": project(c), "filename": "../../../etc/passwd/..\\..\\x.mp4", "size_bytes": 10})
    assert r.status_code == 201
    eng = create_engine(migrated)
    with eng.connect() as conn:
        key, name = conn.execute(text("SELECT storage_key, original_filename FROM media_assets")).one()
    eng.dispose()
    assert ".." not in key and key.startswith("users/") and key.endswith(".mp4")
    assert name == "x.mp4"
    assert "X-Amz-Signature" in r.json()["url"]


def test_unverified_users_cannot_upload():
    c = user_client("uma@example.com", verify=False)
    r = c.post("/api/v1/uploads", headers=csrf(c), json={"project_id": project(c), "filename": "a.mp4", "size_bytes": 1})
    assert r.status_code == 403


def test_user_isolation(tiny_video):
    a = user_client("victor@example.com")
    b = user_client("wendy@example.com")
    pid = project(a, "Victor's secret project")
    aid, r = upload(a, pid, tiny_video.read_bytes())
    assert r.status_code == 200
    # B can't see, read, list, download, complete, upload into, or delete A's things -> 404 (no existence leak)
    assert b.get("/api/v1/projects").json() == []
    assert b.get(f"/api/v1/projects/{pid}").status_code == 404
    assert b.get(f"/api/v1/projects/{pid}/assets").status_code == 404
    assert b.get(f"/api/v1/assets/{aid}").status_code == 404
    assert b.get(f"/api/v1/assets/{aid}/download").status_code == 404
    assert b.post(f"/api/v1/uploads/{aid}/complete", headers=csrf(b)).status_code == 404
    assert b.post("/api/v1/uploads", headers=csrf(b),
                  json={"project_id": pid, "filename": "x.mp4", "size_bytes": 5}).status_code == 404
    assert b.request("DELETE", f"/api/v1/projects/{pid}", headers=csrf(b)).status_code == 404
    assert b.get(f"/api/v1/projects/{uuid.uuid4()}").status_code == 404
    # A still has everything
    assert a.get(f"/api/v1/projects/{pid}").status_code == 200
    assert a.get(f"/api/v1/assets/{aid}").json()["status"] == "validated"


def test_anonymous_requests_rejected():
    c = client()
    for method, path in [("GET", "/api/v1/projects"), ("POST", "/api/v1/projects"), ("POST", "/api/v1/uploads"),
                         ("GET", "/api/v1/me"), ("GET", "/api/v1/admin/users")]:
        assert c.request(method, path, json={}).status_code == 401, path


def test_delete_project_removes_media(tiny_video, migrated):
    c = user_client("xena@example.com")
    pid = project(c)
    aid, _ = upload(c, pid, tiny_video.read_bytes())
    eng = create_engine(migrated)
    with eng.connect() as conn:
        key = conn.execute(text("SELECT storage_key FROM media_assets WHERE id = :i"), {"i": aid}).scalar_one()
    eng.dispose()
    assert c.request("DELETE", f"/api/v1/projects/{pid}", headers=csrf(c)).status_code == 200
    from app.services import storage
    assert storage.head(key) is None


def test_admin_rbac(migrated):
    user = user_client("yuri@example.com")
    adm = user_client("zoe@example.com")
    eng = create_engine(migrated)
    with eng.begin() as conn:
        conn.execute(text("UPDATE users SET role = 'admin' WHERE email = 'zoe@example.com'"))
        uid = conn.execute(text("SELECT id FROM users WHERE email = 'yuri@example.com'")).scalar_one()
    eng.dispose()
    assert user.get("/api/v1/admin/users").status_code == 403
    assert user.post(f"/api/v1/admin/users/{uid}/role", headers=csrf(user), json={"role": "admin"}).status_code == 403
    assert adm.get("/api/v1/admin/users").json()["total"] == 2
    # suspend -> the user's session dies immediately and login is refused
    assert adm.post(f"/api/v1/admin/users/{uid}/status", headers=csrf(adm), json={"status": "suspended"}).status_code == 200
    assert user.get("/api/v1/me").status_code == 401
    assert c_login_status("yuri@example.com") == 401
    actions = [e["action"] for e in adm.get("/api/v1/admin/audit").json()]
    assert "admin.user_status" in actions and "auth.login" in actions


def c_login_status(email):
    from tests.helpers import login
    return login(client(), email).status_code


def test_security_headers():
    r = client().get("/api/v1/health")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
