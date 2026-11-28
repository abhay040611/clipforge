"""End-to-end test stack: fresh database + bucket, then API (port 8100) and a Celery worker, until killed.

Used by web/playwright.config.ts. Everything is isolated from development data:
database `clipforge_e2e` (recreated each run), bucket `clipforge-e2e`, Redis broker db 4, mail written to files.
Also writes the test video to work/e2e/talk.mp4.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
E2E = ROOT / "work" / "e2e"


def main() -> None:
    os.environ.update({
        "ENV": "development", "S3_BUCKET": "clipforge-e2e", "MAIL_BACKEND": "file", "MAIL_DIR": str(E2E / "mail"),
        "BROKER_DB": "4", "RATE_LIMIT_PREFIX": "cf:e2e:", "CORS_ORIGINS": '["http://localhost:3100"]',
        "APP_BASE_URL": "http://localhost:3100", "LLM_PROVIDER": "none", "QUEUE_MODE": "celery",
        "WORKER_SCRATCH": str(E2E / "scratch"), "PYTHONUNBUFFERED": "1"})
    sys.path.insert(0, str(BACKEND))
    from sqlalchemy import create_engine, text

    from app.core.config import get_settings
    get_settings.cache_clear()
    s = get_settings()
    os.environ["DATABASE_URL"] = s.sqlalchemy_url(db="clipforge_e2e")
    admin = create_engine(s.sqlalchemy_url(db="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text('DROP DATABASE IF EXISTS "clipforge_e2e" WITH (FORCE)'))
        c.execute(text('CREATE DATABASE "clipforge_e2e"'))
    admin.dispose()
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, check=True)
    subprocess.run([sys.executable, "-m", "app.billing.seed"], cwd=BACKEND, check=True)  # plans (no provider keys)

    from app.services import storage
    storage.ensure_bucket()
    storage.delete_prefix("")

    import redis
    r = redis.Redis(host=s.redis_host, port=s.redis_port, password=s.redis_password.get_secret_value() or None, db=4)
    r.flushdb()  # e2e broker db only
    for k in redis.Redis(host=s.redis_host, port=s.redis_port,
                         password=s.redis_password.get_secret_value() or None).scan_iter("cf:e2e:*"):
        redis.Redis(host=s.redis_host, port=s.redis_port, password=s.redis_password.get_secret_value() or None).delete(k)

    E2E.mkdir(parents=True, exist_ok=True)
    for f in (E2E / "mail").glob("*.txt"):
        f.unlink()
    video = E2E / "talk.mp4"
    if not video.exists():
        narr = ROOT / "samples" / "narration.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(narr), "-i", str(narr), "-f", "lavfi", "-i",
                        "anullsrc=r=48000:cl=mono:d=3", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
                        "-filter_complex", "[0:a]aresample=48000[a0];[1:a]aresample=48000[a1];"
                        "[a0][2:a][a1]concat=n=3:v=0:a=1[a]", "-map", "3:v", "-map", "[a]", "-shortest",
                        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(video)],
                       check=True)

    py = sys.executable
    celery = str(Path(py).with_name("celery.exe" if os.name == "nt" else "celery"))
    procs = [
        subprocess.Popen([py, "-m", "uvicorn", "app.main:app", "--port", "8100"], cwd=BACKEND),
        subprocess.Popen([celery, "-A", "app.workers.celery_app", "worker", "-Q", "gpu,cpu", "--pool=solo",
                          "--loglevel=INFO", "-n", "e2e@%h"], cwd=BACKEND),
    ]

    def stop(*_):
        for p in procs:
            p.terminate()
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(1)
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()


if __name__ == "__main__":
    main()
