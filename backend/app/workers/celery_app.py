"""Celery worker. The broker only carries job ids; state lives in Postgres.

Queues: gpu (analyze: transcription) and cpu (render). Scale each worker type independently:
  .venv\\Scripts\\celery.exe -A app.workers.celery_app worker -Q gpu --pool=solo --concurrency=1 -n gpu@%h
  .venv\\Scripts\\celery.exe -A app.workers.celery_app worker -Q cpu --pool=solo -n cpu@%h
Windows has no supported prefork pool, so --pool=solo there (one job per worker process); Linux can use prefork.
"""
from __future__ import annotations

import logging

from celery import Celery
from celery.signals import worker_process_init

from app.core.config import get_settings

s = get_settings()
celery_app = Celery("clipforge", broker=s.broker_url)
celery_app.conf.update(
    task_acks_late=True,                 # a crashed worker's job is redelivered
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,        # long jobs: don't hoard tasks
    task_default_queue="cpu",
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 6 * 3600},  # longer than the longest job
    task_ignore_result=True,
)


@worker_process_init.connect
def _init(**_):
    logging.basicConfig(level=logging.INFO)
    from app.core.observability import init_errors
    init_errors("worker")


@celery_app.task(name="clipforge.run_job")
def run_job_task(job_id: str) -> str:
    from app.services import jobs
    try:
        return jobs.run_job(job_id)
    except Exception as e:  # never leave a job stuck in queued/running with credits held
        logging.getLogger("clipforge.worker").exception("job %s: unhandled worker error", job_id)
        jobs.fail_unhandled(job_id, e)
        return "failed"


# Periodic housekeeping (run a scheduler with:  celery -A app.workers.celery_app beat).
celery_app.conf.beat_schedule = {"reap-stuck-jobs": {"task": "clipforge.reap_stuck_jobs", "schedule": 15 * 60.0}}


@celery_app.task(name="clipforge.reap_stuck_jobs")
def reap_stuck_jobs_task() -> dict:
    from app.api.admin_ops import reap_stuck
    from app.db import session as dbs
    dbs.engine()
    with dbs._factory() as db:
        return reap_stuck(db)


@celery_app.task(name="clipforge.make_proxy")
def make_proxy_task(asset_id: str) -> dict:
    """Editor proxy after an analysis (render queue). Never fails a user job; logged if it can't be made."""
    from app.services import jobs
    return jobs.make_proxy(asset_id)
