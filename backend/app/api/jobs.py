"""Jobs (analyze, render), live progress over SSE, cancel/retry, outputs, credits."""
from __future__ import annotations

import asyncio
import json
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from app.api.deps import client_ip, current_user, verified_user
from app.api.projects import own_asset
from app.core import ratelimit
from app.core.config import get_settings
from app.db import session as dbs
from app.db.models import CreditLedger, Job, JobEvent, MediaAsset, User
from app.db.session import get_db
from app.services import credits, jobs, storage
from app.services.audit import audit

router = APIRouter(prefix="/api/v1", tags=["jobs"])


class ClipIn(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    title: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def _span(self):
        if not 3 <= self.end - self.start <= 180:
            raise ValueError("each clip must be 3-180 seconds long")
        return self


class AutoMoments(BaseModel):
    preset: str = "podcast_viral"
    count: int = Field(default=8, ge=1, le=20)
    use_ai: bool = True


class JobIn(BaseModel):
    kind: Literal["analyze", "moments", "render"]
    asset_id: uuid.UUID
    language: str | None = Field(default=None, pattern=r"^[a-z]{2,3}$")
    clips: list[ClipIn] | None = None
    candidate_ids: list[uuid.UUID] | None = None  # render: use AI/heuristic candidates instead of explicit times
    preset: str = "podcast_viral"                # moments
    count: int = Field(default=8, ge=1, le=20)   # moments
    use_ai: bool = True                          # moments: False = heuristic only (no AI cost)
    auto_moments: AutoMoments | None = None      # analyze: find clips automatically when it finishes
    platform: Literal["shorts", "tiktok", "instagram"] | None = None
    captions: bool = True
    idempotency_key: str | None = Field(default=None, max_length=128)


def job_out(j: Job) -> dict:
    return {"id": str(j.id), "kind": j.kind, "status": j.status, "stage": j.stage, "progress": j.progress,
            "attempts": j.attempts, "max_attempts": j.max_attempts, "credits_held": j.credits_held,
            "error_code": j.error_code, "error": j.error_detail, "result": j.result,
            "asset_id": str(j.source_asset_id) if j.source_asset_id else None,
            "project_id": str(j.project_id) if j.project_id else None, "cancel_requested": j.cancel_requested,
            "created_at": j.created_at.isoformat(),
            "finished_at": j.finished_at.isoformat() if j.finished_at else None}


def own_job(db: DB, user: User, job_id) -> Job:
    j = db.scalar(select(Job).where(Job.id == job_id, Job.user_id == user.id))
    if not j:
        raise HTTPException(404, "Not found.")
    return j


@router.post("/jobs", status_code=202)
def create_job(body: JobIn, request: Request, user: User = Depends(verified_user), db: DB = Depends(get_db)):
    s = get_settings()
    ratelimit.hit("jobs-user", str(user.id), limit=60, window_s=3600)
    asset = own_asset(db, user, body.asset_id)
    if asset.kind != "source" or asset.upload_status != "validated":
        raise HTTPException(409, "This video isn't ready for processing.")
    from app.billing import service as billing
    lim = billing.limits(db, user.id)
    if body.kind == "analyze" and (asset.duration_s or 0) > lim["max_source_minutes"] * 60:
        raise HTTPException(403, f"This video is longer than your plan allows ({lim['max_source_minutes']} min). "
                                 f"Upgrade your plan or upload a shorter part.")
    if body.kind == "moments" and body.count > lim["max_clips_per_job"]:
        body.count = lim["max_clips_per_job"]  # capped to the plan, not refused (the default is 8)
    if body.kind == "analyze" and body.auto_moments and body.auto_moments.count > lim["max_clips_per_job"]:
        body.auto_moments.count = lim["max_clips_per_job"]
    params: dict = {"language": body.language}
    if body.kind == "analyze" and body.auto_moments:
        from app.intelligence import presets
        if body.auto_moments.preset not in presets.PRESETS:
            raise HTTPException(422, "unknown preset")
        params["auto_moments"] = body.auto_moments.model_dump()
    if body.kind == "moments":
        from app.intelligence import presets
        if body.preset not in presets.PRESETS:
            raise HTTPException(422, f"unknown preset; choose from {', '.join(presets.PRESETS)}")
        params.update(preset=body.preset, count=body.count, use_ai=body.use_ai)
    if body.kind == "render" and body.candidate_ids:
        from app.db.models import ClipCandidate
        cands = db.scalars(select(ClipCandidate).join(Job, Job.id == ClipCandidate.job_id)
                           .where(ClipCandidate.id.in_(body.candidate_ids), ClipCandidate.user_id == user.id,
                                  Job.source_asset_id == asset.id)).all()
        if len(cands) != len(set(body.candidate_ids)):
            raise HTTPException(404, "Candidate not found.")
        order = {cid: i for i, cid in enumerate(body.candidate_ids)}
        body.clips = [ClipIn(start=c.start_s, end=c.end_s, title=(c.title or None) and c.title[:80])
                      for c in sorted(cands, key=lambda c: order[c.id])]
    if body.kind == "render":
        if not body.clips:
            raise HTTPException(422, "clips are required for a render job")
        if len(body.clips) > s.max_clips_per_job:
            raise HTTPException(422, f"at most {s.max_clips_per_job} clips per job")
        for c in body.clips:
            if c.end > (asset.duration_s or 0) + 0.5:
                raise HTTPException(422, "a clip ends after the end of the video")
        params.update(clips=[c.model_dump() for c in body.clips], platform=body.platform, captions=body.captions)
    try:
        job = jobs.submit(db, user.id, body.kind, asset, params, body.idempotency_key)
    except credits.InsufficientCredits as e:
        db.rollback()
        raise HTTPException(402, f"Not enough credits: this needs {e.needed}, you have {e.available}.")
    audit(db, "job.created", user.id, "job", job.id, client_ip(request), kind=body.kind, credits=job.credits_held)
    db.commit()
    return job_out(job)


@router.get("/jobs")
def list_jobs(project_id: uuid.UUID | None = None, limit: int = 50, user: User = Depends(current_user),
              db: DB = Depends(get_db)):
    q = select(Job).where(Job.user_id == user.id)
    if project_id:
        q = q.where(Job.project_id == project_id)
    return [job_out(j) for j in db.scalars(q.order_by(Job.created_at.desc()).limit(max(1, min(limit, 200))))]


@router.get("/jobs/{job_id}")
def get_job(job_id: uuid.UUID, user: User = Depends(current_user), db: DB = Depends(get_db)):
    return job_out(own_job(db, user, job_id))


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: uuid.UUID, request: Request, user: User = Depends(current_user),
                     db: DB = Depends(get_db)):
    """Server-sent events: one `progress` message per recorded job event, then `end` when the job finishes."""
    own_job(db, user, job_id)

    async def stream():
        last_id = 0
        while True:
            if await request.is_disconnected():
                return
            with dbs._factory() as s:
                rows = s.scalars(select(JobEvent).where(JobEvent.job_id == job_id, JobEvent.id > last_id)
                                 .order_by(JobEvent.id)).all()
                job = s.get(Job, job_id)
            for e in rows:
                last_id = e.id
                yield f"event: progress\ndata: {json.dumps({'stage': e.stage, 'progress': e.progress, 'message': e.message})}\n\n"
            if job.status in jobs.TERMINAL:
                yield f"event: end\ndata: {json.dumps(job_out(job))}\n\n"
                return
            await asyncio.sleep(1.0)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: uuid.UUID, request: Request, user: User = Depends(current_user), db: DB = Depends(get_db)):
    job = own_job(db, user, job_id)
    if job.status in jobs.TERMINAL:
        raise HTTPException(409, f"Job already {job.status}.")
    job = jobs.request_cancel(db, job)
    audit(db, "job.cancel", user.id, "job", job.id, client_ip(request))
    db.commit()
    return job_out(job)


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: uuid.UUID, request: Request, user: User = Depends(verified_user), db: DB = Depends(get_db)):
    job = own_job(db, user, job_id)
    try:
        job = jobs.retry(db, job)
    except jobs.JobError as e:
        raise HTTPException(409, str(e))
    except credits.InsufficientCredits as e:
        db.rollback()
        raise HTTPException(402, f"Not enough credits: this needs {e.needed}, you have {e.available}.")
    audit(db, "job.retry", user.id, "job", job.id, client_ip(request))
    db.commit()
    return job_out(job)


@router.get("/jobs/{job_id}/outputs")
def job_outputs(job_id: uuid.UUID, user: User = Depends(current_user), db: DB = Depends(get_db)):
    job = own_job(db, user, job_id)
    if job.status != "succeeded" or job.kind != "render":
        return []
    out = []
    for c in (job.result or {}).get("clips", []):
        a = db.scalar(select(MediaAsset).where(MediaAsset.id == c["asset_id"], MediaAsset.owner_id == user.id))
        if not a:
            continue  # deleted since
        out.append({**c, "url": storage.presign_get(a.storage_key, a.original_filename),
                    "thumbnail_url": storage.presign_get(c["thumbnail_key"])})
    return out


@router.get("/credits")
def get_credits(user: User = Depends(current_user), db: DB = Depends(get_db)):
    rows = db.scalars(select(CreditLedger).where(CreditLedger.user_id == user.id)
                      .order_by(CreditLedger.id.desc()).limit(50))
    return {**credits.balance(db, user.id),
            "ledger": [{"kind": r.kind, "delta": r.delta, "balance_after": r.balance_after, "held_after": r.held_after,
                        "job_id": str(r.job_id) if r.job_id else None, "note": r.note, "at": r.created_at.isoformat()}
                       for r in rows]}


@router.get("/jobs/{job_id}/candidates")
def job_candidates(job_id: uuid.UUID, user: User = Depends(current_user), db: DB = Depends(get_db)):
    """Ranked clip candidates from a moments job, with the 10-dimension score breakdown and verified hooks."""
    from app.db.models import ClipCandidate
    job = own_job(db, user, job_id)
    rows = db.scalars(select(ClipCandidate).where(ClipCandidate.job_id == job.id, ClipCandidate.user_id == user.id)
                      .order_by(ClipCandidate.rank))
    return [{"id": str(c.id), "rank": c.rank, "start": c.start_s, "end": c.end_s, "category": c.category,
             "title": c.title, "total_score": c.total_score, "method": c.method, "scores": c.scores,
             "hooks": c.hooks, **(c.details or {})} for c in rows]
