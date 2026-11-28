"""Small read/update routes the web app needs: sign-in providers, profile, dashboard summary, exports, brand kit."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from app.api.auth import user_out
from app.api.deps import client_ip, current_user
from app.core.config import get_settings
from app.db.models import BrandKit, Clip, ClipVersion, Export, Job, MediaAsset, Project, User
from app.db.session import get_db
from app.services import credits, storage
from app.services.audit import audit

router = APIRouter(prefix="/api/v1", tags=["account"])


class ProfileIn(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)


class BrandIn(BaseModel):
    preset: str = "podcast_viral"
    aspect: Literal["9:16", "1:1", "16:9", "4:5"] = "9:16"
    caption_template: Literal["bold_pop", "clean_subtitle", "karaoke", "boxed", "minimal"] = "bold_pop"
    language_mode: Literal["source", "hinglish_latin"] = "source"
    captions: bool = True


@router.get("/auth/providers", tags=["auth"])
def providers():
    return {"password": True, "google": get_settings().google_enabled}


@router.patch("/me")
def update_profile(body: ProfileIn, request: Request, user: User = Depends(current_user), db: DB = Depends(get_db)):
    u = db.get(User, user.id)
    u.display_name = (body.display_name or "").strip() or None
    audit(db, "account.profile_updated", u.id, "user", u.id, client_ip(request))
    db.commit()
    return user_out(u)


@router.get("/dashboard")
def dashboard(user: User = Depends(current_user), db: DB = Depends(get_db)):
    uid = user.id
    count = lambda q: db.scalar(select(func.count()).select_from(q.subquery())) or 0  # noqa: E731
    videos = count(select(MediaAsset.id).where(MediaAsset.owner_id == uid, MediaAsset.kind == "source",
                                               MediaAsset.upload_status == "validated"))
    minutes = db.scalar(select(func.coalesce(func.sum(MediaAsset.duration_s), 0)).where(
        MediaAsset.owner_id == uid, MediaAsset.kind == "source", MediaAsset.upload_status == "validated")) or 0
    clips = count(select(Clip.id).where(Clip.user_id == uid))
    exports = count(select(Export.id).where(Export.user_id == uid))
    active = db.scalars(select(Job).where(Job.user_id == uid, Job.status.in_(("queued", "running")))
                        .order_by(Job.created_at.desc()).limit(10)).all()
    projects = db.scalars(select(Project).where(Project.owner_id == uid, Project.deleted_at.is_(None))
                          .order_by(Project.created_at.desc()).limit(6)).all()
    return {"videos_processed": videos, "source_minutes": round(float(minutes) / 60, 1), "clips": clips,
            "exports": exports, "credits": credits.balance(db, uid),
            "active_jobs": [{"id": str(j.id), "kind": j.kind, "status": j.status, "stage": j.stage,
                             "progress": j.progress, "project_id": str(j.project_id) if j.project_id else None}
                            for j in active],
            "recent_projects": [{"id": str(p.id), "name": p.name, "created_at": p.created_at.isoformat()}
                                for p in projects],
            "recent_exports": list_exports(limit=5, user=user, db=db)}


@router.get("/exports")
def list_exports(limit: int = 50, user: User = Depends(current_user), db: DB = Depends(get_db)):
    rows = db.execute(select(Export, ClipVersion.version, Clip.id, Clip.title, MediaAsset)
                      .join(ClipVersion, ClipVersion.id == Export.clip_version_id)
                      .join(Clip, Clip.id == ClipVersion.clip_id)
                      .outerjoin(MediaAsset, MediaAsset.id == Export.asset_id)
                      .where(Export.user_id == user.id).order_by(Export.created_at.desc())
                      .limit(max(1, min(limit, 200)))).all()
    out = []
    for e, version, clip_id, title, a in rows:
        out.append({"id": str(e.id), "clip_id": str(clip_id), "title": title, "version": version, "aspect": e.aspect,
                    "resolution": e.resolution, "status": e.status, "qc_passed": (e.qc or {}).get("passed"),
                    "duration_s": a.duration_s if a else None, "created_at": e.created_at.isoformat(),
                    "url": storage.presign_get(a.storage_key, a.original_filename) if a else None,
                    "thumbnail_url": storage.presign_get(a.storage_key[:-4] + ".jpg") if a else None})
    return out


def brand_defaults(db: DB, user_id) -> dict:
    kit = db.scalar(select(BrandKit).where(BrandKit.owner_id == user_id, BrandKit.is_default.is_(True)))
    return {**BrandIn().model_dump(), **((kit.settings or {}) if kit else {})}


@router.get("/brand-kit")
def get_brand(user: User = Depends(current_user), db: DB = Depends(get_db)):
    return brand_defaults(db, user.id)


@router.put("/brand-kit")
def put_brand(body: BrandIn, request: Request, user: User = Depends(current_user), db: DB = Depends(get_db)):
    from fastapi import HTTPException

    from app.intelligence import presets
    if body.preset not in presets.PRESETS:
        raise HTTPException(422, "unknown preset")
    kit = db.scalar(select(BrandKit).where(BrandKit.owner_id == user.id, BrandKit.is_default.is_(True)))
    if not kit:
        kit = BrandKit(owner_id=user.id, name="Default", is_default=True)
        db.add(kit)
    kit.settings = body.model_dump()
    audit(db, "brand.updated", user.id, "brand_kit", None, client_ip(request))
    db.commit()
    return kit.settings
