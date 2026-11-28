"""Job lifecycle: create (with credit hold) -> queued -> running -> succeeded | failed | cancelled.

The database is the source of truth; the queue only carries job ids. State changes use conditional UPDATEs, so a
cancel and a worker pick-up can't both win. Credits: held at submit, captured on success, released otherwise.
"""
from __future__ import annotations

import json
import math
import logging
import shutil
import time
import traceback
import uuid
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db import session as dbs
from app.db.models import Job, JobEvent, MediaAsset, Transcript
from app.services import credits, storage

log = logging.getLogger("clipforge.jobs")
TERMINAL = ("succeeded", "failed", "cancelled")


class JobError(Exception):
    """Deterministic failure (bad input etc.): no retry."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class Transient(Exception):
    """Temporary failure (storage/network): retried automatically while attempts remain."""


def _now_sql():
    from sqlalchemy import func
    return func.now()


# ------------------------------------------------------------------ submit / cancel / retry (API side)
def estimate_cost(kind: str, asset: MediaAsset, params: dict) -> int:
    if kind == "analyze":
        return credits.cost_for_seconds(asset.duration_s or 0)
    if kind == "render":
        return sum(credits.cost_for_seconds(c["end"] - c["start"]) for c in params["clips"])
    if kind == "moments":  # held for the AI path; the heuristic path is charged 1
        return max(1, math.ceil((asset.duration_s or 0) / 600))
    if kind in ("edit", "export"):
        return credits.cost_for_seconds(params["duration_s"])
    raise JobError("bad_kind", f"unknown job kind {kind}")


def submit(db: Session, user_id, kind: str, asset: MediaAsset, params: dict, idempotency_key: str | None) -> Job:
    if idempotency_key:
        existing = db.scalar(select(Job).where(Job.user_id == user_id, Job.idempotency_key == idempotency_key))
        if existing:
            return existing
    cost = estimate_cost(kind, asset, params)
    job = Job(id=uuid.uuid4(), user_id=user_id, project_id=asset.project_id, source_asset_id=asset.id, kind=kind,
              params=params, idempotency_key=idempotency_key, credits_held=cost)
    db.add(job)
    db.flush()
    _hold(db, job)
    event(db, job.id, "queued", 0.0, f"{cost} credits reserved")
    db.commit()
    enqueue(job)
    return job


def enqueue(job: Job, countdown: float = 0) -> None:
    if get_settings().queue_mode != "celery":
        return
    from app.workers.celery_app import celery_app
    queue = "gpu" if job.kind == "analyze" else "cpu"
    celery_app.send_task("clipforge.run_job", args=[str(job.id)], queue=queue, countdown=countdown)


def request_cancel(db: Session, job: Job) -> Job:
    # Not started yet: cancel right here (the conditional UPDATE makes this race-free against a worker pick-up)
    rows = db.execute(update(Job).where(Job.id == job.id, Job.status == "queued")
                      .values(status="cancelled", cancel_requested=True, finished_at=_now_sql())).rowcount
    if rows:
        _settle(db, job, None)
        event(db, job.id, "cancelled", None, "cancelled before start")
    elif job.status == "running":
        db.execute(update(Job).where(Job.id == job.id).values(cancel_requested=True))
        event(db, job.id, "cancel_requested", None, "stopping…")
    db.commit()
    db.refresh(job)
    return job


def retry(db: Session, job: Job) -> Job:
    if job.status not in ("failed", "cancelled"):
        raise JobError("not_retryable", "Only failed or cancelled jobs can be retried.")
    if job.attempts >= job.max_attempts:
        raise JobError("attempts_exhausted", "This job has used all its attempts. Start a new job instead.")
    _hold(db, job)
    db.execute(update(Job).where(Job.id == job.id).values(status="queued", cancel_requested=False, progress=0,
                                                         stage=None, error_code=None, error_detail=None,
                                                         finished_at=None))
    event(db, job.id, "queued", 0.0, "retry requested")
    db.commit()
    db.refresh(job)
    enqueue(job)
    return job


def _holds(db: Session, job_id) -> int:
    from sqlalchemy import func

    from app.db.models import CreditLedger
    return db.scalar(select(func.count()).select_from(CreditLedger)
                     .where(CreditLedger.job_id == job_id, CreditLedger.kind == "hold")) or 0


def _hold(db: Session, job: Job) -> None:
    """Each hold gets a number; its one settlement (capture or release) uses the same number."""
    credits.hold(db, job.user_id, job.credits_held, job.id, key=f"job:{job.id}:hold:{_holds(db, job.id) + 1}")


def _settle(db: Session, job: Job, charge: int | None) -> int:
    """charge=None releases the hold; otherwise captures `charge` (capped at the hold)."""
    key = f"job:{job.id}:settle:{_holds(db, job.id)}"
    if charge is None:
        credits.release(db, job.user_id, job.credits_held, job.id, key=key)
        return 0
    return credits.capture(db, job.user_id, job.credits_held, charge, job.id, key=key)


def event(db: Session, job_id, stage: str, progress: float | None, message: str | None = None) -> None:
    db.add(JobEvent(job_id=job_id, stage=stage, progress=progress, message=message))


# ------------------------------------------------------------------ worker side
class Context:
    """Progress + cancel plumbing for one running job. Writes are throttled; cancel is polled at most 1x/s."""

    def __init__(self, job_id, stages: list[tuple[str, float]]):
        self.job_id = job_id
        self.weights = dict(stages)
        self.order = [s for s, _ in stages]
        self.stage = None
        self._last_write = 0.0
        self._last_cancel_check = 0.0
        self._cancelled = False
        self._last_progress = -1.0

    def _session(self):
        dbs.engine()
        return dbs._factory()

    def cancelled(self) -> bool:
        if self._cancelled:
            return True
        if time.monotonic() - self._last_cancel_check >= 1.0:
            self._last_cancel_check = time.monotonic()
            with self._session() as db:
                self._cancelled = bool(db.scalar(select(Job.cancel_requested).where(Job.id == self.job_id)))
        return self._cancelled

    def check(self) -> None:
        if self.cancelled():
            from app.pipeline.runner import Cancelled
            raise Cancelled()

    def begin(self, stage: str) -> None:
        self.stage = stage
        self.report(0.0, force=True, message="started")

    def report(self, frac: float, force: bool = False, message: str | None = None) -> None:
        done = sum(self.weights[s] for s in self.order[: self.order.index(self.stage)])
        overall = min(0.999, done + self.weights[self.stage] * max(0.0, min(1.0, frac)))
        now = time.monotonic()
        if not force and (now - self._last_write < 1.0 or overall - self._last_progress < 0.005):
            return
        self._last_write, self._last_progress = now, overall
        with self._session() as db:
            db.execute(update(Job).where(Job.id == self.job_id).values(progress=round(overall, 4), stage=self.stage))
            event(db, self.job_id, self.stage, round(overall, 4), message)
            db.commit()


def _scratch(job_id) -> Path:
    d = Path(get_settings().worker_scratch) / str(job_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _download_source(asset: MediaAsset, dest_dir: Path) -> Path:
    """The source on local disk: from the worker's source cache when enabled (read-only use), else into dest_dir."""
    from botocore.exceptions import BotoCoreError, ClientError

    def download(dest: Path) -> None:
        try:
            storage.s3().download_file(storage.bucket(), asset.storage_key, str(dest))  # streamed to disk
        except (BotoCoreError, ClientError) as e:
            raise Transient(f"download failed: {e.__class__.__name__}") from e
    if get_settings().source_cache_gb > 0:
        from app.services import source_cache
        path, hit = source_cache.get(asset.storage_key, download)
        log.info("source %s: cache %s", asset.id, "hit" if hit else "miss")
        return path
    dest = dest_dir / f"source{Path(asset.storage_key).suffix}"
    download(dest)
    return dest


def _upload(path: Path, key: str, content_type: str) -> None:
    from botocore.exceptions import BotoCoreError, ClientError
    try:
        storage.s3().upload_file(str(path), storage.bucket(), key, ExtraArgs={"ContentType": content_type})
    except (BotoCoreError, ClientError) as e:
        raise Transient(f"upload failed: {e.__class__.__name__}") from e


def fail_unhandled(job_id: str, exc: Exception) -> None:
    """Last-resort handler for a crash outside run_job's own error handling: fail the job, release credits."""
    dbs.engine()
    with dbs._factory() as db:
        job = db.scalar(select(Job).where(Job.id == job_id).with_for_update())
        if not job or job.status in TERMINAL:
            return
        _settle(db, job, None)
        job.status, job.error_code, job.finished_at = "failed", "internal", _now_sql()
        job.error_detail = ("Internal error." if get_settings().env == "production"
                            else f"Internal error: {exc.__class__.__name__}: {str(exc)[:300]}")
        event(db, job.id, "failed", None, job.error_detail)
        db.commit()


def run_job(job_id: str) -> str:
    """Execute one job. Safe to call twice: only a 'queued' job is picked up."""
    from app.pipeline.runner import Cancelled, CommandFailed
    dbs.engine()
    with dbs._factory() as db:
        picked = db.execute(update(Job).where(Job.id == job_id, Job.status == "queued")
                            .values(status="running", attempts=Job.attempts + 1, started_at=_now_sql(),
                                    progress=0, stage=None).returning(Job.id)).first()
        db.commit()
        if not picked:
            return "skipped"
        job = db.get(Job, job_id)
        asset = db.get(MediaAsset, job.source_asset_id) if job.source_asset_id else None
    scratch = _scratch(job_id)
    status, code, detail, result, charge = "failed", None, None, None, 0
    try:
        if asset is None or asset.upload_status != "validated":
            raise JobError("source_missing", "The source video is no longer available.")
        if job.kind == "analyze":
            result, charge = _analyze(job, asset, scratch)
        elif job.kind == "render":
            result, charge = _render(job, asset, scratch)
        elif job.kind == "moments":
            result, charge = _moments(job, asset)
        elif job.kind in ("edit", "export"):
            from app.services.editing import run_edit
            result, charge = run_edit(job, asset, scratch)
        else:
            raise JobError("bad_kind", f"unknown job kind {job.kind}")
        status = "succeeded"
    except Cancelled:
        status, code, detail = "cancelled", "cancelled", "Cancelled by user."
    except JobError as e:
        code, detail = e.code, str(e)
    except (Transient, OSError) as e:
        code, detail = "transient", str(e)[:500]
    except CommandFailed as e:
        code, detail = "processing_failed", "Video processing failed."
        log.error("job %s command failed: %s", job_id, e)
    except Exception as e:  # noqa: BLE001
        code, detail = "internal", "Internal error."
        if get_settings().env != "production":  # developers need the cause; users in production never see it
            detail = f"Internal error: {e.__class__.__name__}: {str(e)[:300]}"
        log.error("job %s crashed: %s\n%s", job_id, e, traceback.format_exc())
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    with dbs._factory() as db:
        job = db.scalar(select(Job).where(Job.id == job_id).with_for_update())
        if status == "succeeded":
            charged = _settle(db, job, charge)
            job.result, job.progress = result, 1.0
            event(db, job.id, "succeeded", 1.0, f"{charged} credits used")
        else:
            _settle(db, job, None)
            event(db, job.id, status, None, detail)
        job.status, job.error_code, job.error_detail = status, code, detail
        job.finished_at = _now_sql()
        retry_later = status == "failed" and code == "transient" and job.attempts < job.max_attempts
        if retry_later:  # automatic retry with backoff; credits re-held for the new attempt
            _hold(db, job)
            job.status, job.finished_at = "queued", None
            event(db, job.id, "queued", 0.0, f"automatic retry {job.attempts + 1}/{job.max_attempts}")
        db.commit()
        if retry_later:
            enqueue(job, countdown=min(300, 15 * 2 ** job.attempts))
        chain = (job.params or {}).get("auto_moments") if status == "succeeded" and job.kind == "analyze" else None
        proxy_for = job.source_asset_id if status == "succeeded" and job.kind == "analyze" else None
    if proxy_for:
        enqueue_proxy(proxy_for)  # editor proxy in the background: analysis (and the moments chain) never wait for it
    if chain:
        _chain_moments(job_id, chain)
    return status


def _chain_moments(job_id: str, chain: dict) -> None:
    """After a successful analyze, start the moments job the user asked for (works even if their tab is closed)."""
    with dbs._factory() as db:
        job = db.get(Job, job_id)
        asset = db.get(MediaAsset, job.source_asset_id)
        try:
            nxt = submit(db, job.user_id, "moments", asset,
                         {"preset": chain.get("preset", "podcast_viral"), "count": int(chain.get("count", 8)),
                          "use_ai": bool(chain.get("use_ai", True)), "parent": str(job.id)},
                         f"auto-moments:{job.id}")
            nxt.parent_job_id = job.id
            db.commit()
        except credits.InsufficientCredits as e:
            db.rollback()
            event(db, job.id, "chain_skipped", None, f"not enough credits to find clips (needs {e.needed})")
            db.commit()


def _runner(ctx: Context):
    from app.pipeline.runner import ProgressRunner
    return ProgressRunner(ctx.cancelled, lambda f: ctx.report(f))


def make_proxy(asset_id) -> dict:
    """Editor proxy for a source (background worker task after analysis; see app/pipeline/proxy.py).
    Idempotent; never raises: a missing proxy only means the editor streams the original. No credits charged."""
    from app.pipeline import proxy
    dbs.engine()  # a fresh worker process may get this task before any job (found in the staging deploy)
    with dbs._factory() as db:
        asset = db.get(MediaAsset, asset_id)
        if not asset or asset.upload_status != "validated" or (asset.probe or {}).get("proxy", {}).get("key"):
            return {"status": "skipped"}
        pr, key0 = dict(asset.probe or {}), asset.storage_key
        db.expunge(asset)
    if not pr.get("width"):
        return {"status": "skipped"}
    scratch = _scratch(f"proxy-{uuid.uuid4().hex[:12]}")
    try:
        src = _download_source(asset, scratch)
        info = proxy.make(src, scratch / "proxy.mp4", pr["width"], pr["height"], pr.get("fps") or 30)
        key = storage.new_key(asset.owner_id, "proxy", ".mp4")
        _upload(scratch / "proxy.mp4", key, "video/mp4")
        with dbs._factory() as db:
            a = db.scalar(select(MediaAsset).where(MediaAsset.id == asset_id).with_for_update())
            if not a or a.storage_key != key0:  # deleted meanwhile: don't leave an orphan behind
                storage.delete_prefix(key)
                return {"status": "skipped"}
            a.probe = {**(a.probe or {}), "proxy": {**info, "key": key}}
            db.commit()
        log.info("asset %s: editor proxy %sx%s, %.0f MB in %.0f s (%s)", asset_id, info["width"], info["height"],
                 info["bytes"] / 1e6, info["seconds"], info["mode"])
        return {"status": "ok", **info}
    except Exception as e:  # noqa: BLE001
        log.warning("asset %s: no editor proxy (%s: %s)", asset_id, e.__class__.__name__, str(e)[:200])
        return {"status": "failed", "error": e.__class__.__name__}
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def enqueue_proxy(asset_id) -> None:
    if get_settings().queue_mode != "celery":
        return  # tests (manual mode) call make_proxy themselves
    from app.workers.celery_app import celery_app
    celery_app.send_task("clipforge.make_proxy", args=[str(asset_id)], queue="cpu")


def _analyze(job: Job, asset: MediaAsset, scratch: Path) -> tuple[dict, int]:
    from app.pipeline import engine_adapter as ea
    from app.pipeline.transcribe_chunked import ChunkedTranscriber
    s = get_settings()
    ctx = Context(job.id, [("download", 0.05), ("transcribe", 0.8), ("silences", 0.15)])
    ctx.begin("download")
    src = _download_source(asset, scratch)
    ctx.check()

    ctx.begin("transcribe")
    tr = ChunkedTranscriber(job.params.get("model") or s.whisper_model, job.params.get("language"),
                            log=lambda m: log.info("job %s: %s", job.id, m))
    transcript = tr.run(src, asset.duration_s, chunk_s=s.transcribe_chunk_s, on_progress=ctx.report, check=ctx.check)

    ctx.begin("silences")
    preset = ea.load_preset()
    runner = _runner(ctx)
    runner.expected_s = asset.duration_s
    silences = ea.detect_silences(src, preset, runner)

    prefix = f"users/{job.user_id}/artifact/{job.id}"
    out = scratch / "analysis.json"
    out.write_text(json.dumps({"transcript": transcript, "silences": silences}, ensure_ascii=False), encoding="utf-8")
    _upload(out, f"{prefix}/analysis.json", "application/json")
    words = sum(len(sg["words"]) for sg in transcript["segments"])
    with dbs._factory() as db:
        db.add(Transcript(asset_id=asset.id, languages=[transcript["language"]] if transcript["language"] else [],
                          model=str(transcript.get("model")), storage_key=f"{prefix}/analysis.json", word_count=words))
        db.commit()
    return ({"analysis_key": f"{prefix}/analysis.json", "language": transcript["language"],
             "chunk_languages": transcript["chunk_languages"], "words": words,
             "segments": len(transcript["segments"]), "silences": len(silences), "device": transcript["device"]},
            credits.cost_for_seconds(asset.duration_s or 0))


def _safe_download_name(title: str) -> str:
    """Download file name from a user/transcript title: no path parts, quotes, control characters or CR/LF."""
    clean = "".join(ch for ch in title if ch.isprintable() and ch not in '"\\/<>|:*?')
    return (clean.strip()[:80] or "clip") + ".mp4"


def _latest_analysis(asset: MediaAsset) -> dict:
    with dbs._factory() as db:
        tr = db.scalar(select(Transcript).where(Transcript.asset_id == asset.id).order_by(Transcript.created_at.desc()))
    if not tr:
        raise JobError("needs_analysis", "Analyze this video before rendering clips.")
    obj = storage.s3().get_object(Bucket=storage.bucket(), Key=tr.storage_key)
    return json.loads(obj["Body"].read())


def _render(job: Job, asset: MediaAsset, scratch: Path) -> tuple[dict, int]:
    from app.pipeline import engine_adapter as ea
    analysis = _latest_analysis(asset)
    words = [w for sg in analysis["transcript"]["segments"] for w in sg["words"]]
    clips = job.params["clips"]
    stages = [("download", 0.1)] + [(f"clip_{i + 1}", 0.9 / len(clips)) for i in range(len(clips))]
    ctx = Context(job.id, stages)
    ctx.begin("download")
    src = _download_source(asset, scratch)
    preset = ea.load_preset("reels", job.params.get("platform") or "shorts")
    if job.params.get("captions") is False:
        preset["captions"]["enabled"] = False
    has_audio = bool((asset.probe or {}).get("has_audio", True))
    outputs, charge = [], 0
    for i, clip in enumerate(clips):
        ctx.begin(f"clip_{i + 1}")
        keeps = ea.plan_clip(analysis["silences"], words, (clip["start"], clip["end"]), preset)
        out = scratch / f"clip_{i + 1}.mp4"
        report = ea.render_clip(src, keeps, words, preset, scratch / "engine", out, has_audio, _runner(ctx),
                                tag=f"clip_{i + 1}")
        key = storage.new_key(job.user_id, "render", ".mp4")
        _upload(out, key, "video/mp4")
        thumb_key = key[:-4] + ".jpg"
        _upload(out.with_suffix(".jpg"), thumb_key, "image/jpeg")
        with dbs._factory() as db:
            a = MediaAsset(owner_id=job.user_id, project_id=job.project_id, kind="render", storage_key=key,
                           original_filename=_safe_download_name(clip.get("title") or f"clip_{i + 1}"),
                           content_type="video/mp4", bytes=out.stat().st_size,
                           duration_s=report["measured"]["duration"], upload_status="validated",
                           probe={"qc_passed": report["passed"], "width": preset["width"], "height": preset["height"],
                                  "fps": preset["fps"], "has_audio": True})
            db.add(a)
            db.commit()
            outputs.append({"asset_id": str(a.id), "title": clip.get("title"), "start": clip["start"],
                            "end": clip["end"], "duration_s": report["measured"]["duration"],
                            "qc_passed": report["passed"], "thumbnail_key": thumb_key,
                            "qc": [c for c in report["checks"] if not c["ok"]]})
        charge += credits.cost_for_seconds(clip["end"] - clip["start"])
    return {"clips": outputs}, charge


def _moments(job: Job, asset: MediaAsset) -> tuple[dict, int]:
    """Find, score and rank clip candidates from the latest analysis (Phase 5 intelligence)."""
    from app.db.models import AIProviderCall, ClipCandidate
    from app.intelligence.detect import detect
    from app.intelligence.llm import default_provider
    ctx = Context(job.id, [("load", 0.1), ("detect", 0.9)])
    ctx.begin("load")
    analysis = _latest_analysis(asset)
    ctx.check()
    ctx.begin("detect")
    from app.services.flags import enabled
    with dbs._factory() as fdb:
        ai_on = enabled(fdb, "ai_moments_enabled", True)
    provider = default_provider() if job.params.get("use_ai", True) and ai_on else None
    res = detect(analysis["transcript"], job.params.get("preset") or "podcast_viral",
                 int(job.params.get("count") or 8), provider)
    ctx.check()
    with dbs._factory() as db:
        for u in res["usages"]:
            db.add(AIProviderCall(job_id=job.id, user_id=job.user_id, provider=u["provider"], model=u["model"],
                                  purpose="moments", tokens_in=u["tokens_in"], tokens_out=u["tokens_out"],
                                  cost_usd=u["cost_usd"], latency_ms=u["latency_ms"], status=u["status"]))
        for rank, m in enumerate(res["moments"], 1):
            db.add(ClipCandidate(job_id=job.id, user_id=job.user_id, start_s=m["start"], end_s=m["end"],
                                 category=m["category"], title=m["title"][:200], scores=m["scores"],
                                 total_score=m["total_score"], method=m["method"], hooks=m["hooks"], rank=rank,
                                 details={k: m[k] for k in ("why", "refinements", "transcript", "start_sentence",
                                                            "end_sentence", "duration_s", "title_is_quote",
                                                            "rejected_hooks", "topic", "score_label")}))
        db.commit()
    ai_cost = round(sum(u["cost_usd"] for u in res["usages"]), 6)
    charge = job.credits_held if res["method"] == "llm" else 1
    return ({"method": res["method"], "preset": res["preset"], "count": len(res["moments"]),
             "sentences": res["sentences"], "topics": res["topics"], "warning": res["warning"],
             "ai_cost_usd": ai_cost}, charge)
