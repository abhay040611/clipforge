"""A real Celery worker process consumes jobs from Redis (Windows: --pool=solo) and runs them against the test DB."""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app.core.config import get_settings
from tests.helpers import csrf, user_client
from tests.test_jobs import speech_video, uploaded  # noqa: F401  (fixture re-export)

pytestmark = pytest.mark.usefixtures("api")
BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture()
def worker(migrated, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "queue_mode", "celery")
    from app.workers.celery_app import celery_app
    celery_app.control.purge()  # test broker db only (BROKER_DB=3)
    env = {**os.environ, "DATABASE_URL": migrated, "QUEUE_MODE": "celery", "PYTHONUNBUFFERED": "1"}
    log = tmp_path / "worker.log"
    exe = Path(sys.executable).with_name("celery.exe" if os.name == "nt" else "celery")
    proc = subprocess.Popen([str(exe), "-A", "app.workers.celery_app", "worker", "-Q", "gpu,cpu", "--pool=solo",
                             "--loglevel=INFO", "-n", f"test-{os.getpid()}@%h"], cwd=BACKEND, env=env,
                            stdout=open(log, "w"), stderr=subprocess.STDOUT)
    deadline = time.time() + 60
    while time.time() < deadline and "ready" not in log.read_text(errors="replace"):
        assert proc.poll() is None, log.read_text(errors="replace")
        time.sleep(0.5)
    yield proc, log
    proc.terminate()
    try:
        proc.wait(15)
    except subprocess.TimeoutExpired:
        proc.kill()


def wait_for(c, job_id, timeout=300):
    deadline = time.time() + timeout
    while time.time() < deadline:
        j = c.get(f"/api/v1/jobs/{job_id}").json()
        if j["status"] in ("succeeded", "failed", "cancelled"):
            return j
        time.sleep(1)
    raise AssertionError(f"job {job_id} did not finish: {j}")


def test_real_worker_runs_analyze_then_render(worker, speech_video):  # noqa: F811
    proc, log = worker
    c = user_client("wes@example.com")
    aid = uploaded(c, speech_video)
    j = c.post("/api/v1/jobs", headers=csrf(c), json={"kind": "analyze", "asset_id": aid}).json()
    done = wait_for(c, j["id"])
    assert done["status"] == "succeeded", (done["error_code"], done["error"], log.read_text(errors="replace")[-1500:])
    r = c.post("/api/v1/jobs", headers=csrf(c), json={"kind": "render", "asset_id": aid,
                                                      "clips": [{"start": 1, "end": 25}]}).json()
    done = wait_for(c, r["id"])
    assert done["status"] == "succeeded", (done["error_code"], done["error"], log.read_text(errors="replace")[-1500:])
    assert done["result"]["clips"][0]["qc_passed"]
    text = log.read_text(errors="replace")
    assert "clipforge.run_job" in text and proc.poll() is None
