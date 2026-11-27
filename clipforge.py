"""ClipForge: long video in, captioned vertical MP4 out.

Stages (each writes into work/<name>/ and is recorded in report.json):
  1. scenes      - scene-change detection            (ffmpeg-skill scenes.py)
  2. transcribe  - word-level transcript of the source (faster-whisper, local model)
  3. cut         - remove pauses between Silero VAD speech regions (ffmpeg-skill cut.py --segments);
                   works under background music. cut_mode "silence" uses silence.py instead.
                   Captions are re-timed onto the cut through timemap.json.
  4. audio       - two-pass EBU R128 loudness         (ffmpeg-skill loudness.py)
  5. render      - 1080x1920 with animated captions   (Remotion, composition "Vertical")
  6. export      - platform export + verification     (ffmpeg-skill export.py, check.py)

Usage:
  .venv\\Scripts\\python.exe clipforge.py VIDEO_OR_FOLDER [...]   one or many videos (batch)
  .venv\\Scripts\\python.exe clipforge.py --watch                 process videos dropped in input\\clipforge
  .venv\\Scripts\\python.exe clipforge.py --download URL          yt-dlp first, then the pipeline
  Options: --layout auto|blur|crop  --platform reels|shorts|tiktok  --language en|hi
           --no-captions  --caption-y PX
  Or drag videos onto ClipForge.cmd, or right-click a video > Send to > ClipForge.
Results: output\\clipforge\\<name>_<platform>.mp4, details in work\\clipforge\\<name>\\report.json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SKILL = ROOT / ".claude" / "skills" / "ffmpeg-skill" / "scripts"
REMOTION = ROOT / "remotion"
CONFIG = ROOT / "clipforge.config.json"
PY = sys.executable


def load_config() -> dict:
    cfg = {
        "whisper_model": "large-v3-turbo",
        "whisper_device": "auto",
        "language": None,
        "cut_mode": "words",          # "words": Silero speech regions (works under music); "silence": level-based
        "pause_min_sec": 0.6,         # pauses at least this long are cut
        "cut_margin_lead": 0.2,       # seconds kept before speech resumes (VAD onsets run up to ~0.14 s late)
        "cut_margin_tail": 0.25,      # seconds kept after speech stops
        "cut_crossfade_frames": 4,    # audio crossfade at each cut (0 = hard cut via cut.py)
        "silence_threshold_db": -35,  # cut_mode "silence" only
        "loudness_lufs": -14,
        "true_peak_db": -1.5,
        "layout": "auto",             # auto: landscape -> blur, portrait -> crop
        "captions": True,             # False for sources that already have burned-in captions
        "caption_y": 1340,            # top of the caption block, px in the 1920-tall frame
        "platform": "reels",
        "remotion_production": False,
    }
    if CONFIG.exists():
        cfg.update(json.loads(CONFIG.read_text(encoding="utf-8")))
    return cfg


def log(stage: str, msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {stage:<10} {msg}", flush=True)


def skill(tool: str, *args: str, strict: bool = True) -> dict:
    """Run an ffmpeg-skill script with --json and return its JSON document.

    strict=False returns the document even when the tool exits non-zero (check.py exits 1
    when a check fails, but its report is what we want).
    """
    cmd = [PY, str(SKILL / f"{tool}.py"), *args, "--json"]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = p.stdout
    start = out.find("{")
    doc = json.loads(out[start:]) if start != -1 else {}
    if not strict and doc:
        return doc
    if p.returncode != 0 or doc.get("status") not in (None, "completed"):
        msg = (doc.get("error") or {}).get("message") or p.stderr.strip()[-800:]
        raise RuntimeError(f"{tool}.py failed (exit {p.returncode}): {msg}")
    return doc


# ---------------------------------------------------------------- stages

def stage_scenes(src: Path, work: Path, src_info: dict) -> dict:
    """Hard cuts from ffmpeg-skill (scdet, frame-exact) + gradual transitions (lagged diff)."""
    from scenedetect_gradual import detect

    doc = skill("scenes", str(src))
    hard = [s["start"] for s in doc["scenes"][1:]]
    grad = detect(str(src))
    cuts = [{"time": round(t, 3), "kind": "cut", "source": "scdet"} for t in hard]
    for t, sc in zip(grad["cuts"], grad["scores"]):
        if all(abs(t - h) > 0.75 for h in hard):  # a hard cut already explains it
            cuts.append({"time": t, "kind": "transition", "source": "gradual", "score": sc})
    cuts.sort(key=lambda c: c["time"])
    bounds = [0.0] + [c["time"] for c in cuts] + [src_info["duration"]]
    scenes = [{"index": i, "start": round(a, 3), "end": round(b, 3), "duration": round(b - a, 3)}
              for i, (a, b) in enumerate(zip(bounds, bounds[1:]))]
    (work / "scenes.json").write_text(json.dumps({"cuts": cuts, "scenes": scenes}, indent=2), encoding="utf-8")
    return {"scene_count": len(scenes), "cuts": cuts, "scenes": scenes,
            "hard_cuts": len(hard), "gradual_transitions": sum(c["kind"] == "transition" for c in cuts)}


def _frame(t: float, fps: float) -> float:
    return round(round(t * fps) / fps, 4)


def speech_regions(src: Path) -> list:
    """Speech regions [start, end] in seconds from Silero VAD (bundled with faster-whisper).

    Silero is trained to separate speech from music and noise, so pauses under a music bed
    are found; on the 60 s sample every line start was within 0.14 s of the truth.
    """
    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    audio = decode_audio(str(src), sampling_rate=16000)
    opts = VadOptions(threshold=0.5, min_silence_duration_ms=250, speech_pad_ms=0,
                      min_speech_duration_ms=150)
    return [[t["start"] / 16000, t["end"] / 16000] for t in get_speech_timestamps(audio, opts)]


def snap_words_to_speech(words: list, regions: list, max_tail: float = 0.3) -> int:
    """Fix Whisper word times that drift into non-speech; returns how many words moved.

    Whisper can glue a word onto the end of the previous phrase across a pause (in the sample
    "First" was timed 33.04-34.14 s but spoken at 38.5 s). A word mostly outside speech moves
    to the start of the next speech region; a word end overhanging a region's end is trimmed.
    """
    moved, prev_end = 0, 0.0
    in_speech = lambda t: any(a <= t < b for a, b in regions)
    for w in words:
        dur = w["end"] - w["start"]
        est = min(dur, max(0.25, 0.07 * len(w["word"])))
        inside = max((min(w["end"], b) - max(w["start"], a) for a, b in regions), default=0.0)
        if dur > 0 and inside / dur < 0.4:
            # Mostly outside speech: put it in the first speech region that overlaps or follows
            # the word and still has room after the previous word (words stay in order).
            # Whisper drifts both ways: "First" was timed 5.5 s early, "Fantastic." 0.8 s late.
            for a, b in regions:
                if b <= w["start"]:
                    continue
                start = max(a, prev_end)
                if b - start >= 0.8 * est:
                    w["start"], w["end"] = start, start + est
                    moved += 1
                    break
        else:
            # Starts in silence but a speech region begins inside the word: start it there.
            if not in_speech(w["start"]):
                onset = next((a for a, b in regions if w["start"] < a < w["end"]), None)
                if onset is not None:
                    w["start"] = onset
                    moved += 1
            for a, b in regions:
                if a <= w["start"] < b and w["end"] > b + max_tail:
                    w["end"] = b
                    moved += 1
                    break
        prev_end = max(prev_end, w["end"])
    return moved


def _keep_ranges(spans: list, duration: float, cfg: dict, fps: float) -> list:
    """Kept ranges from speech spans: a gap >= pause_min_sec is cut.

    Bounds are snapped to the frame grid so cut.py's frame-accurate cut matches the
    time map exactly (captions are re-timed from it).
    """
    lead, tail, gap_min = cfg["cut_margin_lead"], cfg["cut_margin_tail"], cfg["pause_min_sec"]
    merged = []
    for s, e in sorted(spans):
        if merged and s - merged[-1][1] < gap_min:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    spans = merged
    keep = []
    for s, e in spans:
        a, b = max(0.0, s - lead), min(duration, e + tail)
        if keep and a <= keep[-1][1]:
            keep[-1][1] = b
        else:
            keep.append([a, b])
    return [[_frame(a, fps), _frame(b, fps)] for a, b in keep if b - a > 0.1]


def _timemap(keep: list, duration: float) -> dict:
    kept, removed, out_t, prev = [], [], 0.0, 0.0
    for a, b in keep:
        if a > prev:
            removed.append({"source_start": prev, "source_end": a, "output_at": round(out_t, 4)})
        kept.append({"source_start": a, "source_end": b,
                     "output_start": round(out_t, 4), "output_end": round(out_t + b - a, 4)})
        out_t += b - a
        prev = b
    if prev < duration:
        removed.append({"source_start": prev, "source_end": duration, "output_at": round(out_t, 4)})
    return {"kept": kept, "removed": removed}


def smooth_cut(src: Path, keep: list, out: Path, fps: float, xfade_frames: int,
               has_audio: bool = True, fps_expr: str | None = None) -> list:
    """Join the kept ranges with an equal-power audio crossfade at every cut.

    Each join overlaps the end of one range's sound with the start of the next for
    `xfade_frames` frames (acrossfade, qsin curves), so neither the voice nor the music under
    it clicks or jumps. The picture cuts in the middle of that overlap: interior video edges
    are trimmed by half the fade, which keeps sound and picture the same length and in sync.
    The fade lands inside the cut margins (lead/tail), never on speech.

    All bounds are integer frame numbers (video) and integer sample numbers (audio):
    float times like 0.6667 s fall just after frame 20 (0.66667 s) and made trim drop frames,
    which put the picture 1-3 frames ahead of the sound.
    Returns the video ranges as placed, in seconds, for the time map.
    """
    sr = 48000
    xf = max(2, int(xfade_frames) // 2 * 2)  # even, so the picture cut sits mid-fade
    hf = xf // 2
    spf = sr / fps
    n = len(keep)
    fr = [(int(round(a * fps)), int(round(b * fps))) for a, b in keep]
    vfr = [(fa + (hf if i > 0 else 0), fb - (hf if i < n - 1 else 0)) for i, (fa, fb) in enumerate(fr)]
    if n == 0:
        raise ValueError("nothing to keep")
    # fps filter first: frame numbers then equal time x fps even for variable-frame-rate sources
    fc = [f"[0:v]fps={fps_expr or fps},split={n}" + "".join(f"[vs{i}]" for i in range(n))]
    for i, (va, vb) in enumerate(vfr):
        fc.append(f"[vs{i}]trim=start_frame={va}:end_frame={vb},setpts=PTS-STARTPTS[v{i}]")
    fc.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v]")
    vr = [[va / fps, vb / fps] for va, vb in vfr]
    total = sum(b - a for a, b in vr)
    if has_audio:
        fc.append(f"[0:a]aresample={sr},asplit={n}" + "".join(f"[as{i}]" for i in range(n)))
        for i, (fa, fb) in enumerate(fr):
            fc.append(f"[as{i}]atrim=start_sample={round(fa * spf)}:end_sample={round(fb * spf)},"
                      f"asetpts=PTS-STARTPTS[a{i}]")
        prev = "a0"
        for i in range(1, n):
            fc.append(f"[{prev}][a{i}]acrossfade=ns={round(xf * spf)}:c1=qsin:c2=qsin[ax{i}]")
            prev = f"ax{i}"
        # tiny fades at the very start and end so the clip never starts or stops on a click
        fc.append(f"[{prev}]afade=t=in:d=0.02,afade=t=out:st={max(0.0, total - 0.25):.6f}:d=0.25,"
                  f"aformat=channel_layouts=stereo[a]")
    else:  # no audio stream: a silent stereo track keeps every later stage uniform
        fc.append(f"anullsrc=r={sr}:cl=stereo,atrim=end_sample={round(total * sr)}[a]")
    script = out.with_suffix(".filter.txt")
    script.write_text(";\n".join(fc), encoding="utf-8")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(src),
           "-/filter_complex", str(script), "-map", "[v]", "-map", "[a]",
           "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
           "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(out)]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise RuntimeError(f"smooth cut failed: {p.stderr.strip()[-800:]}")
    return vr


def map_time(t: float, tm: dict):
    """Source time -> output time, or None when t falls in a removed range."""
    for k in tm["kept"]:
        if k["source_start"] <= t <= k["source_end"]:
            return k["output_start"] + (t - k["source_start"])
    return None


def stage_cut(src: Path, work: Path, cfg: dict, src_info: dict) -> dict:
    out = work / "cut.mp4"
    duration, fps = src_info["duration"], src_info["fps"]
    if cfg["cut_mode"] == "silence":  # level-based: fine for clean speech, blind under music
        doc = skill("silence", str(src), "-o", str(out), "--overwrite",
                    "--threshold", str(cfg["silence_threshold_db"]),
                    "--min-silence", str(cfg["pause_min_sec"]),
                    "--timemap", str(work / "timemap.json"))
        tm = json.loads((work / "timemap.json").read_text(encoding="utf-8"))
    else:
        regions = json.loads((work / "speech.json").read_text(encoding="utf-8"))
        keep = _keep_ranges(regions, duration, cfg, fps)
        no_speech = not keep
        if no_speech:  # silent, music-only or no audio: nothing to cut on, keep the whole video
            keep = [[0.0, _frame(duration, fps)]]
            log("cut", "no speech found: keeping the whole video uncut")
        xf = cfg["cut_crossfade_frames"] / fps
        if xf > 0 or no_speech or not src_info["has_audio"]:
            vr = smooth_cut(src, keep, out, fps, max(2, cfg["cut_crossfade_frames"]),
                            has_audio=src_info["has_audio"], fps_expr=src_info.get("fps_expr"))
            tm = _timemap(vr, duration)  # the picture's ranges are the timeline captions follow
            doc = skill("probe", str(out))
            doc = {"probe": doc, "wrote": "no speech: kept uncut" if no_speech else
                   f"{doc['duration']:.3f} s, {len(keep) - 1} cuts with "
                   f"{xf * 1000:.0f} ms equal-power audio crossfades"}
        else:
            tm = _timemap(keep, duration)
            segs = ",".join(f"{a:.4f}-{b:.4f}" for a, b in keep)
            doc = skill("cut", str(src), "--segments", segs, "--accurate", "-o", str(out), "--overwrite")
        (work / "timemap.json").write_text(json.dumps(tm, indent=2), encoding="utf-8")
    out_dur = (doc.get("probe") or {}).get("duration") or doc.get("output_duration")
    expected = sum(k["source_end"] - k["source_start"] for k in tm["kept"])

    # Re-time the word captions onto the cut timeline.
    caps = json.loads((work / "captions_source.json").read_text(encoding="utf-8"))
    mapped, dropped = [], 0
    for c in caps:
        s, e = map_time(c["startMs"] / 1000, tm), map_time(c["endMs"] / 1000, tm)
        if s is None and e is None:
            dropped += 1
            continue
        s = s if s is not None else e - (c["endMs"] - c["startMs"]) / 1000
        e = e if e is not None else s + (c["endMs"] - c["startMs"]) / 1000
        mapped.append({**c, "startMs": int(s * 1000), "endMs": max(int(e * 1000), int(s * 1000) + 1),
                       "timestampMs": int((s + e) * 500)})
    # With pauses removed, the next sentence (often another speaker) follows within the page
    # window, so end a caption page at sentence punctuation and at every cut.
    cut_points = [r["output_at"] * 1000 for r in tm["removed"]]
    for a, b in zip(mapped, mapped[1:]):
        across_cut = any(a["endMs"] <= p <= b["startMs"] + 1 for p in cut_points)
        if a["text"].rstrip().endswith((".", "?", "!")) or across_cut:
            a["pageBreakAfter"] = True
    (work / "captions.json").write_text(json.dumps(mapped, indent=2), encoding="utf-8")
    return {
        "mode": cfg["cut_mode"],
        "output": out.name,
        "source_sec": duration,
        "duration": out_dur,
        "expected_sec": round(expected, 3),
        "kept_ranges": len(tm["kept"]),
        "removed_ranges": len(tm["removed"]),
        "removed_sec": round(sum(r["source_end"] - r["source_start"] for r in tm["removed"]), 3),
        "captions_mapped": len(mapped),
        "captions_dropped": dropped,
        "summary": doc.get("wrote"),
    }


def stage_audio(clip: Path, work: Path, cfg: dict) -> dict:
    """Two-pass EBU R128 loudness normalisation of the cut (video stream-copied)."""
    before = skill("loudness", str(clip), "--measure-only", strict=False)
    out = work / "cut_audio.mp4"
    m = before.get("measured") or {}
    lufs = float(m["input_i"]) if m.get("input_i") not in (None, "-inf") else float("-inf")
    if before.get("silent") or lufs < -60:
        # Normalising silence would only amplify noise to -14 LUFS; leave it as it is.
        shutil.copyfile(clip, out)
        log("audio", f"audio is silent ({lufs} LUFS): loudness left unchanged")
        return {"output": out.name, "skipped": "silent audio", "before": {"lufs": lufs}, "after": {"lufs": lufs}}
    doc = skill("loudness", str(clip), "-I", str(cfg["loudness_lufs"]), "--tp", str(cfg["true_peak_db"]),
                "-o", str(out), "--overwrite")
    after = skill("loudness", str(out), "--measure-only")
    def pick(d):
        m = d.get("measured") or {}
        return {"lufs": float(m["input_i"]), "true_peak_db": float(m["input_tp"]), "lra": float(m["input_lra"])}
    return {"output": out.name, "target_lufs": cfg["loudness_lufs"], "target_tp": cfg["true_peak_db"],
            "before": pick(before), "after": pick(after), "summary": doc.get("wrote")}


_CUDA_DIRS_ADDED: list = []


def _add_cuda_dlls(cfg: dict) -> list:
    """Make CUDA 12 cuBLAS/cuDNN DLLs loadable for ctranslate2 on Windows.

    `cuda_dll_dirs` lists folders holding pip's nvidia-* packages (each has */bin with the
    DLLs). Pointing it at an existing install (clip-tools' venv) avoids a second 1.9 GB copy;
    this venv's own site-packages/nvidia is used too if those packages are ever installed here.
    """
    if _CUDA_DIRS_ADDED:
        return _CUDA_DIRS_ADDED
    roots = [Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"]
    roots += [Path(p) for p in cfg.get("cuda_dll_dirs") or []]
    for root in roots:
        for d in sorted(root.glob("*/bin")):
            if any(d.glob("*.dll")):
                os.add_dll_directory(str(d))
                os.environ["PATH"] = str(d) + os.pathsep + os.environ["PATH"]
                _CUDA_DIRS_ADDED.append(str(d))
    return _CUDA_DIRS_ADDED


def _transcribe_on(device: str, clip: Path, cfg: dict):
    from faster_whisper import WhisperModel

    if device == "cuda":
        _add_cuda_dlls(cfg)

    model_path = os.environ.get("CLIPFORGE_WHISPER_MODEL") or cfg["whisper_model"]
    compute = "int8_float16" if device == "cuda" else "int8"
    model = WhisperModel(model_path, device=device, compute_type=compute)
    segs, info = model.transcribe(
        str(clip), word_timestamps=True, vad_filter=True, language=cfg["language"]
    )
    # segments is lazy: CUDA library errors only surface while iterating.
    return [w for s in segs for w in (s.words or [])], info


def stage_transcribe(clip: Path, work: Path, cfg: dict, src_info: dict) -> dict:
    t = time.time()
    if not src_info["has_audio"]:
        for name, data in (("words_raw.json", {"words": []}), ("words.json", {"words": []}),
                           ("speech.json", []), ("captions_source.json", [])):
            (work / name).write_text(json.dumps(data), encoding="utf-8")
        (work / "transcript.txt").write_text("", encoding="utf-8")
        log("transcribe", "source has no audio stream: no transcript, no captions")
        return {"device": None, "language": None, "words": 0, "speech_regions": 0,
                "words_retimed_to_speech": 0, "text": "", "note": "no audio stream"}
    want = cfg["whisper_device"]
    device = "cpu" if want == "cpu" else "cuda"
    try:
        words, info = _transcribe_on(device, clip, cfg)
    except Exception as e:  # no usable CUDA runtime: say so, then CPU
        if want != "auto" or device != "cuda":
            raise
        log("transcribe", f"GPU unavailable ({str(e)[:90]}); using CPU int8")
        device = "cpu"
        words, info = _transcribe_on(device, clip, cfg)
    wj = [{"word": w.word.strip(), "start": round(w.start, 3), "end": round(w.end, 3),
           "probability": round(float(w.probability), 3)} for w in words if w.word.strip()]
    # whisper-JSON shaped, so ffmpeg-skill tools (--words) can read it too
    (work / "words_raw.json").write_text(json.dumps({"words": wj}, indent=2), encoding="utf-8")

    regions = speech_regions(clip)
    (work / "speech.json").write_text(json.dumps(regions), encoding="utf-8")
    snapped = snap_words_to_speech(wj, regions)
    (work / "words.json").write_text(json.dumps({"words": wj}, indent=2), encoding="utf-8")

    captions = []
    for w in wj:
        start, end = int(w["start"] * 1000), int(w["end"] * 1000)
        captions.append({
            "text": (" " if captions else "") + w["word"],
            "startMs": start,
            "endMs": max(end, start + 1),
            "timestampMs": (start + end) // 2,
            "confidence": w["probability"],
        })
    (work / "captions_source.json").write_text(json.dumps(captions, indent=2), encoding="utf-8")
    text = "".join(c["text"] for c in captions)
    (work / "transcript.txt").write_text(text, encoding="utf-8")
    return {
        "device": device,
        "language": info.language,
        "audio_sec": round(info.duration, 2),
        "took_sec": round(time.time() - t, 1),
        "words": len(captions),
        "speech_regions": len(regions),
        "words_retimed_to_speech": snapped,
        "text": text,
    }


def stage_render(clip: Path, work: Path, cfg: dict, duration: float) -> dict:
    public = REMOTION / "public"
    public.mkdir(exist_ok=True)
    asset = f"clip_{work.name}.mp4"
    shutil.copyfile(clip, public / asset)
    props = {
        "src": asset,
        "durationSec": duration,
        "layout": cfg["layout"],
        "captions": json.loads((work / "captions.json").read_text(encoding="utf-8")) if cfg["captions"] else [],
        "captionY": int(cfg["caption_y"]),
    }
    props_file = work / "props.json"
    props_file.write_text(json.dumps(props), encoding="utf-8")
    out = work / "vertical.mp4"
    npx = "npx.cmd" if os.name == "nt" else "npx"
    cmd = [
        npx, "remotion", "render", "src/index.ts", "Vertical", str(out),
        f"--props={props_file}", "--codec=h264", "--audio-codec=aac", "--overwrite",
        # Default output is full-range yuvj420p, which iOS/QuickTime and Reels reject.
        "--pixel-format=yuv420p", "--color-space=bt709",
        f"--is-production={'true' if cfg['remotion_production'] else 'false'}",
    ]
    t = time.time()
    try:
        p = subprocess.run(cmd, cwd=REMOTION, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
    finally:
        (public / asset).unlink(missing_ok=True)
    if p.returncode != 0 or not out.exists():
        log_text = (p.stderr or "") + (p.stdout or "")
        (work / "render_error.log").write_text(log_text, encoding="utf-8")
        errs = [ln for ln in log_text.splitlines() if "rror" in ln and not ln.strip().startswith("at ")]
        raise RuntimeError(f"remotion render failed (exit {p.returncode}): "
                           f"{' | '.join(errs[:4]) or log_text[-600:]} (full log: render_error.log)")
    return {"output": out.name, "took_sec": round(time.time() - t, 1)}


def stage_export(rendered: Path, work: Path, final: Path, cfg: dict) -> dict:
    exp = skill("export", str(rendered), "--preset", cfg["platform"], "-o", str(final), "--overwrite")
    chk = skill("check", str(final), "--platform", cfg["platform"], strict=False)
    failed = [c["check"] for c in chk.get("checks", []) if c.get("status") == "FAIL"]
    if failed:
        log("export", f"platform check FAILED: {', '.join(failed)} (see report.json)")
    pr = exp.get("probe") or {}
    v, a = pr.get("video") or {}, pr.get("audio") or {}
    return {
        "output": str(final.relative_to(ROOT)),
        "summary": exp.get("wrote"),
        "width": v.get("width"), "height": v.get("height"), "fps": v.get("fps"),
        "video_codec": v.get("codec"), "audio_codec": a.get("codec"),
        "duration": pr.get("duration"),
        "check_ok": chk.get("ok"),
        "check_failed_names": failed,
        "check_failed": chk.get("failed"),
        "check_warnings": chk.get("warnings"),
        "checks": [
            {"check": c.get("check"), "status": c.get("status"), "value": c.get("value")}
            for c in chk.get("checks", [])
        ],
    }


# ---------------------------------------------------------------- main

def download(url: str) -> Path:
    dest = ROOT / "input"
    dest.mkdir(exist_ok=True)
    tmpl = str(dest / "%(title).80B [%(id)s].%(ext)s")
    cmd = [PY, "-m", "yt_dlp", "-f", "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b",
           "--merge-output-format", "mp4", "--restrict-filenames", "-o", tmpl,
           "--print", "after_move:filepath", url]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise RuntimeError(f"yt-dlp failed: {p.stderr.strip()[-800:]}")
    return Path(p.stdout.strip().splitlines()[-1])


VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
WATCH_DIR = ROOT / "input" / "clipforge"
OUT_DIR = ROOT / "output" / "clipforge"


def process(src: Path, cfg: dict) -> dict:
    """Run every stage on one video. Returns {"status": ok|check_failed|failed, ...}."""
    cfg = dict(cfg)
    src = src.resolve()
    work = ROOT / "work" / "clipforge" / src.stem.replace(" ", "_")[:60]
    work.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    final = OUT_DIR / f"{work.name}_{cfg['platform']}.mp4"
    report = {"input": str(src), "config": cfg, "stages": {}}

    def run(name, fn, *a):
        t = time.time()
        log(name, "start")
        res = fn(*a)
        res["stage_sec"] = round(time.time() - t, 1)
        report["stages"][name] = res
        log(name, f"done in {res['stage_sec']} s")
        (work / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        return res

    try:
        probe = skill("probe", str(src))
        v = probe.get("video") or {}
        if not v:
            raise RuntimeError("no video stream in this file")
        src_info = {"duration": float(probe["duration"]), "fps": float(v["fps"]),
                    "fps_expr": v.get("r_frame_rate") or None, "has_audio": bool(probe.get("audio"))}
        w, h = v["width"], v["height"]
        if v.get("rotation") in (90, -90, 270, -270):
            w, h = h, w
        if cfg["layout"] == "auto":  # landscape: whole frame over a blurred fill; portrait: fill the frame
            cfg["layout"] = "crop" if h >= w else "blur"
        report["source"] = {**src_info, "width": w, "height": h, "layout": cfg["layout"]}
        log("source", f"{src.name}: {w}x{h} {src_info['fps']:.2f} fps, {src_info['duration']:.1f} s, "
                      f"audio={'yes' if src_info['has_audio'] else 'none'}, layout={cfg['layout']}")
        run("scenes", stage_scenes, src, work, src_info)
        run("transcribe", stage_transcribe, src, work, cfg, src_info)
        cut = run("cut", stage_cut, src, work, cfg, src_info)
        run("audio", stage_audio, work / "cut.mp4", work, cfg)
        run("render", stage_render, work / "cut_audio.mp4", work, cfg, cut["duration"])
        ex = run("export", stage_export, work / "vertical.mp4", work, final, cfg)
    except Exception as e:
        report["error"] = str(e)
        report["status"] = "failed"
        (work / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        log("FAILED", str(e))
        return {"status": "failed", "input": str(src), "error": str(e), "report": str(work / "report.json")}
    report["status"] = "ok" if not ex["check_failed_names"] else "check_failed"
    (work / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    log("done", f"{final}  ({report['status']}; report: {work / 'report.json'})")
    return {"status": report["status"], "input": str(src), "output": str(final),
            "failed_checks": ex["check_failed_names"], "report": str(work / "report.json")}


def expand(paths: list) -> list:
    out = []
    for p in map(Path, paths):
        if p.is_dir():
            out += sorted(f for f in p.iterdir() if f.suffix.lower() in VIDEO_EXT and f.is_file())
        elif p.is_file():
            out.append(p)
        else:
            log("skip", f"not found: {p}")
    return out


def summarize(results: list) -> int:
    print("\n=== ClipForge summary ===")
    for r in results:
        line = r.get("output") or r.get("error")
        extra = f" (failed checks: {', '.join(r['failed_checks'])})" if r.get("failed_checks") else ""
        print(f"  {r['status']:<13} {Path(r['input']).name} -> {line}{extra}")
    if any(r["status"] == "failed" for r in results):
        return 1
    return 2 if any(r["status"] == "check_failed" for r in results) else 0


def watch(cfg: dict, interval: float = 5.0) -> int:
    """Process every video dropped into input/clipforge/, then move it to _done/ or _failed/."""
    done, failed = WATCH_DIR / "_done", WATCH_DIR / "_failed"
    for d in (WATCH_DIR, done, failed):
        d.mkdir(parents=True, exist_ok=True)
    log("watch", f"watching {WATCH_DIR}  (drop videos here; Ctrl+C to stop)")
    sizes: dict = {}
    try:
        while True:
            for f in sorted(WATCH_DIR.iterdir()):
                if not f.is_file() or f.suffix.lower() not in VIDEO_EXT:
                    continue
                size = f.stat().st_size
                if sizes.get(f) != size:  # still being copied: wait for the size to settle
                    sizes[f] = size
                    continue
                sizes.pop(f, None)
                res = process(f, cfg)
                dest = (failed if res["status"] == "failed" else done) / f.name
                if dest.exists():
                    dest = dest.with_name(f"{f.stem}_{time.strftime('%Y%m%d-%H%M%S')}{f.suffix}")
                shutil.move(str(f), str(dest))
                log("watch", f"{res['status']}: {f.name} moved to {dest.parent.name}/")
            time.sleep(interval)
    except KeyboardInterrupt:
        log("watch", "stopped")
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="*", help="video files and/or folders of videos")
    ap.add_argument("--download", metavar="URL", action="append", help="fetch a source with yt-dlp first (repeatable)")
    ap.add_argument("--watch", action="store_true", help=f"process videos dropped into {WATCH_DIR}")
    ap.add_argument("--layout", choices=["auto", "blur", "crop"])
    ap.add_argument("--platform", help="ffmpeg-skill export preset (reels, shorts, tiktok...)")
    ap.add_argument("--language", help="spoken language code, e.g. en, hi (default: detect)")
    ap.add_argument("--no-captions", action="store_true", help="no captions (source already has some)")
    ap.add_argument("--caption-y", type=int, help="caption block top in px (default 1340; ~250 = near the top)")
    args = ap.parse_args()

    cfg = load_config()
    for k in ("layout", "platform", "language", "caption_y"):
        if getattr(args, k):
            cfg[k] = getattr(args, k)
    if args.no_captions:
        cfg["captions"] = False
    if args.watch:
        return watch(cfg)
    sources = expand(args.inputs)
    for url in args.download or []:
        try:
            sources.append(download(url))
        except Exception as e:
            log("FAILED", f"download {url}: {e}")
    if not sources:
        ap.error("no input videos (pass files or folders, --download URL, or --watch)")
    return summarize([process(s, cfg) for s in sources])


if __name__ == "__main__":
    sys.exit(main())
