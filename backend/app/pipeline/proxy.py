"""Editor proxy (Phase 11): a small, seek-friendly copy of the source for the browser editor's preview.

The editor used to stream the original upload (a 30-minute 1080p file is 2.6 GB) and seeks constantly while playing
through the cut list. The proxy is 540p (long side 960), at most 30 fps, with a keyframe every 0.5 s and faststart,
and the same aspect ratio and timeline as the source, so the editor's crop/caption maths is unchanged.
Made on the GPU (NVDEC decode, scale_cuda, NVENC) when available, otherwise on the CPU, as a background task on the
render queue after the analysis succeeds (not inside it: alongside transcription it slowed a 30-min analysis from
50 s to 82 s). Until it exists, or if it fails, the editor streams the original.
"""
from __future__ import annotations

import subprocess
import time
from collections.abc import Callable
from pathlib import Path

LONG_SIDE = 960


def size(w: int, h: int) -> tuple[int, int]:
    if w >= h:
        pw = min(LONG_SIDE, w)
        return pw // 2 * 2, int(round(pw * h / w / 2)) * 2
    ph = min(LONG_SIDE, h)
    return int(round(ph * w / h / 2)) * 2, ph // 2 * 2


def _cmds(src: Path, out: Path, w: int, h: int, fps: float) -> list[tuple[str, list[str]]]:
    from app.editing.encoders import nvenc_available
    pw, ph = size(w, h)
    rate = min(30.0, fps or 30.0)
    gop = max(1, int(round(rate / 2)))
    audio = ["-c:a", "aac", "-b:a", "96k", "-ac", "2", "-ar", "48000"]
    tail = ["-g", str(gop), "-keyint_min", str(gop), *audio, "-movflags", "+faststart", str(out)]
    base = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
    cmds = []
    if nvenc_available():
        cmds.append(("gpu", [*base, "-hwaccel", "cuda", "-hwaccel_output_format", "cuda", "-i", str(src),
                             "-vf", f"scale_cuda={pw}:{ph}", "-r", f"{rate:g}",
                             "-c:v", "h264_nvenc", "-preset", "p2", "-rc", "vbr", "-cq", "30", "-b:v", "0", *tail]))
        cmds.append(("gpu-encode", [*base, "-i", str(src), "-vf", f"scale={pw}:{ph}", "-r", f"{rate:g}",
                                    "-c:v", "h264_nvenc", "-preset", "p2", "-rc", "vbr", "-cq", "30", "-b:v", "0",
                                    "-pix_fmt", "yuv420p", *tail]))
    cmds.append(("cpu", [*base, "-i", str(src), "-vf", f"scale={pw}:{ph}", "-r", f"{rate:g}",
                         "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p", *tail]))
    return cmds


def make(src: Path, out: Path, w: int, h: int, fps: float, check: Callable[[], None] | None = None,
         timeout_s: float = 3600) -> dict:
    """Make the proxy; tries GPU, then GPU encode only, then CPU. Raises the last error if all fail."""
    last = None
    for mode, cmd in _cmds(src, out, w, h, fps):
        t0 = time.perf_counter()
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            while proc.poll() is None:
                if check:
                    check()
                if time.perf_counter() - t0 > timeout_s:
                    raise TimeoutError("proxy timed out")
                time.sleep(0.25)
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        err = proc.stderr.read().decode("utf-8", "replace")[-400:]
        proc.stderr.close()
        if proc.returncode == 0 and out.exists() and out.stat().st_size > 0:
            pw, ph = size(w, h)
            return {"mode": mode, "width": pw, "height": ph, "bytes": out.stat().st_size,
                    "seconds": round(time.perf_counter() - t0, 2)}
        last = RuntimeError(f"proxy ({mode}) failed: {err}")
    raise last
