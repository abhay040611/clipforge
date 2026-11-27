"""Find the best moments in a long video for Reels/Shorts.

Automatic fallback scoring = audio energy + speech density + hook words.
For best results Claude reads transcript.txt and writes clips.json itself (see make-reels skill).
"""
from __future__ import annotations

import array
import math
import subprocess
from pathlib import Path

from .util import log, need

HOOK_WORDS = {"secret", "never", "always", "mistake", "money", "how", "why", "best", "worst",
              "crazy", "insane", "truth", "free", "stop", "kya", "kaise", "kyun", "paisa", "sach",
              "galti", "raaz", "sabse", "kabhi"}


def energy_per_second(src: Path) -> list[float]:
    rate = 8000
    proc = subprocess.run([need("ffmpeg"), "-v", "error", "-i", str(src), "-vn", "-ac", "1",
                           "-ar", str(rate), "-f", "s16le", "-"], capture_output=True, check=True)
    samples = array.array("h", proc.stdout[: len(proc.stdout) // 2 * 2])
    out = []
    for i in range(0, len(samples), rate):
        chunk = samples[i:i + rate]
        if not chunk:
            break
        rms = math.sqrt(sum(s * s for s in chunk[::4]) / max(1, len(chunk[::4])))
        out.append(20 * math.log10(rms / 32768) if rms > 0 else -90.0)
    return out


def find(src: Path, duration: float, transcript: dict | None, count: int = 3,
         length: float = 45.0) -> list[dict]:
    energy = energy_per_second(src)
    segs = transcript["segments"] if transcript else []
    if duration <= length + 5:
        return [{"start": 0.0, "end": round(duration, 2), "title": "clip_1", "score": 0}]

    candidates = []
    t = 0.0
    while t + length <= duration:
        a, b = int(t), int(t + length)
        e = energy[a:b] or [-90.0]
        loud = sum(e) / len(e)
        dynamics = max(e) - min(e)
        words = [w for s in segs for w in s["words"] if t <= w["start"] < t + length]
        density = len(words) / length
        hooks = sum(1 for w in words[:40] if w["word"].lower().strip(".,!?") in HOOK_WORDS)
        score = (loud + 60) * 0.5 + min(dynamics, 30) * 0.2 + density * 4 + hooks * 3
        candidates.append((score, t))
        t += 5.0

    candidates.sort(reverse=True)
    picked: list[tuple[float, float]] = []
    for score, start in candidates:
        if all(abs(start - p[1]) >= length for p in picked):
            picked.append((score, start))
        if len(picked) >= count:
            break

    clips = []
    for i, (score, start) in enumerate(sorted(picked, key=lambda p: p[1]), 1):
        s, e = start, start + length
        if segs:  # snap to sentence boundaries so clips don't start/end mid-word
            starts = [x["start"] for x in segs if s - 4 <= x["start"] <= s + 4]
            ends = [x["end"] for x in segs if e - 6 <= x["end"] <= e + 4]
            s = min(starts, key=lambda v: abs(v - s)) if starts else s
            e = min(ends, key=lambda v: abs(v - e)) if ends else e
        clips.append({"start": round(s, 2), "end": round(min(e, duration), 2),
                      "title": f"clip_{i}", "score": round(score, 1)})
    log(f"Auto-picked {len(clips)} highlight(s): " +
        ", ".join(f"{c['start']:.0f}-{c['end']:.0f}s" for c in clips))
    return clips
