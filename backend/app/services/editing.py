"""Edit and export jobs.

edit:   candidate -> automatic EDL (cuts, captions, face-tracked framing, punch-ins, title, audio) -> Clip + version 1
        (author "ai") -> first render -> Export.
export: render an existing clip version (AI or user-edited) -> Export.
Music and b-roll are only ever the user's own uploaded assets, with their rights confirmation recorded.
"""
from __future__ import annotations

import uuid
from pathlib import Path

from sqlalchemy import select

from app.db import session as dbs
from app.db.models import Clip, ClipCandidate, ClipVersion, Export, Job, MediaAsset
from app.services import credits, storage


def _jobs():
    from app.services import jobs
    return jobs


def _download_asset(a: MediaAsset, scratch: Path, name: str) -> Path:
    from botocore.exceptions import BotoCoreError, ClientError
    dest = scratch / f"{name}{Path(a.storage_key).suffix}"
    try:
        storage.s3().download_file(storage.bucket(), a.storage_key, str(dest))
    except (BotoCoreError, ClientError) as e:
        raise _jobs().Transient(f"download failed: {e.__class__.__name__}") from e
    return dest


def _extra_assets(edl: dict, user_id, scratch: Path) -> dict[str, Path]:
    ids = [b["asset_id"] for b in edl.get("broll", [])]
    music = (edl.get("audio") or {}).get("music")
    if music:
        ids.append(music["asset_id"])
    out = {}
    with dbs._factory() as db:
        rows = db.scalars(select(MediaAsset).where(MediaAsset.id.in_([uuid.UUID(i) for i in set(ids)]),
                                                   MediaAsset.owner_id == user_id,
                                                   MediaAsset.upload_status == "validated")).all()
    found = {str(r.id): r for r in rows}
    for i in set(ids):
        if i not in found:
            raise _jobs().JobError("asset_missing", "A music or b-roll file in this edit is no longer available.")
        out[i] = _download_asset(found[i], scratch, f"asset_{i[:8]}")
    return out


def _render_and_store(job: Job, src: Path, src_info: dict, edl: dict, version: ClipVersion, scratch: Path,
                      ctx) -> dict:
    from app.editing import render_edl
    from app.pipeline.runner import ProgressRunner
    jobs = _jobs()
    assets = _extra_assets(edl, job.user_id, scratch)
    ctx.begin("render")
    out = scratch / "export.mp4"
    report = render_edl.render(edl, src, src_info, scratch / "render", out, assets,
                               ProgressRunner(ctx.cancelled, lambda f: ctx.report(f)))
    key = storage.new_key(job.user_id, "render", ".mp4")
    jobs._upload(out, key, "video/mp4")
    jobs._upload(out.with_suffix(".jpg"), key[:-4] + ".jpg", "image/jpeg")
    from app.editing.captions import build_srt
    srt = out.with_suffix(".srt")
    cues = build_srt(edl, srt)
    if cues:
        jobs._upload(srt, key[:-4] + ".srt", "application/x-subrip")
    from app.editing.styles import OUTPUT_SIZES
    W, H = OUTPUT_SIZES[edl["aspect"]]
    with dbs._factory() as db:
        a = MediaAsset(owner_id=job.user_id, project_id=job.project_id, kind="render", storage_key=key,
                       original_filename=f"clip_v{version.version}_{edl['aspect'].replace(':', 'x')}.mp4",
                       content_type="video/mp4", bytes=out.stat().st_size, duration_s=report["measured"]["duration"],
                       upload_status="validated", probe={"width": W, "height": H, "fps": 30, "has_audio": True,
                                                         "qc_passed": report["passed"]})
        db.add(a)
        db.flush()
        e = Export(user_id=job.user_id, clip_version_id=version.id, job_id=job.id, resolution=f"{W}x{H}",
                   aspect=edl["aspect"], status="succeeded", asset_id=a.id,
                   qc={k: report[k] for k in ("passed", "checks", "measured")})
        db.add(e)
        db.commit()
        expected = sum(s["src_out"] - s["src_in"] for s in edl["segments"])
        return {"export_id": str(e.id), "asset_id": str(a.id), "qc_passed": report["passed"],
                "duration_s": report["measured"]["duration"], "edl_duration_s": round(expected, 3),
                "srt_cues": cues,
                "qc_failed": [c for c in report["checks"] if not c["ok"]]}


def run_edit(job: Job, asset: MediaAsset, scratch: Path) -> tuple[dict, int]:
    from app.editing import edl_build, faces
    jobs = _jobs()
    ctx = jobs.Context(job.id, [("prepare", 0.1), ("framing", 0.25), ("render", 0.65)])
    ctx.begin("prepare")
    src = jobs._download_source(asset, scratch)
    src_info = {"width": asset.probe["width"], "height": asset.probe["height"], "fps": asset.probe.get("fps") or 30,
                "has_audio": asset.probe.get("has_audio", True)}
    p = job.params
    if job.kind == "export":
        with dbs._factory() as db:
            clip = db.scalar(select(Clip).where(Clip.id == p["clip_id"], Clip.user_id == job.user_id))
            if not clip:
                raise jobs.JobError("clip_missing", "This clip no longer exists.")
            version = db.scalar(select(ClipVersion).where(ClipVersion.clip_id == clip.id,
                                                          ClipVersion.version == p.get("version", clip.current_version)))
        if not version:
            raise jobs.JobError("version_missing", "That version doesn't exist.")
        res = _render_and_store(job, src, src_info, version.edl, version, scratch, ctx)
        return {**res, "clip_id": str(clip.id), "version": version.version}, credits.cost_for_seconds(res["duration_s"])

    # edit: build the automatic EDL from the candidate
    with dbs._factory() as db:
        cand = db.scalar(select(ClipCandidate).where(ClipCandidate.id == p["candidate_id"],
                                                     ClipCandidate.user_id == job.user_id))
    if not cand:
        raise jobs.JobError("candidate_missing", "That clip candidate no longer exists.")
    analysis = jobs._latest_analysis(asset)
    words = [w for s in analysis["transcript"]["segments"] for w in s["words"]]
    music = None
    if p.get("music_asset_id"):
        music = {"asset_id": p["music_asset_id"], "license": "user_upload", "duck": True}
    broll = [{"t": b["t"], "d": b["d"], "asset_id": b["asset_id"], "license": "user_upload"}
             for b in p.get("broll") or []]
    title = cand.title if (cand.details or {}).get("title_is_quote", True) else None
    edl, notes = edl_build.build(
        words=words, silences=analysis["silences"], start=cand.start_s, end=cand.end_s, preset=p["preset"],
        aspect=p["aspect"], source={"asset_id": str(asset.id), "fps": src_info["fps"], "duration_s": asset.duration_s},
        title=title, caption_template=p.get("caption_template"), language_mode=p.get("language_mode") or "source",
        captions=p.get("captions", True), music=music, broll=broll)
    ctx.begin("framing")
    samples = faces.detect(src, src_info["width"], src_info["height"], edl["segments"], check=ctx.check)
    fr = faces.framing(samples, src_info["width"], src_info["height"], p["aspect"])
    edl["framing"] = fr["keys"]
    from app.schemas.edl import EDL
    EDL.model_validate(edl)
    with dbs._factory() as db:
        clip = Clip(user_id=job.user_id, project_id=job.project_id, candidate_id=cand.id, title=cand.title,
                    current_version=1)
        db.add(clip)
        db.flush()
        version = ClipVersion(clip_id=clip.id, version=1, edl=edl, author="ai")
        db.add(version)
        db.commit()
        clip_id = clip.id
    res = _render_and_store(job, src, src_info, edl, version, scratch, ctx)
    return ({**res, "clip_id": str(clip_id), "version": 1, "edit_notes": notes, "framing": fr["stats"]},
            credits.cost_for_seconds(res["duration_s"]))


def delete_exports_of_projects(db, project_ids) -> int:
    """Exports must go before their projects: a project delete reaches the same export row twice (cascade through
    clips -> versions, and SET NULL through jobs), which Postgres refuses. Called by project and account deletion."""
    from sqlalchemy import delete
    versions = select(ClipVersion.id).join(Clip, Clip.id == ClipVersion.clip_id).where(Clip.project_id.in_(project_ids))
    return db.execute(delete(Export).where(Export.clip_version_id.in_(versions))).rowcount
