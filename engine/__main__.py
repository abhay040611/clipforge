"""Claude Code Editing Engine CLI.

  python -m engine edit   <video> --type youtube|podcast|gaming|reels [--platform shorts|tiktok|instagram]
  python -m engine clips  <video> --count 5 [--platform shorts] [--clips-file work/engine/<name>/clips.json]
  python -m engine transcribe <video>
  python -m engine qc     <video> --type <type>
  python -m engine watch                     # drop files in input/<type>/ -> fully automatic
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

from . import captions as cap
from . import cut, highlights, presets, qc, render, timeline_export, transcribe
from .util import INPUT, OUTPUT, VIDEO_EXTS, job_dir, log, media_info, read_json, safe_name, write_json


def _render_with_qc(src: Path, keeps, preset: dict, job: Path, out: Path,
                    ass: Path | None, has_audio: bool) -> dict:
    gain = render.render(src, keeps, preset, job, out, ass, has_audio)
    report = qc.check(out, preset, ass)
    # Safety net: loudness is tuned before rendering; if the final file still misses, correct once.
    loud = next(c for c in report["checks"] if c["check"] == "loudness")
    if not loud["ok"] and report["measured"]["lufs"] > -70:
        diff = preset["loudness"]["target_lufs"] - report["measured"]["lufs"]
        log(f"QC auto-fix: loudness off by {diff:+.1f} dB, re-rendering")
        render.render(src, keeps, preset, job, out, ass, has_audio, gain_db=gain + diff)
        report = qc.check(out, preset, ass)
    write_json(out.with_suffix(".qc.json"), report)
    qc.print_report(report)
    return report


def _export_resolve(src: Path, keeps, preset: dict, info: dict, words: list, out: Path) -> None:
    """DaVinci Resolve timeline (.fcpxml) + subtitles (.srt) beside the MP4. Never breaks the edit."""
    try:
        timeline_export.write_fcpxml(src, keeps, preset, info, out.with_suffix(".fcpxml"))
        srt = timeline_export.write_srt(words, keeps, preset, out.with_suffix(".srt"))
        log(f"Resolve timeline -> {out.with_suffix('.fcpxml').name}" + (f" + {srt.name}" if srt else ""))
    except Exception as e:  # noqa: BLE001
        log(f"WARNING: Resolve timeline export skipped ({e})")


def _prepare(src: Path, preset: dict, args) -> tuple[Path, dict, dict | None]:
    if not src.exists():
        sys.exit(f"File not found: {src}")
    job = job_dir(src)
    info = media_info(src)
    if not info["has_video"]:
        sys.exit("Input has no video stream.")
    if preset["type"] == "gaming" and info["fps"] < 50:
        preset["fps"] = 30  # don't fake 60fps from a 30fps recording
    need_words = preset["captions"]["enabled"] or preset.get("remove_fillers")
    tr = transcribe.transcribe(src, job, args.model, args.language) if need_words else None
    return job, info, tr


def _apply_flags(preset: dict, args) -> dict:
    if getattr(args, "captions", None) is not None:
        preset["captions"]["enabled"] = args.captions
    if getattr(args, "reframe", None):
        preset["reframe"] = args.reframe
    if getattr(args, "no_cuts", False):
        preset["silence_cut"]["enabled"] = False
        preset["remove_fillers"] = False
    return preset


def cmd_edit(args) -> int:
    src = Path(args.video)
    preset = _apply_flags(presets.load(args.type, args.platform), args)
    job, info, tr = _prepare(src, preset, args)
    words = transcribe.all_words(tr)

    keeps = cut.plan_cuts(src, info["duration"], preset, words)
    keeps = cut.limit_duration(keeps, preset.get("max_duration"))
    # Snap once, here: captions, render and Resolve export must share the exact frame-grid timeline.
    # (Captions on unsnapped cuts drifted ~170 ms over 336 cuts in the 30-min audit test.)
    keeps = render.snap(keeps, preset["fps"])
    # One plan/caption file per output, so editing the same video for YouTube and Reels keeps both
    tag = args.platform or args.type
    write_json(job / f"edit_plan_{tag}.json", {"type": args.type, "keeps": keeps})

    ass = None
    if preset["captions"]["enabled"] and words:
        ass = job / f"captions_{tag}.ass"
        n = cap.build_ass(words, keeps, preset, ass)
        log(f"Captions: {n} events ({preset['captions']['style']} style)")

    out_dir = OUTPUT / args.type
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{safe_name(src.stem)}_{args.platform or args.type}.mp4"
    report = _render_with_qc(src, keeps, preset, job, out, ass, info["has_audio"])
    render.thumbnail(out, report["measured"]["duration"], out.with_suffix(".jpg"))
    _export_resolve(src, keeps, preset, info, words, out)
    log(f"Done -> {out}")
    return 0 if report["passed"] else 2


def cmd_clips(args) -> int:
    src = Path(args.video)
    preset = _apply_flags(presets.load("reels", args.platform), args)
    preset["remove_fillers"] = True
    job, info, tr = _prepare(src, preset, args)
    words = transcribe.all_words(tr)

    clips_file = Path(args.clips_file) if args.clips_file else job / "clips.json"
    if args.clips_file or (clips_file.exists() and not args.auto):
        clips = read_json(clips_file)
        log(f"Using {len(clips)} clip(s) from {clips_file}")
    else:
        clips = highlights.find(src, info["duration"], tr, args.count, args.length)
        write_json(clips_file, clips)

    out_dir = OUTPUT / "reels"
    out_dir.mkdir(parents=True, exist_ok=True)
    failed = 0
    for i, clip in enumerate(clips, 1):
        name = safe_name(clip.get("title") or f"clip_{i}")
        log(f"--- Clip {i}/{len(clips)}: {name} ({clip['start']}-{clip['end']}s)")
        keeps = cut.plan_cuts(src, info["duration"], preset, words, window=[clip["start"], clip["end"]])
        keeps = cut.limit_duration(keeps, preset.get("max_duration"))
        keeps = render.snap(keeps, preset["fps"])  # same frame-grid timeline for captions + render
        ass = None
        if preset["captions"]["enabled"] and words:
            ass = job / f"captions_{i}.ass"
            cap.build_ass(words, keeps, preset, ass)
        out = out_dir / f"{safe_name(src.stem)}_{i:02d}_{name}.mp4"
        report = _render_with_qc(src, keeps, preset, job, out, ass, info["has_audio"])
        _export_resolve(src, keeps, preset, info, words, out)
        failed += not report["passed"]
    log(f"Clips done: {len(clips) - failed} passed, {failed} failed QC -> {out_dir}")
    return 0 if failed == 0 else 2


def cmd_transcribe(args) -> int:
    src = Path(args.video)
    job = job_dir(src)
    tr = transcribe.transcribe(src, job, args.model, args.language)
    if tr:
        log(f"Wrote {job / 'transcript.txt'}")
    return 0 if tr else 1


def cmd_qc(args) -> int:
    preset = presets.load(args.type, args.platform)
    if args.type == "gaming" and media_info(Path(args.video))["fps"] < 50:
        preset["fps"] = 30
    report = qc.check(Path(args.video), preset)
    qc.print_report(report)
    return 0 if report["passed"] else 2


def cmd_watch(args) -> int:
    for t in presets.TYPES:
        (INPUT / t).mkdir(parents=True, exist_ok=True)
    done, failed = INPUT / "_done", INPUT / "_failed"
    done.mkdir(exist_ok=True)
    failed.mkdir(exist_ok=True)
    log(f"Watching {INPUT}\\<{'|'.join(presets.TYPES)}> every {args.interval}s. Ctrl+C to stop.")
    sizes: dict[Path, int] = {}
    while True:
        for t in presets.TYPES:
            for f in (INPUT / t).iterdir():
                if f.suffix.lower() not in VIDEO_EXTS:
                    continue
                size = f.stat().st_size
                if sizes.get(f) != size:  # still copying: wait until size is stable
                    sizes[f] = size
                    continue
                log(f"New file: {f.name} ({t})")
                ns = argparse.Namespace(video=str(f), type=t, platform=None, model=args.model,
                                        language=args.language, captions=None, reframe=None, no_cuts=False)
                try:
                    code = cmd_edit(ns)
                    if t != "reels" and args.reels:
                        cmd_clips(argparse.Namespace(video=str(f), platform="shorts", count=args.reels,
                                                     length=45.0, clips_file=None, auto=True,
                                                     model=args.model, language=args.language,
                                                     captions=None, reframe=None, no_cuts=False))
                    shutil.move(str(f), str((done if code == 0 else failed) / f.name))
                except Exception as e:  # keep the watcher alive
                    log(f"ERROR on {f.name}: {e}")
                    shutil.move(str(f), str(failed / f.name))
                sizes.pop(f, None)
        time.sleep(args.interval)


def main() -> int:
    p = argparse.ArgumentParser(prog="engine", description="Claude Code automatic video editing engine")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--model", default="auto", help="whisper model: auto (large-v3-turbo on GPU, small on CPU)|tiny|base|small|medium|large-v3|large-v3-turbo")
        sp.add_argument("--language", default=None, help="force language, e.g. hi or en (default: auto)")

    def styling(sp):
        sp.add_argument("--captions", dest="captions", action="store_true", default=None)
        sp.add_argument("--no-captions", dest="captions", action="store_false")
        sp.add_argument("--reframe", choices=["fit", "crop", "blur"])
        sp.add_argument("--no-cuts", action="store_true", help="skip silence/filler removal")

    e = sub.add_parser("edit", help="edit one video for a platform")
    e.add_argument("video")
    e.add_argument("--type", required=True, choices=presets.TYPES)
    e.add_argument("--platform", choices=["shorts", "tiktok", "instagram"])
    common(e)
    styling(e)
    e.set_defaults(func=cmd_edit)

    c = sub.add_parser("clips", help="cut a long video into vertical reels")
    c.add_argument("video")
    c.add_argument("--count", type=int, default=3)
    c.add_argument("--length", type=float, default=45.0, help="target clip length (s) for auto-pick")
    c.add_argument("--platform", default="shorts", choices=["shorts", "tiktok", "instagram"])
    c.add_argument("--clips-file", help="JSON list of {start,end,title} (written by Claude)")
    c.add_argument("--auto", action="store_true", help="ignore existing clips.json, re-pick automatically")
    common(c)
    styling(c)
    c.set_defaults(func=cmd_clips)

    t = sub.add_parser("transcribe", help="write work/engine/<name>/transcript.txt")
    t.add_argument("video")
    common(t)
    t.set_defaults(func=cmd_transcribe)

    q = sub.add_parser("qc", help="quality-check any video against a preset")
    q.add_argument("video")
    q.add_argument("--type", required=True, choices=presets.TYPES)
    q.add_argument("--platform", choices=["shorts", "tiktok", "instagram"])
    q.set_defaults(func=cmd_qc)

    w = sub.add_parser("watch", help="fully automatic: process files dropped in input/<type>/")
    w.add_argument("--interval", type=int, default=10)
    w.add_argument("--reels", type=int, default=0, help="also cut N shorts from every long video")
    common(w)
    w.set_defaults(func=cmd_watch)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
