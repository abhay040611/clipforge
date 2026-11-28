"""Clips: automatic edit from a candidate, version history, manual EDL edits, exports."""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from app.api.deps import client_ip, current_user, verified_user
from app.api.jobs import job_out
from app.core import ratelimit
from app.db.models import Clip, ClipCandidate, ClipVersion, Export, Job, MediaAsset, User
from app.db.session import get_db
from app.services import credits, jobs, storage
from app.services.audit import audit

router = APIRouter(prefix="/api/v1", tags=["clips"])
Aspect = Literal["9:16", "1:1", "16:9", "4:5"]


class BrollIn(BaseModel):
    asset_id: uuid.UUID
    t: float = Field(ge=0)
    d: float = Field(gt=0.3, le=10)


class EditIn(BaseModel):
    candidate_id: uuid.UUID
    aspect: Aspect = "9:16"
    preset: str | None = None
    caption_template: Literal["bold_pop", "clean_subtitle", "karaoke", "boxed", "minimal"] | None = None
    language_mode: Literal["source", "hinglish_latin"] = "source"
    captions: bool = True
    music_asset_id: uuid.UUID | None = None
    broll: list[BrollIn] = Field(default_factory=list, max_length=12)


class EdlIn(BaseModel):
    edl: dict
    base_version: int


class ExportIn(BaseModel):
    version: int | None = None


def _own_media(db: DB, user: User, asset_id, kind: str) -> MediaAsset:
    a = db.scalar(select(MediaAsset).where(MediaAsset.id == asset_id, MediaAsset.owner_id == user.id,
                                           MediaAsset.kind == kind, MediaAsset.upload_status == "validated"))
    if not a:
        raise HTTPException(404, f"{kind} file not found.")
    return a


def _own_clip(db: DB, user: User, clip_id) -> Clip:
    c = db.scalar(select(Clip).where(Clip.id == clip_id, Clip.user_id == user.id))
    if not c:
        raise HTTPException(404, "Not found.")
    return c


def _submit(db, user, kind, source, params, request):
    try:
        job = jobs.submit(db, user.id, kind, source, params, None)
    except credits.InsufficientCredits as e:
        db.rollback()
        raise HTTPException(402, f"Not enough credits: this needs {e.needed}, you have {e.available}.")
    audit(db, f"job.created", user.id, "job", job.id, client_ip(request), kind=kind)
    db.commit()
    return job_out(job)


@router.post("/clips", status_code=202)
def auto_edit(body: EditIn, request: Request, user: User = Depends(verified_user), db: DB = Depends(get_db)):
    """Start an automatic edit of a candidate. Returns the job; the clip appears when it finishes."""
    from app.intelligence import presets
    ratelimit.hit("jobs-user", str(user.id), limit=60, window_s=3600)
    cand = db.scalar(select(ClipCandidate).where(ClipCandidate.id == body.candidate_id,
                                                 ClipCandidate.user_id == user.id))
    if not cand:
        raise HTTPException(404, "Candidate not found.")
    mjob = db.get(Job, cand.job_id)
    source = db.get(MediaAsset, mjob.source_asset_id) if mjob else None
    if not source or source.upload_status != "validated":
        raise HTTPException(409, "The source video is no longer available.")
    from app.api.account import brand_defaults
    brand = brand_defaults(db, user.id)
    preset = body.preset or (mjob.params or {}).get("preset") or brand["preset"]
    if preset not in presets.PRESETS:
        raise HTTPException(422, "unknown preset")
    if body.music_asset_id:
        _own_media(db, user, body.music_asset_id, "music")
    for b in body.broll:
        _own_media(db, user, b.asset_id, "broll")
    params = {"candidate_id": str(cand.id), "aspect": body.aspect, "preset": preset,
              "caption_template": body.caption_template or brand["caption_template"],
              "language_mode": body.language_mode, "captions": body.captions, "music_asset_id": str(body.music_asset_id) if body.music_asset_id else None,
              "broll": [{"asset_id": str(b.asset_id), "t": b.t, "d": b.d} for b in body.broll],
              "duration_s": cand.end_s - cand.start_s}
    return _submit(db, user, "edit", source, params, request)


def clip_out(db: DB, c: Clip, with_edl: bool = True) -> dict:
    versions = db.scalars(select(ClipVersion).where(ClipVersion.clip_id == c.id).order_by(ClipVersion.version)).all()
    cur = next((v for v in versions if v.version == c.current_version), None)
    exports = db.scalars(select(Export).where(Export.clip_version_id.in_([v.id for v in versions]))
                         .order_by(Export.created_at.desc())).all() if versions else []
    vnum = {v.id: v.version for v in versions}
    return {"id": str(c.id), "title": c.title, "project_id": str(c.project_id), "current_version": c.current_version,
            "candidate_id": str(c.candidate_id) if c.candidate_id else None,
            "versions": [{"version": v.version, "author": v.author, "created_at": v.created_at.isoformat()}
                         for v in versions],
            "exports": [{"id": str(e.id), "version": vnum.get(e.clip_version_id), "aspect": e.aspect,
                         "status": e.status, "qc_passed": (e.qc or {}).get("passed")} for e in exports],
            **({"edl": cur.edl if cur else None} if with_edl else {})}


@router.get("/clips")
def list_clips(project_id: uuid.UUID | None = None, user: User = Depends(current_user), db: DB = Depends(get_db)):
    q = select(Clip).where(Clip.user_id == user.id)
    if project_id:
        q = q.where(Clip.project_id == project_id)
    return [clip_out(db, c, with_edl=False) for c in db.scalars(q.order_by(Clip.created_at.desc()))]


@router.get("/clips/{clip_id}")
def get_clip(clip_id: uuid.UUID, user: User = Depends(current_user), db: DB = Depends(get_db)):
    return clip_out(db, _own_clip(db, user, clip_id))


@router.get("/clips/{clip_id}/versions/{version}")
def get_version(clip_id: uuid.UUID, version: int, user: User = Depends(current_user), db: DB = Depends(get_db)):
    c = _own_clip(db, user, clip_id)
    v = db.scalar(select(ClipVersion).where(ClipVersion.clip_id == c.id, ClipVersion.version == version))
    if not v:
        raise HTTPException(404, "Not found.")
    return {"version": v.version, "author": v.author, "edl": v.edl, "created_at": v.created_at.isoformat()}


@router.put("/clips/{clip_id}/edl")
def save_edl(clip_id: uuid.UUID, body: EdlIn, request: Request, user: User = Depends(current_user),
             db: DB = Depends(get_db)):
    """Save a manual edit as a new version. `base_version` must be the current version (no lost updates)."""
    from app.schemas.edl import EDL
    c = db.scalar(select(Clip).where(Clip.id == clip_id, Clip.user_id == user.id).with_for_update())
    if not c:
        raise HTTPException(404, "Not found.")
    if body.base_version != c.current_version:
        raise HTTPException(409, f"This clip changed since you opened it (now version {c.current_version}).")
    try:
        edl = EDL.model_validate(body.edl).model_dump(mode="json", exclude_none=True)
    except ValidationError as e:
        raise HTTPException(422, f"Invalid edit: {e.errors()[0]['msg']}")
    first = db.scalar(select(ClipVersion).where(ClipVersion.clip_id == c.id, ClipVersion.version == 1))
    if edl["source"]["asset_id"] != first.edl["source"]["asset_id"]:
        raise HTTPException(422, "The source video of a clip can't be changed.")
    for b in edl.get("broll", []):
        _own_media(db, user, b["asset_id"], "broll")
    if (edl.get("audio") or {}).get("music"):
        _own_media(db, user, edl["audio"]["music"]["asset_id"], "music")
    c.current_version += 1
    db.add(ClipVersion(clip_id=c.id, version=c.current_version, edl=edl, author="user"))
    audit(db, "clip.edited", user.id, "clip", c.id, client_ip(request), version=c.current_version)
    db.commit()
    return clip_out(db, c)


@router.post("/clips/{clip_id}/export", status_code=202)
def export_clip(clip_id: uuid.UUID, body: ExportIn, request: Request, user: User = Depends(verified_user),
                db: DB = Depends(get_db)):
    c = _own_clip(db, user, clip_id)
    version = body.version or c.current_version
    v = db.scalar(select(ClipVersion).where(ClipVersion.clip_id == c.id, ClipVersion.version == version))
    if not v:
        raise HTTPException(404, "Version not found.")
    source = db.scalar(select(MediaAsset).where(MediaAsset.id == uuid.UUID(v.edl["source"]["asset_id"]),
                                                MediaAsset.owner_id == user.id))
    if not source or source.upload_status != "validated":
        raise HTTPException(409, "The source video is no longer available.")
    dur = sum(s["src_out"] - s["src_in"] for s in v.edl["segments"])
    return _submit(db, user, "export", source, {"clip_id": str(c.id), "version": version, "duration_s": dur}, request)


@router.get("/exports/{export_id}")
def get_export(export_id: uuid.UUID, user: User = Depends(current_user), db: DB = Depends(get_db)):
    e = db.scalar(select(Export).where(Export.id == export_id, Export.user_id == user.id))
    if not e:
        raise HTTPException(404, "Not found.")
    a = db.get(MediaAsset, e.asset_id) if e.asset_id else None
    return {"id": str(e.id), "status": e.status, "aspect": e.aspect, "resolution": e.resolution, "qc": e.qc,
            "url": storage.presign_get(a.storage_key, a.original_filename) if a else None,
            "thumbnail_url": storage.presign_get(a.storage_key[:-4] + ".jpg") if a else None,
            "srt_url": (storage.presign_get(a.storage_key[:-4] + ".srt", (a.original_filename or "clip")[:-4] + ".srt")
                        if a and storage.head(a.storage_key[:-4] + ".srt") else None)}
