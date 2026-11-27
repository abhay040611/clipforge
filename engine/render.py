"""One-pass render: cut -> reframe -> captions -> loudness -> encode."""
from __future__ import annotations

import re
from pathlib import Path

from .cut import Range
from .util import ffmpeg, log


def snap(keeps: list[Range], fps: float) -> list[Range]:
    """Align cut points to the frame grid so audio and video cut lengths match (no A/V drift)."""
    out = []
    for a, b in keeps:
        a2, b2 = round(a * fps) / fps, round(b * fps) / fps
        if b2 - a2 >= 1 / fps:
            out.append([a2, b2])
    return out


def reframe_filter(mode: str, w: int, h: int) -> str:
    if mode == "crop":
        return f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"
    if mode == "blur":
        return (f"split[rfa][rfb];"
                f"[rfa]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
                f"boxblur=25:2,eq=brightness=-0.08[rfbg];"
                f"[rfb]scale={w}:{h}:force_original_aspect_ratio=decrease[rffg];"
                f"[rfbg][rffg]overlay=(W-w)/2:(H-h)/2,setsar=1")
    # fit (letterbox / pillarbox)
    return (f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1")


def sum_expr(terms: list[str], group: int = 50) -> str:
    """Join terms with '+' as a bracketed tree. ffmpeg's expression parser fails on a flat sum of
    more than ~100-150 terms (a 30-min video had 336 cuts); groups of 50 work for thousands."""
    while len(terms) > group:
        terms = ["(" + "+".join(terms[i:i + group]) + ")" for i in range(0, len(terms), group)]
    return "+".join(terms)


COMPRESSOR ="acompressor=threshold=-24dB:ratio=3:attack=5:release=120:makeup=4"


def master_chain(preset: dict, gain_db: float) -> list[str]:
    """Loudness mastering: optional gentle compression -> gain -> fast true-peak limiter.

    loudnorm alone lands 2-4 LU short on peaky speech (measured in the integration audit),
    so the gain is found by measurement instead (see tune_loudness)."""
    lo = preset["loudness"]
    # 1 dB headroom: alimiter limits sample peaks; AAC encoding adds ~0.5-0.8 dB true-peak overshoot
    limit = 10 ** ((lo["true_peak"] - 1.0) / 20)
    chain = [COMPRESSOR] if lo.get("compress", True) else []
    return chain + [f"volume={gain_db:.2f}dB",
                    f"alimiter=limit={limit:.4f}:attack=1:release=60:level=false",
                    "aresample=48000"]


def _measure_cut_audio(src: Path, expr: str, preset: dict, job: Path, gain_db: float, seek: float = 0.0) -> float:
    graph = (f"[0:a]asetnsamples=n=8:p=0,aselect='{expr}',asetpts=N/SR/TB,asetnsamples=n=1024:p=0," + ",".join(master_chain(preset, gain_db))
             + ",ebur128=peak=true[m]")
    script = job / "loudness_filter.txt"
    script.write_text(graph, encoding="utf-8")
    proc = ffmpeg([*_seek_args(seek), "-i", src.resolve(), "-vn", "-/filter_complex", script.name, "-map", "[m]",
                   "-f", "null", "-"], cwd=job)
    summary = proc.stderr[proc.stderr.rfind("Summary:"):]
    m = re.search(r"I:\s+(-?[\d.]+) LUFS", summary)
    return float(m.group(1)) if m else -99.0


def tune_loudness(src: Path, expr: str, preset: dict, job: Path, start_gain: float = 0.0, seek: float = 0.0) -> float:
    """Audio-only passes: adjust gain until the mastered cut audio is within 0.3 LU of target."""
    target = preset["loudness"]["target_lufs"]
    gain, best = start_gain, (99.0, start_gain)
    for _ in range(5):
        lufs = _measure_cut_audio(src, expr, preset, job, gain, seek)
        if lufs < -70:  # (near) silent: nothing to tune
            return gain
        diff = target - lufs
        best = min(best, (abs(diff), gain))
        if abs(diff) <= 0.3:
            break
        gain += diff
    log(f"Loudness tuned: gain {best[1]:+.1f} dB (within {best[0]:.1f} LU of {target})")
    return best[1]


def _seek_args(seek: float) -> list[str]:
    return ["-ss", f"{seek:.6f}"] if seek > 0 else []


def render(src: Path, keeps: list[Range], preset: dict, job: Path, out: Path,
           captions: Path | None = None, has_audio: bool = True, gain_db: float | None = None,
           seek: float = 0.0) -> float:
    """Renders the video. gain_db=None tunes loudness first. Returns the gain used.

    seek > 0: input-seek to that source time first (keeps stay in source time). Used for clips from long sources so
    ffmpeg doesn't decode everything before the clip. 0 (default) = original behaviour."""
    fps = preset["fps"]
    w, h = preset["width"], preset["height"]
    keeps = snap(keeps, fps)
    if seek > 0:
        seek = round(seek * fps) / fps  # frame grid, like the keeps
        keeps = [[a - seek, b - seek] for a, b in keeps]
    expr = sum_expr([f"between(t,{a:.4f},{b - 0.0001:.4f})" for a, b in keeps])
    # Video: shift the window by half a frame so float error can't drop a segment's first frame
    # (each dropped frame = 1 frame of A/V drift; found in integration audit)
    half = 0.5 / fps
    vexpr = sum_expr([f"between(t,{a - half:.5f},{b - half - 0.00001:.5f})" for a, b in keeps])
    if gain_db is None:
        gain_db = tune_loudness(src, expr, preset, job, seek=seek) if has_audio else 0.0

    vchain = [f"[0:v]fps={fps}", f"select='{vexpr}'", "setpts=N/FRAME_RATE/TB",
              reframe_filter(preset.get("reframe", "fit"), w, h)]
    if captions is not None:
        vchain.append(f"subtitles={captions.name}")  # relative: ffmpeg runs with cwd=job
    vchain.append("format=yuv420p[vout]")

    audio_in = "[0:a]" if has_audio else "[1:a]"
    # asetnsamples: aselect keeps/drops whole audio frames (~21 ms each); tiny frames make cuts
    # sample-accurate so audio never drifts from video across many cuts (found in integration audit)
    achain = [f"{audio_in}asetnsamples=n=8:p=0", f"aselect='{expr}'", "asetpts=N/SR/TB",
              "asetnsamples=n=1024:p=0",
              *master_chain(preset, gain_db)]
    achain[-1] += "[aout]"

    graph = ",".join(vchain) + ";\n" + ",".join(achain)
    script = job / "filter.txt"
    script.write_text(graph, encoding="utf-8")

    args = [*_seek_args(seek), "-i", src.resolve()]
    if not has_audio:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    v = preset["video"]
    args += ["-/filter_complex", script.name, "-map", "[vout]", "-map", "[aout]",
             "-c:v", "libx264", "-preset", v["preset"], "-crf", str(v["crf"]),
             # aac_coder fast: the default coder can hang forever on some audio at 192k
             "-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k", "-ar", "48000",
             "-movflags", "+faststart", "-shortest", out.resolve()]
    total = sum(b - a for a, b in keeps)
    log(f"Rendering {total:.1f}s -> {out.name} ({w}x{h}@{fps}, reframe={preset.get('reframe')})")
    ffmpeg(args, cwd=job, timeout=max(900, total * 30))  # watchdog: never hang forever
    return gain_db


def thumbnail(video: Path, duration: float, out: Path) -> Path:
    ffmpeg(["-ss", f"{duration * 0.33:.2f}", "-i", video.resolve(), "-frames:v", "1", "-q:v", "2",
            out.resolve()])
    return out
