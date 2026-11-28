"""Phase 11: performance work keeps the output the same. Real ffmpeg, real transcription, real storage."""
import subprocess
from pathlib import Path

import httpx
import numpy as np
import pytest

from app.core.config import get_settings
from app.editing import encoders, render_edl
from app.pipeline import proxy
from app.pipeline.transcribe_chunked import ChunkedTranscriber
from engine import render as erender
from engine.util import media_info
from tests.helpers import csrf, user_client
from tests.test_editing import build, speech  # noqa: F401  (session fixtures)
from tests.test_jobs import run, speech_video, submit, uploaded  # noqa: F401


def _ssim(a: Path, b: Path) -> float:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(a), "-i", str(b), "-lavfi",
                        "[0:v]setpts=N/30/TB[x];[1:v]setpts=N/30/TB[y];[x][y]ssim", "-f", "null", "-"],
                       capture_output=True, text=True, check=True)
    return float(r.stderr.rsplit("All:", 1)[1].split()[0])


def test_quarter_size_blur_looks_like_the_engine_layout(speech_video, tmp_path):  # noqa: F811
    outs = {}
    for name, graph in (("engine", erender.reframe_filter("blur", 1080, 1920)),
                        ("fast", render_edl.blur_fill(1080, 1920))):
        outs[name] = tmp_path / f"{name}.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-t", "5", "-i", str(speech_video), "-filter_complex",
                        f"[0:v]{graph},format=yuv420p[v]", "-map", "[v]", "-c:v", "ffv1", str(outs[name])], check=True)
    assert _ssim(outs["engine"], outs["fast"]) > 0.97


def _render(speech, tmp_path, name, encoder=None):  # noqa: F811
    src, info = speech[0], speech[1]
    edl, _ = build(speech)
    rep = render_edl.render(edl, src, {**info, "has_audio": True}, tmp_path / name, tmp_path / f"{name}.mp4", {},
                            None, encoder)
    return edl, rep


@pytest.mark.skipif(not encoders.nvenc_available(), reason="no NVENC on this machine")
def test_nvenc_render_passes_qc_like_x264(speech, tmp_path):  # noqa: F811
    edl, a = _render(speech, tmp_path, "x264", "x264")
    _, b = _render(speech, tmp_path, "nvenc", "nvenc")
    assert a["encoder"] == "x264" and b["encoder"] == "nvenc"
    assert a["passed"] and b["passed"], [c for c in b["checks"] if not c["ok"]]
    assert abs(a["measured"]["duration"] - b["measured"]["duration"]) < 1 / 30 + 1e-3
    assert _ssim(tmp_path / "x264.mp4", tmp_path / "nvenc.mp4") > 0.95


def test_failed_gpu_encode_falls_back_to_cpu(speech, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(encoders, "choose", lambda setting=None: "nvenc")
    real = encoders.args
    monkeypatch.setattr(encoders, "args", lambda n: ["-c:v", "h264_nvenc", "-preset", "no-such-preset"]
                        if n == "nvenc" else real(n))
    _, rep = _render(speech, tmp_path, "fallback")
    assert rep["encoder"] == "x264" and rep["passed"]


def test_loudness_converges_in_few_passes(speech, tmp_path):  # noqa: F811
    _, rep = _render(speech, tmp_path, "loud", "x264")
    t = rep["timings"]
    assert t["loudness_passes"] <= 3, t["loudness_trace"]
    assert abs(t["loudness_trace"][-1][1] - (-14.0)) <= 0.3
    assert rep["passed"] and set(t) >= {"loudness", "encode", "qc", "thumbnail"}


def test_prefetched_and_parallel_transcription_give_the_same_words(speech_video):  # noqa: F811
    info = media_info(speech_video)
    seq = ChunkedTranscriber("auto", None, log=lambda m: None, parallel=1)
    a = seq.run(speech_video, info["duration"], chunk_s=20, prefetch=False)
    b = seq.run(speech_video, info["duration"], chunk_s=20, prefetch=True)
    par = ChunkedTranscriber("auto", None, log=lambda m: None, parallel=2)
    c = par.run(speech_video, info["duration"], chunk_s=20)
    words = lambda t: [(w["word"], w["start"], w["end"]) for s in t["segments"] for w in s["words"]]  # noqa: E731
    assert len(a["chunk_languages"]) == 3 and len(words(a)) > 50
    assert words(a) == words(b)
    if par.device == "cuda":
        assert c["parallel"] == 2
    assert words(c) == words(a) and c["language"] == a["language"] and c["chunk_languages"] == a["chunk_languages"]


def test_proxy_size_and_keyframes(speech_video, tmp_path):  # noqa: F811
    assert proxy.size(1920, 1080) == (960, 540) and proxy.size(1080, 1920) == (540, 960)
    assert proxy.size(640, 360) == (640, 360)  # never upscaled
    out = tmp_path / "p.mp4"
    info = proxy.make(speech_video, out, 1280, 720, 30)
    m = media_info(out)
    assert (m["width"], m["height"]) == (960, 540) and abs(m["duration"] - media_info(speech_video)["duration"]) < 0.2
    keys = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-skip_frame", "nokey", "-show_entries",
                           "frame=pts_time", "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout.split()
    gaps = np.diff([float(k) for k in keys])
    assert gaps.max() <= 0.51 and info["bytes"] < speech_video.stat().st_size


# ------------------------------------------------------------------ source cache
def _cache(monkeypatch, tmp_path, gb=1.0, ttl=6.0):
    s = get_settings()
    monkeypatch.setattr(s, "source_cache_dir", str(tmp_path / "cache"))
    monkeypatch.setattr(s, "source_cache_gb", gb)
    monkeypatch.setattr(s, "source_cache_ttl_h", ttl)
    from app.services import source_cache
    return source_cache


def test_source_cache_hit_miss_eviction_and_ttl(monkeypatch, tmp_path):
    import os
    import time
    sc = _cache(monkeypatch, tmp_path, gb=1500 / 1e9)
    calls = []

    def dl(size):
        def f(dest):
            calls.append(dest)
            dest.write_bytes(b"x" * size)
        return f
    p1, hit = sc.get("users/u/source/a.mp4", dl(1000))
    assert not hit and p1.read_bytes() == b"x" * 1000
    p1b, hit = sc.get("users/u/source/a.mp4", dl(1000))
    assert hit and p1b == p1 and len(calls) == 1
    p2, _ = sc.get("users/u/source/b.mp4", dl(1000))  # 2000 bytes > 1500 cap: least recently used goes
    assert p2.exists() and not p1.exists()
    old = time.time() - 7 * 3600
    os.utime(p2, (old, old))
    p3, _ = sc.get("users/u/source/c.mp4", dl(10))  # b unused for 7 h > 6 h ttl
    assert p3.exists() and not p2.exists()

    def broken(dest):
        dest.write_bytes(b"half")
        raise OSError("network")
    with pytest.raises(OSError):
        sc.get("users/u/source/d.mp4", broken)
    assert sorted(p.name for p in (tmp_path / "cache").iterdir()) == [p3.name]  # no half-written file left


@pytest.mark.usefixtures("api")
def test_jobs_reuse_cached_source_and_editor_gets_the_proxy(speech_video, monkeypatch, tmp_path):  # noqa: F811
    from app.services import storage
    _cache(monkeypatch, tmp_path)
    downloads = []
    real_s3 = storage.s3

    class Counting:
        def __init__(self, c):
            self.c = c

        def download_file(self, bucket, key, dest, *a, **k):
            downloads.append(key)
            return self.c.download_file(bucket, key, dest, *a, **k)

        def __getattr__(self, n):
            return getattr(self.c, n)
    monkeypatch.setattr(storage, "s3", lambda: Counting(real_s3()))
    c = user_client("fast@example.com")
    asset = uploaded(c, speech_video)
    job = submit(c, kind="analyze", asset_id=asset).json()
    assert run(job["id"]) == "succeeded"
    assert c.get(f"/api/v1/assets/{asset}/preview").json()["proxy"] is False  # before the background proxy task
    from app.services import jobs as jobsvc
    import uuid as _uuid
    made = jobsvc.make_proxy(_uuid.UUID(asset))  # what the clipforge.make_proxy worker task runs
    assert made["status"] == "ok" and made["width"] == 960
    assert jobsvc.make_proxy(_uuid.UUID(asset))["status"] == "skipped"  # idempotent
    mom = submit(c, kind="moments", asset_id=asset, preset="podcast_viral", count=2).json()
    assert run(mom["id"]) == "succeeded"
    cands = c.get(f"/api/v1/jobs/{mom['id']}/candidates").json()
    for cand in cands[:2]:
        e = c.post("/api/v1/clips", headers=csrf(c), json={"candidate_id": cand["id"], "aspect": "9:16"}).json()
        assert run(e["id"]) == "succeeded"
    source_downloads = [k for k in downloads if "/source/" in k]
    assert len(source_downloads) == 1, downloads  # analyze downloaded it; proxy + both edits used the cache

    pv = c.get(f"/api/v1/assets/{asset}/preview").json()
    assert pv["proxy"] is True and (pv["width"], pv["height"]) == (960, 540)
    head = httpx.get(pv["url"], headers={"Range": "bytes=0-1023"}, timeout=30)
    assert head.status_code in (200, 206) and "attachment" not in head.headers.get("content-disposition", "")
    other = user_client("nosy@example.com")
    assert other.get(f"/api/v1/assets/{asset}/preview").status_code == 404

    # deleting the project deletes the proxy too
    from app.db import session as dbs
    from app.db.models import MediaAsset
    with dbs._factory() as db:
        a = db.get(MediaAsset, _uuid.UUID(asset))
        px_key, pid = a.probe["proxy"]["key"], str(a.project_id)
    assert storage.head(px_key) is not None
    assert c.delete(f"/api/v1/projects/{pid}", headers=csrf(c)).status_code == 200
    assert storage.head(px_key) is None


@pytest.mark.usefixtures("api")
def test_account_with_clips_and_exports_can_be_deleted(speech_video, migrated):  # noqa: F811
    """Found in Phase 11: a project delete reached each export twice (cascade + SET NULL) and Postgres refused it,
    so any user with an export got a 500 deleting their account. Exports now go first."""
    from tests.helpers import PW
    from tests.test_jobs import sql
    c = user_client("leaving@example.com")
    asset = uploaded(c, speech_video)
    assert run(submit(c, kind="analyze", asset_id=asset).json()["id"]) == "succeeded"
    mom = submit(c, kind="moments", asset_id=asset, preset="podcast_viral", count=1).json()
    assert run(mom["id"]) == "succeeded"
    cand = c.get(f"/api/v1/jobs/{mom['id']}/candidates").json()[0]
    e = c.post("/api/v1/clips", headers=csrf(c), json={"candidate_id": cand["id"], "aspect": "9:16"}).json()
    assert run(e["id"]) == "succeeded"
    assert sql(migrated, "SELECT count(*) FROM exports")[0][0] == 1
    r = c.request("DELETE", "/api/v1/me", headers=csrf(c), json={"password": PW, "confirm": "DELETE"})
    assert r.status_code == 200, r.text
    assert sql(migrated, "SELECT count(*) FROM exports")[0][0] == 0
    assert sql(migrated, "SELECT count(*) FROM clips")[0][0] == 0
    assert sql(migrated, "SELECT status FROM users WHERE email LIKE 'deleted+%'")[0][0] == "deleted"
