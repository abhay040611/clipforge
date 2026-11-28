"""Projects and media uploads. Every query is scoped to the caller: another user's id gives 404, not 403."""
from __future__ import annotations

import json
from typing import Literal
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
AUDIO_TYPES = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".aac": "audio/aac"}
# container names ffprobe reports for those types
ALLOWED_FORMATS = {"mov", "mp4", "m4a", "3gp", "3g2", "mj2", "matroska", "webm", "avi", "mp3", "wav", "aac"}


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
    kind: Literal["source", "broll", "music"] = "source"
    rights_confirmed: bool = False  # required for b-roll and music: the user owns or licenses it
    multipart: bool = False         # resumable: 8 MB parts, each signed on request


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
    from app.services.editing import delete_exports_of_projects
    delete_exports_of_projects(db, [p.id])
    for a in db.scalars(select(MediaAsset).where(MediaAsset.project_id == p.id)):
        storage.delete(a.storage_key)
        if px := (a.probe or {}).get("proxy", {}).get("key"):
            storage.delete(px)  # the editor proxy goes with its source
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
    from app.services.flags import enabled
    if not enabled(db, "uploads_enabled", True):
        raise HTTPException(503, "Uploads are paused for maintenance. Please try again soon.")
    project = own_project(db, user, body.project_id)
    ext = PurePath(body.filename).suffix.lower()
    allowed = AUDIO_TYPES if body.kind == "music" else VIDEO_TYPES
    if ext not in allowed:
        raise HTTPException(415, f"Unsupported file type. Allowed: {', '.join(sorted(allowed))}")
    if body.kind != "source" and not body.rights_confirmed:
        raise HTTPException(422, "Confirm that you own or have licensed this file (rights_confirmed).")
    if body.size_bytes > s.max_upload_bytes:
        raise HTTPException(413, "File is too large.")
    key = storage.new_key(user.id, body.kind, ext)
    asset = MediaAsset(owner_id=user.id, project_id=project.id, kind=body.kind, storage_key=key,
                       original_filename=display_name(body.filename), content_type=allowed[ext],
                       bytes=body.size_bytes, license=None if body.kind == "source" else "user_upload")
    if body.multipart:
        upload_id = storage.create_multipart(key, allowed[ext])
        asset.probe = {"multipart": {"upload_id": upload_id, "part_size": storage.PART_SIZE}}
    db.add(asset)
    db.flush()
    audit(db, "upload.created", user.id, "asset", asset.id, client_ip(request), declared_bytes=body.size_bytes)
    db.commit()
    if body.multipart:
        parts = -(-body.size_bytes // storage.PART_SIZE)
        return {"asset_id": str(asset.id), "method": "MULTIPART", "part_size": storage.PART_SIZE, "parts": parts,
                "headers": {}, "expires_in": s.presign_ttl_s}
    return {"asset_id": str(asset.id), "method": "PUT", "url": storage.presign_put(key, allowed[ext]),
            "headers": {"Content-Type": allowed[ext]}, "expires_in": s.presign_ttl_s}


def sniff_container(head: bytes) -> str | None:
    """Identify the container from its first bytes. Only these demuxers are ever used, so playlist/concat formats
    (HLS, DASH, ffconcat...) that make ffprobe fetch other URLs (SSRF) can never be selected."""
    if len(head) >= 12 and head[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"wide", b"skip"):
        return "mov"  # mov/mp4/m4v; external data references stay off (enable_drefs defaults to 0)
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "matroska"  # mkv + webm
    if head[:4] == b"RIFF" and head[8:12] == b"AVI ":
        return "avi"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    if head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0 and head[1] & 0x06):
        return "mp3"
    if len(head) > 1 and head[0] == 0xFF and head[1] & 0xF6 == 0xF0:
        return "aac"
    return None


class PartsIn(BaseModel):
    part_numbers: list[int] = Field(min_length=1, max_length=100)


class CompleteIn(BaseModel):
    parts: list[dict] | None = None  # [{n, etag}] for multipart uploads; read from storage if omitted


def _multipart(asset: MediaAsset) -> dict:
    mp = (asset.probe or {}).get("multipart")
    if asset.upload_status != "pending" or not mp:
        raise HTTPException(409, "Not a pending resumable upload.")
    return mp


@router.post("/uploads/{asset_id}/parts")
def sign_parts(asset_id: uuid.UUID, body: PartsIn, user: User = Depends(verified_user), db: DB = Depends(get_db)):
    """Signed URLs for the given part numbers (1-based). The browser PUTs each part and keeps its ETag."""
    asset = own_asset(db, user, asset_id)
    mp = _multipart(asset)
    total = -(-(asset.bytes or 0) // mp["part_size"])
    if any(n < 1 or n > total for n in body.part_numbers):
        raise HTTPException(422, f"part numbers must be 1..{total}")
    return {"urls": {str(n): storage.presign_part(asset.storage_key, mp["upload_id"], n) for n in body.part_numbers}}


@router.get("/uploads/{asset_id}/parts")
def uploaded_parts(asset_id: uuid.UUID, user: User = Depends(verified_user), db: DB = Depends(get_db)):
    """Parts already stored: lets an interrupted upload resume where it stopped."""
    asset = own_asset(db, user, asset_id)
    mp = _multipart(asset)
    return {"part_size": mp["part_size"], "parts": storage.list_parts(asset.storage_key, mp["upload_id"])}


@router.delete("/uploads/{asset_id}")
def abort_upload(asset_id: uuid.UUID, request: Request, user: User = Depends(verified_user),
                 db: DB = Depends(get_db)):
    asset = own_asset(db, user, asset_id)
    if asset.upload_status != "pending":
        raise HTTPException(409, "Upload already finished.")
    mp = (asset.probe or {}).get("multipart")
    if mp:
        storage.abort_multipart(asset.storage_key, mp["upload_id"])
    else:
        storage.delete(asset.storage_key)
    asset.upload_status = "rejected"
    audit(db, "upload.aborted", user.id, "asset", asset.id, client_ip(request))
    db.commit()
    return {"status": "ok"}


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


def summarize_probe(data: dict, kind: str = "source") -> dict | None:
    fmt = data.get("format") or {}
    names = set((fmt.get("format_name") or "").split(","))
    if not names & ALLOWED_FORMATS:
        return None
    if kind == "music":
        audio = next((st for st in data.get("streams", []) if st.get("codec_type") == "audio"), None)
        if not audio:
            return None
        return {"format": fmt.get("format_name"), "duration_s": float(fmt.get("duration") or 0),
                "acodec": audio.get("codec_name"), "has_audio": True}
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
def complete_upload(asset_id: uuid.UUID, request: Request, body: CompleteIn | None = None,
                    user: User = Depends(verified_user), db: DB = Depends(get_db)):
    s = get_settings()
    asset = own_asset(db, user, asset_id)
    if asset.upload_status != "pending":
        raise HTTPException(409, f"Upload already {asset.upload_status}.")
    mp = (asset.probe or {}).get("multipart")
    if mp:
        stored = storage.list_parts(asset.storage_key, mp["upload_id"])
        expected = set(range(1, -(-(asset.bytes or 0) // mp["part_size"]) + 1))
        if {p["n"] for p in stored} != expected:  # S3 would happily complete a partial file: refuse, stay resumable
            missing = sorted(expected - {p["n"] for p in stored})
            raise HTTPException(400, f"Upload is incomplete: {len(missing)} part(s) missing.")
        parts = (body.parts if body and body.parts else None) or stored
        try:
            storage.complete_multipart(asset.storage_key, mp["upload_id"], parts)
        except Exception:  # noqa: BLE001 - missing or invalid parts
            raise HTTPException(400, "Upload is incomplete: some parts are missing.")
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
    allowed_demuxers = ("mp3", "wav", "aac", "mov") if asset.kind == "music" else ("mov", "matroska", "avi")
    if demuxer not in allowed_demuxers:
        reject("This file isn't a readable audio file." if asset.kind == "music" else "This file isn't a readable video.")
    info = summarize_probe(ffprobe_url(storage.presign_get(asset.storage_key, internal=True), demuxer) or {}, asset.kind)
    if not info:
        reject("This file isn't a readable audio file." if asset.kind == "music" else "This file isn't a readable video.")
    if info["duration_s"] <= 0 or info["duration_s"] > s.max_source_seconds:
        reject(f"Video length must be between 0 and {s.max_source_seconds // 3600} hours.")
    asset.probe, asset.duration_s, asset.upload_status = info, info["duration_s"], "validated"
    audit(db, "upload.validated", user.id, "asset", asset.id, client_ip(request), duration_s=info["duration_s"])
    db.commit()
    return asset_out(asset)


@router.get("/assets", response_model=list[AssetOut])
def list_assets_by_kind(kind: Literal["source", "broll", "music", "render"] = "source", user: User = Depends(current_user),
                        db: DB = Depends(get_db)):
    rows = db.scalars(select(MediaAsset).where(MediaAsset.owner_id == user.id, MediaAsset.kind == kind,
                                               MediaAsset.upload_status == "validated")
                      .order_by(MediaAsset.created_at.desc()).limit(200))
    return [asset_out(a) for a in rows]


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


@router.get("/assets/{asset_id}/preview")
def preview_asset(asset_id: uuid.UUID, user: User = Depends(current_user), db: DB = Depends(get_db)):
    """For in-browser playback (the editor): the small proxy when one exists, else the original."""
    a = own_asset(db, user, asset_id)
    if a.upload_status != "validated":
        raise HTTPException(409, "Asset is not available.")
    px = (a.probe or {}).get("proxy") or {}
    if px.get("key"):
        return {"url": storage.presign_get(px["key"]), "proxy": True, "width": px["width"], "height": px["height"],
                "expires_in": get_settings().presign_ttl_s}
    return {"url": storage.presign_get(a.storage_key), "proxy": False, "expires_in": get_settings().presign_ttl_s}
