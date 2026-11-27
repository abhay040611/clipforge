"""Decide which parts of the source to keep: removes silences and filler words.

Output is a list of [start, end] ranges (seconds, in source time).
"""
from __future__ import annotations

import re
from pathlib import Path

from .util import ffmpeg, log

Range = list[float]


def detect_silences(src: Path, threshold_db: float, min_silence: float) -> list[Range]:
    proc = ffmpeg(["-i", src, "-vn", "-af", f"silencedetect=noise={threshold_db}dB:d={min_silence}",
                   "-f", "null", "-"])
    silences, start = [], None
    for line in proc.stderr.splitlines():
        m = re.search(r"silence_start: (-?[\d.]+)", line)
        if m:
            start = max(0.0, float(m.group(1)))
        m = re.search(r"silence_end: ([\d.]+)", line)
        if m and start is not None:
            silences.append([start, float(m.group(1))])
            start = None
    return silences


def filler_ranges(words: list[dict], fillers: list[str]) -> list[Range]:
    bad = {f.lower() for f in fillers}
    out = []
    for w in words:
        token = re.sub(r"[^\w]", "", w["word"].lower())
        if token in bad:
            out.append([w["start"], w["end"]])
    return out


def invert(remove: list[Range], start: float, end: float) -> list[Range]:
    """Turn 'ranges to remove' into 'ranges to keep' inside [start, end]."""
    keeps, cursor = [], start
    for a, b in sorted(remove):
        a, b = max(a, start), min(b, end)
        if b <= cursor:
            continue
        if a > cursor:
            keeps.append([cursor, a])
        cursor = max(cursor, b)
    if cursor < end:
        keeps.append([cursor, end])
    return keeps


def merge(ranges: list[Range], gap: float = 0.0) -> list[Range]:
    out: list[Range] = []
    for a, b in sorted(ranges):
        if out and a - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def plan_cuts(src: Path, duration: float, preset: dict, words: list[dict],
              window: Range | None = None) -> list[Range]:
    start, end = window if window else (0.0, duration)
    remove: list[Range] = []
    sc = preset["silence_cut"]
    pad = sc.get("padding", 0.1)

    if sc.get("enabled"):
        for a, b in detect_silences(src, sc["threshold_db"], sc["min_silence"]):
            # keep a little breathing room on each side of speech
            a2, b2 = a + pad, b - pad
            if b2 - a2 > 0.05:
                remove.append([a2, b2])
    if preset.get("remove_fillers") and words:
        remove.extend(filler_ranges(words, preset.get("fillers", [])))

    keeps = invert(merge(remove), start, end)
    keeps = [k for k in merge(keeps, gap=0.05) if k[1] - k[0] >= 0.25]
    if not keeps:
        keeps = [[start, end]]
    kept = sum(b - a for a, b in keeps)
    log(f"Cut plan: {len(keeps)} segments, keeping {kept:.1f}s of {end - start:.1f}s "
        f"({100 * (1 - kept / max(end - start, 0.001)):.0f}% removed)")
    return [[round(a, 3), round(b, 3)] for a, b in keeps]


def remap(t: float, keeps: list[Range]) -> float | None:
    """Source time -> output time after cuts. None if t was cut out."""
    offset = 0.0
    for a, b in keeps:
        if t < a:
            return None
        if t <= b:
            return offset + (t - a)
        offset += b - a
    return None


def limit_duration(keeps: list[Range], max_len: float | None) -> list[Range]:
    if not max_len:
        return keeps
    out, total = [], 0.0
    for a, b in keeps:
        if total + (b - a) > max_len:
            rest = max_len - total
            if rest > 0.25:
                out.append([a, round(a + rest, 3)])
            break
        out.append([a, b])
        total += b - a
    return out
