"""Admin operations: system health, all-user jobs, stuck-job reaper, feature flags, error log, analytics.
Plus the signed-in user's own usage. Admin routes: 'admin' (writes) and 'support' (reads)."""
from __future__ import annotations

import shutil
import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import cast, func, select, text, Date
from sqlalchemy.orm import Session as DB

from app.api.deps import client_ip, current_user, require_role
from app.api.jobs import job_out
from app.core.config import get_settings
from app.db.models import (AIProviderCall, AuditLog, CreditLedger, Export, FeatureFlag, Job, MediaAsset, PaymentEvent,
                           User)
from app.db.session import get_db
from app.services import jobs as jobsvc
from app.services.audit import audit
from app.services.flags import KNOWN

router = APIRouter(prefix="/api/v1", tags=["admin"])
staff = require_role("admin", "support")
admin_only = require_role("admin")


class FlagIn(BaseModel):
    enabled: bool


def _check(fn):
    t0 = time.perf_counter()
    try:
        detail = fn()
        return {"ok": True, "ms": round((time.perf_counter() - t0) * 1000, 1), **(detail or {})}
    except Exception as e:  # noqa: BLE001 - report, never raise
        return {"ok": False, "ms": round((time.perf_counter() - t0) * 1000, 1), "error": e.__class__.__name__}


@router.get("/admin/health")
def health(_: User = Depends(staff), db: DB = Depends(get_db)):
    s = get_settings()

    def database():
        rev = db.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
        return {"schema_revision": rev}

    def redis_check():
        from app.core.ratelimit import client
        client().ping()
        import redis
        b = redis.Redis(host=s.redis_host, port=s.redis_port, password=s.redis_password.get_secret_value() or None,
                        db=s.broker_db, socket_timeout=2)
        return {"queues": {q: b.llen(q) for q in ("gpu", "cpu")}}

    def storage_check():
        from app.services import storage
        storage.s3().head_bucket(Bucket=storage.bucket())
        return {"bucket": storage.bucket()}

    def workers():
        if s.queue_mode != "celery":
            return {"mode": s.queue_mode, "workers": []}
        from app.workers.celery_app import celery_app
        replies = celery_app.control.ping(timeout=1.0) or []
        return {"workers": sorted(k for r in replies for k in r)}

    def disk():
        path = s.worker_scratch if shutil.os.path.isdir(s.worker_scratch) else "."
        u = shutil.disk_usage(path)
        return {"free_gb": round(u.free / 1e9, 1), "used_pct": round(100 * u.used / u.total, 1)}

    from app.billing import providers
    from app.intelligence.llm import default_provider
    llm = default_provider()
    return {"database": _check(database), "redis": _check(redis_check), "storage": _check(storage_check),
            "workers": _check(workers), "disk": _check(disk),
            "ffmpeg": {"ok": shutil.which("ffmpeg") is not None},
            "ai_provider": {"configured": llm is not None, "provider": s.llm_provider,
                            "model": s.llm_model if llm else None},
            "payments": {name: p.configured() for name, p in providers.PROVIDERS.items()},
            "env": s.env}


@router.get("/admin/jobs")
def all_jobs(status: str | None = None, kind: str | None = None, limit: int = 100, _: User = Depends(staff),
             db: DB = Depends(get_db)):
    q = select(Job, User.email).join(User, User.id == Job.user_id).order_by(Job.created_at.desc())
    if status:
        q = q.where(Job.status == status)
    if kind:
        q = q.where(Job.kind == kind)
    return [{**job_out(j), "email": email} for j, email in db.execute(q.limit(max(1, min(limit, 500)))).all()]


@router.post("/admin/jobs/{job_id}/cancel")
def admin_cancel(job_id: uuid.UUID, request: Request, actor: User = Depends(admin_only), db: DB = Depends(get_db)):
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(404, "Not found.")
    if job.status in jobsvc.TERMINAL:
        raise HTTPException(409, f"Job already {job.status}.")
    job = jobsvc.request_cancel(db, job)
    audit(db, "admin.job_cancel", actor.id, "job", job.id, client_ip(request))
    db.commit()
    return job_out(job)


@router.post("/admin/jobs/reap")
def reap(request: Request, queued_minutes: int = 60, running_minutes: int = 30, actor: User = Depends(admin_only),
         db: DB = Depends(get_db)):
    """Fail jobs that are stuck (queued with no worker, or running without any progress) and return their credits."""
    out = reap_stuck(db, queued_minutes, running_minutes)
    audit(db, "admin.jobs_reaped", actor.id, "jobs", None, client_ip(request), **out)
    db.commit()
    return out


def reap_stuck(db: DB, queued_minutes: int = 60, running_minutes: int = 30) -> dict:
    now = datetime.now(timezone.utc)
    stale_q = db.scalars(select(Job).where(Job.status == "queued", Job.created_at < now - timedelta(minutes=queued_minutes))).all()
    last_event = select(func.max(text("job_events.created_at"))).select_from(text("job_events")).where(
        text("job_events.job_id = jobs.id")).scalar_subquery()
    stale_r = db.scalars(select(Job).where(Job.status == "running",
                                           func.coalesce(last_event, Job.started_at) < now - timedelta(minutes=running_minutes))).all()
    reaped = []
    for job in [*stale_q, *stale_r]:
        locked = db.scalar(select(Job).where(Job.id == job.id, Job.status.in_(("queued", "running"))).with_for_update())
        if not locked:
            continue
        jobsvc._settle(db, locked, None)
        locked.status, locked.error_code, locked.finished_at = "failed", "stuck", func.now()
        locked.error_detail = "The job stopped making progress and was stopped; your credits were returned."
        jobsvc.event(db, locked.id, "failed", None, locked.error_detail)
        reaped.append(str(locked.id))
    db.commit()
    return {"reaped": len(reaped), "job_ids": reaped}


@router.get("/admin/flags")
def flags(_: User = Depends(staff), db: DB = Depends(get_db)):
    rows = {f.key: f for f in db.scalars(select(FeatureFlag))}
    return [{"key": k, "description": d, "enabled": rows[k].enabled if k in rows else True,
             "updated_at": rows[k].updated_at.isoformat() if k in rows else None} for k, d in KNOWN.items()]


@router.put("/admin/flags/{key}")
def set_flag(key: str, body: FlagIn, request: Request, actor: User = Depends(admin_only), db: DB = Depends(get_db)):
    if key not in KNOWN:
        raise HTTPException(404, "Unknown flag.")
    f = db.get(FeatureFlag, key) or FeatureFlag(key=key)
    f.enabled, f.updated_at = body.enabled, datetime.now(timezone.utc)
    db.add(f)
    audit(db, "admin.flag", actor.id, "flag", key, client_ip(request), enabled=body.enabled)
    db.commit()
    return {"key": key, "enabled": f.enabled}


@router.get("/admin/errors")
def errors(limit: int = 50, _: User = Depends(staff), db: DB = Depends(get_db)):
    lim = max(1, min(limit, 200))
    failed = db.execute(select(Job, User.email).join(User, User.id == Job.user_id).where(Job.status == "failed")
                        .order_by(Job.finished_at.desc().nullslast()).limit(lim)).all()
    logged = db.scalars(select(AuditLog).where(AuditLog.action.in_(
        ("billing.webhook_failed", "billing.webhook_rejected", "account.media_cleanup_failed")))
        .order_by(AuditLog.id.desc()).limit(lim)).all()
    return {"failed_jobs": [{"id": str(j.id), "kind": j.kind, "email": e, "error_code": j.error_code,
                             "error": j.error_detail, "attempts": j.attempts,
                             "finished_at": j.finished_at.isoformat() if j.finished_at else None} for j, e in failed],
            "events": [{"action": a.action, "target": a.target_id, "meta": a.meta, "at": a.created_at.isoformat()}
                       for a in logged],
            "unprocessed_webhooks": db.scalar(select(func.count()).select_from(PaymentEvent)
                                              .where(PaymentEvent.processed_at.is_(None)))}


def _days(days: int):
    return datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 365)))


@router.get("/admin/analytics")
def analytics(days: int = 30, _: User = Depends(staff), db: DB = Depends(get_db)):
    since = _days(days)
    day = lambda col: cast(col, Date)  # noqa: E731

    def series(q):
        return [{"day": d.isoformat(), "value": float(v or 0)} for d, v in db.execute(q).all()]
    return {
        "days": days,
        "new_users": series(select(day(User.created_at), func.count()).where(User.created_at >= since)
                            .group_by(day(User.created_at)).order_by(day(User.created_at))),
        "minutes_uploaded": series(select(day(MediaAsset.created_at), func.sum(MediaAsset.duration_s) / 60)
                                   .where(MediaAsset.created_at >= since, MediaAsset.kind == "source",
                                          MediaAsset.upload_status == "validated")
                                   .group_by(day(MediaAsset.created_at)).order_by(day(MediaAsset.created_at))),
        "exports": series(select(day(Export.created_at), func.count()).where(Export.created_at >= since)
                          .group_by(day(Export.created_at)).order_by(day(Export.created_at))),
        "jobs_by_status": {f"{k}:{s}": n for k, s, n in db.execute(
            select(Job.kind, Job.status, func.count()).where(Job.created_at >= since).group_by(Job.kind, Job.status)).all()},
        "ai_cost_usd": float(db.scalar(select(func.coalesce(func.sum(AIProviderCall.cost_usd), 0))
                                       .where(AIProviderCall.created_at >= since)) or 0),
        # ledger delta = change in available credits; hold (-h) + capture (+unused) / release (+h) nets to -charged
        "credits_charged": int(-(db.scalar(select(func.coalesce(func.sum(CreditLedger.delta), 0)).where(
            CreditLedger.created_at >= since, CreditLedger.kind.in_(("hold", "capture", "release")))) or 0)),
        "totals": {"users": db.scalar(select(func.count()).select_from(User).where(User.status == "active")),
                   "jobs": db.scalar(select(func.count()).select_from(Job))},
    }


@router.get("/usage")
def my_usage(days: int = 30, user: User = Depends(current_user), db: DB = Depends(get_db)):
    """The signed-in user's own usage: credits charged, minutes analysed, clips exported, per day."""
    since = _days(days)
    day = lambda col: cast(col, Date)  # noqa: E731
    charged = db.execute(select(day(CreditLedger.created_at), func.sum(CreditLedger.delta)).where(
        CreditLedger.user_id == user.id, CreditLedger.created_at >= since,
        CreditLedger.kind.in_(("hold", "capture", "release"))).group_by(day(CreditLedger.created_at))
        .order_by(day(CreditLedger.created_at))).all()
    minutes = db.execute(select(day(Job.finished_at), func.sum(MediaAsset.duration_s) / 60).join(
        MediaAsset, MediaAsset.id == Job.source_asset_id).where(
        Job.user_id == user.id, Job.kind == "analyze", Job.status == "succeeded", Job.finished_at >= since)
        .group_by(day(Job.finished_at)).order_by(day(Job.finished_at))).all()
    exports = db.execute(select(day(Export.created_at), func.count()).where(
        Export.user_id == user.id, Export.created_at >= since).group_by(day(Export.created_at))
        .order_by(day(Export.created_at))).all()
    return {"days": days,
            "credits_used": [{"day": d.isoformat(), "value": int(-(v or 0))} for d, v in charged],
            "minutes_analysed": [{"day": d.isoformat(), "value": round(float(v or 0), 1)} for d, v in minutes],
            "exports": [{"day": d.isoformat(), "value": int(v)} for d, v in exports],
            "totals": {"credits_used": int(-sum(v or 0 for _, v in charged)),
                       "minutes_analysed": round(sum(float(v or 0) for _, v in minutes), 1),
                       "exports": int(sum(v for _, v in exports))}}
