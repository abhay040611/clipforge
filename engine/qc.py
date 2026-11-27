"""Final quality check. Every output must PASS before it is delivered."""
from __future__ import annotations

import re
from pathlib import Path

from .util import ffmpeg, media_info


def _loudness(path: Path) -> tuple[float, float]:
    proc = ffmpeg(["-nostats", "-i", path, "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"])
    text = proc.stderr
    summary = text[text.rfind("Summary:"):]
    i = re.search(r"I:\s+(-?[\d.]+|-inf) LUFS", summary)
    p = re.search(r"Peak:\s+(-?[\d.]+|-inf) dBFS", summary)
    lufs = float(i.group(1)) if i and i.group(1) != "-inf" else -99.0
    peak = float(p.group(1)) if p and p.group(1) != "-inf" else -99.0
    return lufs, peak


def _spans(stderr: str, start_key: str, end_key: str) -> list[tuple[float, float]]:
    spans, start = [], None
    for line in stderr.splitlines():
        m = re.search(start_key + r"[:=]\s*(-?[\d.]+)", line)
        if m:
            start = float(m.group(1))
        m = re.search(end_key + r"[:=]\s*(-?[\d.]+)", line)
        if m and start is not None:
            spans.append((start, float(m.group(1))))
            start = None
    return spans


def _visual(path: Path) -> tuple[list, list]:
    proc = ffmpeg(["-i", path, "-an", "-vf",
                   "blackdetect=d=0.3:pix_th=0.10,freezedetect=n=0.003:d=1", "-f", "null", "-"])
    black = [(float(a), float(b)) for a, b in
             re.findall(r"black_start:(-?[\d.]+) black_end:(-?[\d.]+)", proc.stderr)]
    freeze = _spans(proc.stderr, "lavfi.freezedetect.freeze_start", "lavfi.freezedetect.freeze_end")
    return black, freeze


def _silences(path: Path, min_len: float) -> list[tuple[float, float]]:
    proc = ffmpeg(["-i", path, "-vn", "-af", f"silencedetect=noise=-45dB:d={min_len}", "-f", "null", "-"])
    return _spans(proc.stderr, "silence_start", "silence_end")


def check(path: Path, preset: dict, captions_file: Path | None = None) -> dict:
    """Returns {'passed': bool, 'checks': [...], 'measured': {...}}."""
    checks = []

    def add(name: str, ok: bool, detail: str, severity: str = "fail"):
        checks.append({"check": name, "ok": ok, "severity": "ok" if ok else severity, "detail": detail})

    info = media_info(path)
    add("streams", info["has_video"] and info["has_audio"],
        f"video={info['has_video']} audio={info['has_audio']}")
    add("resolution", (info["width"], info["height"]) == (preset["width"], preset["height"]),
        f"{info['width']}x{info['height']} (want {preset['width']}x{preset['height']})")
    add("fps", abs(info["fps"] - preset["fps"]) < 0.5, f"{info['fps']} (want {preset['fps']})")
    add("duration", info["duration"] > 1.0, f"{info['duration']:.1f}s")
    if preset.get("max_duration"):
        add("max_duration", info["duration"] <= preset["max_duration"] + 0.5,
            f"{info['duration']:.1f}s (limit {preset['max_duration']}s)")

    lufs, peak = _loudness(path)
    target = preset["loudness"]["target_lufs"]
    add("loudness", abs(lufs - target) <= 1.5, f"{lufs:.1f} LUFS (target {target})")
    add("true_peak", peak <= preset["loudness"]["true_peak"] + 0.5,
        f"{peak:.1f} dBFS (max {preset['loudness']['true_peak']})")

    q = preset["qc"]
    black, freeze = _visual(path)
    long_black = [b for b in black if b[1] - b[0] > q["max_black"]]
    add("black_frames", not long_black, f"{len(long_black)} black section(s) > {q['max_black']}s "
        + ", ".join(f"{a:.1f}-{b:.1f}s" for a, b in long_black[:5]))
    long_freeze = [f for f in freeze if f[1] - f[0] > q["max_freeze"]]
    add("frozen_video", not long_freeze, f"{len(long_freeze)} freeze(s) > {q['max_freeze']}s "
        + ", ".join(f"{a:.1f}-{b:.1f}s" for a, b in long_freeze[:5]), severity="warn")
    sil = _silences(path, q["max_silence"])
    add("dead_air", not sil, f"{len(sil)} silence(s) > {q['max_silence']}s "
        + ", ".join(f"{a:.1f}-{b:.1f}s" for a, b in sil[:5]), severity="warn")

    if preset["captions"].get("enabled"):
        n = 0
        if captions_file and captions_file.exists():
            n = captions_file.read_text(encoding="utf-8").count("\nDialogue:")
        add("captions", n > 0, f"{n} caption events", severity="warn")

    passed = all(c["ok"] or c["severity"] == "warn" for c in checks)
    return {"file": str(path), "passed": passed, "checks": checks,
            "measured": {"lufs": lufs, "peak": peak, **info}}


def print_report(report: dict) -> None:
    print(f"\n=== QC {'PASS' if report['passed'] else 'FAIL'}: {Path(report['file']).name} ===")
    for c in report["checks"]:
        mark = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL"}[c["severity"]]
        print(f"  [{mark}] {c['check']:<14} {c['detail']}")
    print()
