"""Projects and media uploads. Every query is scoped to the caller: another user's id gives 404, not 403."""
from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import PurePath

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from app.api.deps import client_ip, current_user, now, verified_user
from app.core import ratelimit
from app.core.config import get_settings
from app.db.models import MediaAsset, Project, User
from app.db.session import get_db
from app.services import storage
from app.services.audit import audit

router = APIRouter(prefix="/api/v1", tags=["projects"])

VIDEO_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime", ".mkv": "video/x-matroska",
               ".webm": "video/webm", ".m4v": "video/x-m4v", ".avi": "video/x-msvideo"}
# container names ffprobe reports for those types
ALLOWED_FORMATS = {"mov", "mp4", "m4a", "3gp", "3g2", "mj2", "matroska", "webm", "avi"}


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ProjectOut(BaseModel):
    id: str
    name: str
    created_at: str


class UploadIn(BaseModel):
    project_id: uuid.UUID
    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0)


class AssetOut(BaseModel):
    id: str
    project_id: str | None
    filename: str | None
    status: str
    bytes: int | None
    duration_s: float | None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    has_audio: bool | None = None


def own_project(db: DB, user: User, project_id) -> Project:
    p = db.scalar(select(Project).where(Project.id == project_id, Project.owner_id == user.id,
                                        Project.deleted_at.is_(None)))
    if not p:
        raise HTTPException(404, "Not found.")
    return p


def own_asset(db: DB, user: User, asset_id) -> MediaAsset:
    a = db.scalar(select(MediaAsset).where(MediaAsset.id == asset_id, MediaAsset.owner_id == user.id))
    if not a:
        raise HTTPException(404, "Not found.")
    return a


def project_out(p: Project) -> ProjectOut:
    return ProjectOut(id=str(p.id), name=p.name, created_at=p.created_at.isoformat())


def asset_out(a: MediaAsset) -> AssetOut:
    pr = a.probe or {}
    return AssetOut(id=str(a.id), project_id=str(a.project_id) if a.project_id else None,
                    filename=a.original_filename, status=a.upload_status, bytes=a.bytes, duration_s=a.duration_s,
                    width=pr.get("width"), height=pr.get("height"), fps=pr.get("fps"), has_audio=pr.get("has_audio"))


def display_name(filename: str) -> str:
    """Display-only copy of the user's file name: no path parts, no control chars. Never used for storage."""
    name = PurePath(filename.replace("\\", "/")).name
    return "".join(ch for ch in name if ch.isprintable() and ch not in '"<>|:*?')[:255] or "video"


# ------------------------------------------------------------------ projects
@router.get("/projects", response_model=list[ProjectOut])
def list_projects(user: User = Depends(current_user), db: DB = Depends(get_db)):
    rows = db.scalars(select(Project).where(Project.owner_id == user.id, Project.deleted_at.is_(None))
                      .order_by(Project.created_at.desc()))
    return [project_out(p) for p in rows]


@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(body: ProjectIn, user: User = Depends(current_user), db: DB = Depends(get_db)):
    p = Project(owner_id=user.id, name=body.name.strip())
    db.add(p)
    db.commit()
    return project_out(p)


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: uuid.UUID, user: User = Depends(current_user), db: DB = Depends(get_db)):
    return project_out(own_project(db, user, project_id))


@router.delete("/projects/{project_id}")
def delete_project(project_id: uuid.UUID, request: Request, user: User = Depends(current_user),
                   db: DB = Depends(get_db)):
    p = own_project(db, user, project_id)
    for a in db.scalars(select(MediaAsset).where(MediaAsset.project_id == p.id)):
        storage.delete(a.storage_key)
        db.delete(a)
    db.delete(p)
    audit(db, "project.deleted", user.id, "project", p.id, client_ip(request))
    db.commit()
    return {"status": "ok"}


@router.get("/projects/{project_id}/assets", response_model=list[AssetOut])
def list_assets(project_id: uuid.UUID, user: User = Depends(current_user), db: DB = Depends(get_db)):
    p = own_project(db, user, project_id)
    return [asset_out(a) for a in db.scalars(select(MediaAsset).where(MediaAsset.project_id == p.id,
                                                                     MediaAsset.owner_id == user.id))]


# ------------------------------------------------------------------ uploads
@router.post("/uploads", status_code=201)
def create_upload(body: UploadIn, request: Request, user: User = Depends(verified_user), db: DB = Depends(get_db)):
    s = get_settings()
    ratelimit.hit("upload-user", str(user.id), limit=60, window_s=3600)
    project = own_project(db, user, body.project_id)
    ext = PurePath(body.filename).suffix.lower()
    if ext not in VIDEO_TYPES:
        raise HTTPException(415, f"Unsupported file type. Allowed: {', '.join(sorted(VIDEO_TYPES))}")
    if body.size_bytes > s.max_upload_bytes:
        raise HTTPException(413, "File is too large.")
    key = storage.new_key(user.id, "source", ext)
    asset = MediaAsset(owner_id=user.id, project_id=project.id, kind="source", storage_key=key,
                       original_filename=display_name(body.filename), content_type=VIDEO_TYPES[ext],
                       bytes=body.size_bytes)
    db.add(asset)
    db.flush()
    audit(db, "upload.created", user.id, "asset", asset.id, client_ip(request), declared_bytes=body.size_bytes)
    db.commit()
    return {"asset_id": str(asset.id), "method": "PUT", "url": storage.presign_put(key, VIDEO_TYPES[ext]),
            "headers": {"Content-Type": VIDEO_TYPES[ext]}, "expires_in": s.presign_ttl_s}


def sniff_container(head: bytes) -> str | None:
    """Identify the container from its first bytes. Only these demuxers are ever used, so playlist/concat formats
    (HLS, DASH, ffconcat...) that make ffprobe fetch other URLs (SSRF) can never be selected."""
    if len(head) >= 12 and head[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"wide", b"skip"):
        return "mov"  # mov/mp4/m4v; external data references stay off (enable_drefs defaults to 0)
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "matroska"  # mkv + webm
    if head[:4] == b"RIFF" and head[8:12] == b"AVI ":
        return "avi"
    return None


def ffprobe_url(url: str, demuxer: str) -> dict | None:
    """Probe the uploaded object over a short-lived presigned URL with a forced demuxer."""
    try:
        proc = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                               "-protocol_whitelist", "http,https,tcp,tls", "-f", demuxer, url],
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None


def summarize_probe(data: dict) -> dict | None:
    fmt = data.get("format") or {}
    names = set((fmt.get("format_name") or "").split(","))
    if not names & ALLOWED_FORMATS:
        return None
    video = next((st for st in data.get("streams", []) if st.get("codec_type") == "video"
                  and (st.get("disposition") or {}).get("attached_pic") != 1), None)
    if not video:
        return None
    num, _, den = (video.get("avg_frame_rate") or "0/1").partition("/")
    fps = round(float(num) / float(den), 3) if den and float(den) else 0.0
    return {"format": fmt.get("format_name"), "duration_s": float(fmt.get("duration") or 0),
            "width": int(video.get("width") or 0), "height": int(video.get("height") or 0), "fps": fps,
            "vcodec": video.get("codec_name"),
            "has_audio": any(st.get("codec_type") == "audio" for st in data.get("streams", []))}


@router.post("/uploads/{asset_id}/complete", response_model=AssetOut)
def complete_upload(asset_id: uuid.UUID, request: Request, user: User = Depends(verified_user),
                    db: DB = Depends(get_db)):
    s = get_settings()
    asset = own_asset(db, user, asset_id)
    if asset.upload_status != "pending":
        raise HTTPException(409, f"Upload already {asset.upload_status}.")
    head = storage.head(asset.storage_key)
    if not head:
        raise HTTPException(400, "Nothing was uploaded yet.")

    def reject(reason: str):
        storage.delete(asset.storage_key)
        asset.upload_status = "rejected"
        audit(db, "upload.rejected", user.id, "asset", asset.id, client_ip(request), reason=reason)
        db.commit()
        raise HTTPException(422, reason)

    actual = int(head["ContentLength"])
    if actual != asset.bytes or actual > s.max_upload_bytes:
        reject("Uploaded size doesn't match the declared size.")
    demuxer = sniff_container(storage.read_head(asset.storage_key, 64))
    if not demuxer:
        reject("This file isn't a readable video.")
    info = summarize_probe(ffprobe_url(storage.presign_get(asset.storage_key), demuxer) or {})
    if not info:
        reject("This file isn't a readable video.")
    if info["duration_s"] <= 0 or info["duration_s"] > s.max_source_seconds:
        reject(f"Video length must be between 0 and {s.max_source_seconds // 3600} hours.")
    asset.probe, asset.duration_s, asset.upload_status = info, info["duration_s"], "validated"
    audit(db, "upload.validated", user.id, "asset", asset.id, client_ip(request), duration_s=info["duration_s"])
    db.commit()
    return asset_out(asset)


@router.get("/assets/{asset_id}", response_model=AssetOut)
def get_asset(asset_id: uuid.UUID, user: User = Depends(current_user), db: DB = Depends(get_db)):
    return asset_out(own_asset(db, user, asset_id))


@router.get("/assets/{asset_id}/download")
def download_asset(asset_id: uuid.UUID, user: User = Depends(current_user), db: DB = Depends(get_db)):
    a = own_asset(db, user, asset_id)
    if a.upload_status != "validated":
        raise HTTPException(409, "Asset is not available.")
    return {"url": storage.presign_get(a.storage_key, a.original_filename), "expires_in": get_settings().presign_ttl_s,
            "generated_at": now().isoformat()}
