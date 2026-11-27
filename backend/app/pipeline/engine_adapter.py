"""Calls the existing editing engine safely from a multi-user worker.

Fixes the Phase 1 findings without changing engine behaviour for the CLI:
  E1/E2/E7  every call gets an explicit per-job directory and output path (never work/engine/<name>, output/<type>)
  E3        engine sys.exit() becomes EngineError instead of killing the worker
  E5        clip renders input-seek to the clip (engine.render seek=...), so a clip from hour 3 doesn't decode hours 0-3
  E6        progress + cancel via engine.util.RUN_HOOK (pipeline.runner.ProgressRunner)
Silence detection runs once per job and is reused for every clip (engine.cut.plan_cuts re-scans the whole source).
"""
from __future__ import annotations

import contextlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import captions as cap  # noqa: E402
from engine import cut, presets, qc, render, util  # noqa: E402


class EngineError(RuntimeError):
    pass


@contextlib.contextmanager
def engine_call(runner=None):
    """Install the runner hook and turn engine SystemExit into EngineError for the duration of a call."""
    old = util.RUN_HOOK
    util.RUN_HOOK = runner
    try:
        yield
    except SystemExit as e:
        raise EngineError(str(e.code) if e.code not in (None, 0) else "engine exited") from None
    finally:
        util.RUN_HOOK = old


def load_preset(video_type: str = "reels", platform: str | None = "shorts") -> dict:
    with engine_call():
        p = presets.load(video_type, platform)
    p["remove_fillers"] = True
    return p


def detect_silences(src: Path, preset: dict, runner=None) -> list[list[float]]:
    sc = preset["silence_cut"]
    with engine_call(runner):
        return cut.detect_silences(src, sc["threshold_db"], sc["min_silence"]) if sc.get("enabled") else []


def plan_clip(silences: list, words: list[dict], window: tuple[float, float], preset: dict) -> list[list[float]]:
    """Same rules as engine.cut.plan_cuts, but with silences computed once per job."""
    start, end = window
    pad = preset["silence_cut"].get("padding", 0.1)
    remove = []
    for a, b in silences:
        if b < start or a > end:
            continue
        a2, b2 = a + pad, b - pad
        if b2 - a2 > 0.05:
            remove.append([a2, b2])
    if preset.get("remove_fillers") and words:
        remove.extend(cut.filler_ranges([w for w in words if start - 1 <= w["start"] <= end + 1],
                                        preset.get("fillers", [])))
    keeps = cut.invert(cut.merge(remove), start, end)
    keeps = [k for k in cut.merge(keeps, gap=0.05) if k[1] - k[0] >= 0.25] or [[start, end]]
    keeps = cut.limit_duration([[round(a, 3), round(b, 3)] for a, b in keeps], preset.get("max_duration"))
    return render.snap(keeps, preset["fps"])


def render_clip(src: Path, keeps: list, words: list[dict], preset: dict, job_dir: Path, out: Path,
                has_audio: bool, runner=None, tag: str = "clip") -> dict:
    """Render one clip with captions + QC (loudness auto-fix once, like the engine CLI). Returns the QC report."""
    job_dir.mkdir(parents=True, exist_ok=True)
    work = job_dir / tag  # filter scripts and captions per clip: parallel clips never share files
    work.mkdir(exist_ok=True)
    seek = max(0.0, keeps[0][0] - 1.0)
    expected = sum(b - a for a, b in keeps)
    with engine_call(runner):
        ass = None
        if preset["captions"]["enabled"] and words:
            ass = work / "captions.ass"
            if cap.build_ass(words, keeps, preset, ass) == 0:
                ass = None
        if runner is not None:
            runner.expected_s = expected
        gain = render.render(src, keeps, preset, work, out, ass, has_audio, seek=seek)
        report = qc.check(out, preset, ass)
        loud = next(c for c in report["checks"] if c["check"] == "loudness")
        if not loud["ok"] and report["measured"]["lufs"] > -70:
            diff = preset["loudness"]["target_lufs"] - report["measured"]["lufs"]
            render.render(src, keeps, preset, work, out, ass, has_audio, gain_db=gain + diff, seek=seek)
            report = qc.check(out, preset, ass)
        render.thumbnail(out, report["measured"]["duration"], out.with_suffix(".jpg"))
    report["keeps"] = keeps
    return report
