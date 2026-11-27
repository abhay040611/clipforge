"""Integration-audit measurements: A/V sync, subtitle sync, MP4 export validity.

Usage (from project root):
  python samples/audit/analyze.py avsync <video>           # beep onsets vs white-flash onsets
  python samples/audit/analyze.py subsync <ass> <transcript.json>
  python samples/audit/analyze.py export <video> [...]
"""
from __future__ import annotations

import json
import re
import statistics
import subprocess
import sys


def sh(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL)


def fps_of(path: str) -> float:
    out = sh(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
              "stream=avg_frame_rate", "-of", "csv=p=0", path]).stdout.strip()
    n, d = out.split("/")
    return float(n) / float(d)


def beep_onsets(path: str) -> list[float]:
    err = sh(["ffmpeg", "-hide_banner", "-nostdin", "-i", path, "-vn", "-af",
              "silencedetect=noise=-30dB:d=0.04", "-f", "null", "-"]).stderr
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", err)]
    onsets = list(ends)
    if not starts or starts[0] > 0.05:  # file starts with sound
        onsets.insert(0, 0.0)
    dur = float(sh(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                    path]).stdout.strip())
    return [o for o in onsets if o < dur - 0.06]  # silence "ending" at EOF is not a beep


def flash_onsets(path: str) -> list[float]:
    out = sh(["ffprobe", "-v", "error", "-f", "lavfi",
              f"movie={path.replace(chr(92), '/').replace(':', chr(92) + ':')},signalstats",
              "-show_entries", "frame=pts_time:frame_tags=lavfi.signalstats.YAVG", "-of", "csv=p=0"]).stdout
    frames = []
    for line in out.splitlines():
        parts = line.split(",")
        if len(parts) >= 2:
            try:
                frames.append((float(parts[0]), float(parts[1])))
            except ValueError:
                pass
    if not frames:
        return []
    lo, hi = min(y for _, y in frames), max(y for _, y in frames)
    th = lo + (hi - lo) * 0.5
    onsets, prev = [], False
    for t, y in frames:
        on = y > th
        if on and not prev:
            onsets.append(t)
        prev = on
    return onsets


def avsync(path: str) -> dict:
    fps = fps_of(path)
    beeps, flashes = beep_onsets(path), flash_onsets(path)
    offsets = []
    for b in beeps:
        if flashes:
            f = min(flashes, key=lambda x: abs(x - b))
            offsets.append(round((b - f) * 1000, 1))
    frame_ms = 1000 / fps
    worst = max((abs(o) for o in offsets), default=None)
    res = {"file": path, "fps": fps, "beeps": len(beeps), "flashes": len(flashes),
           "offsets_ms": offsets, "worst_ms": worst, "frame_ms": round(frame_ms, 1),
           "passed": bool(offsets) and len(beeps) == len(flashes) and worst <= max(frame_ms, 45)}
    return res


def avsync_rel(src: str, out: str) -> dict:
    """Drift introduced by the edit: per-beep offset in output minus the same beep's offset in source."""
    a, b = avsync(src), avsync(out)
    n = min(len(a["offsets_ms"]), len(b["offsets_ms"]))
    drift = [round(b["offsets_ms"][i] - a["offsets_ms"][i], 1) for i in range(n)]
    worst = max((abs(d) for d in drift), default=None)
    return {"file": out, "beeps_src": a["beeps"], "beeps_out": b["beeps"], "flashes_out": b["flashes"],
            "worst_drift_ms": worst, "last5_drift_ms": drift[-5:],
            "passed": a["beeps"] == b["beeps"] == b["flashes"] and worst is not None and worst <= 45}


def subsync(ass_path: str, transcript_path: str) -> dict:
    events = []
    for line in open(ass_path, encoding="utf-8"):
        if not line.startswith("Dialogue:"):
            continue
        f = line.split(",", 9)
        h, m, s = f[1].split(":")
        start = int(h) * 3600 + int(m) * 60 + float(s)
        text = f[9]
        hl = re.search(r"\\c&H0000E5FF[^}]*\}([^{]+)\{", text)  # highlighted (active) word in reels style
        word = hl.group(1) if hl else re.sub(r"\{[^}]*\}", "", text).split()[0]
        events.append((start, norm(word)))
    tr = json.load(open(transcript_path, encoding="utf-8"))
    words = [(w["start"], norm(w["word"])) for s in tr["segments"] for w in s["words"]]
    offsets, j, unmatched = [], 0, 0
    for start, word in events:
        for k in range(j, min(j + 15, len(words))):  # sequential match; covers 7-word subtitle chunks
            if words[k][1] == word:
                offsets.append(round((start - words[k][0]) * 1000))
                j = k + 1
                break
        else:
            unmatched += 1
    absd = sorted(abs(o) for o in offsets)
    p95 = absd[int(len(absd) * 0.95) - 1] if absd else None
    med = statistics.median(absd) if absd else None
    return {"events": len(events), "matched": len(offsets), "unmatched": unmatched,
            "median_abs_ms": med, "p95_abs_ms": p95, "max_abs_ms": absd[-1] if absd else None,
            "passed": bool(absd) and med <= 150 and p95 <= 300 and len(offsets) >= 0.8 * len(events)}


def subsync_time(ass_path: str, transcript_path: str, shift: float = 0.0) -> dict:
    """Spelling-independent check (for Hindi, where two transcriptions differ in wording):
    distance from each caption start to the nearest word onset in a fresh transcription of the output.
    `shift` deliberately offsets captions, as a control that the metric detects bad sync."""
    starts = []
    for line in open(ass_path, encoding="utf-8"):
        if line.startswith("Dialogue:"):
            h, m, s = line.split(",", 9)[1].split(":")
            starts.append(int(h) * 3600 + int(m) * 60 + float(s) + shift)
    tr = json.load(open(transcript_path, encoding="utf-8"))
    onsets = sorted(w["start"] for s in tr["segments"] for w in s["words"])
    d = sorted(abs(min(onsets, key=lambda o: abs(o - t)) - t) * 1000 for t in starts)
    med, p90 = statistics.median(d), d[int(len(d) * 0.9) - 1]
    return {"shift_s": shift, "events": len(d), "median_ms": round(med), "p90_ms": round(p90),
            # limits calibrated with shift controls: correct sync ~20 ms median, 0.3-0.6 s shift ~70 ms
            "passed": med <= 40 and p90 <= 180}


def norm(w: str) -> str:
    return re.sub(r"[^\w]", "", w.lower())


def export(path: str) -> dict:
    p = json.loads(sh(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
                       "-show_format", path]).stdout)
    v = next(s for s in p["streams"] if s["codec_type"] == "video")
    a = next((s for s in p["streams"] if s["codec_type"] == "audio"), {})
    with open(path, "rb") as fh:
        head = fh.read(256 * 1024)
    moov, mdat = head.find(b"moov"), head.find(b"mdat")
    faststart = moov != -1 and (mdat == -1 or moov < mdat)
    dec = sh(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-i", path, "-f", "null", "-"])
    vd, ad = float(v.get("duration", 0)), float(a.get("duration", 0))
    checks = {
        "h264": v["codec_name"] == "h264",
        "yuv420p": v.get("pix_fmt") == "yuv420p",
        "aac_48k": a.get("codec_name") == "aac" and a.get("sample_rate") == "48000",
        "faststart": faststart,
        "decodes_clean": dec.returncode == 0 and not dec.stderr.strip(),
        "streams_same_length": abs(vd - ad) < 0.1,
    }
    return {"file": path, "size_mb": round(int(p["format"]["size"]) / 1e6, 1),
            "duration": round(float(p["format"]["duration"]), 2), "video_dur": vd, "audio_dur": ad,
            "checks": checks, "passed": all(checks.values()),
            "decode_errors": dec.stderr.strip()[:300]}


if __name__ == "__main__":
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "avsync":
        print(json.dumps(avsync(args[0])))
    elif cmd == "avsync_rel":
        print(json.dumps(avsync_rel(args[0], args[1])))
    elif cmd == "subsync_time":
        print(json.dumps(subsync_time(args[0], args[1], float(args[2]) if len(args) > 2 else 0.0)))
    elif cmd == "subsync":
        print(json.dumps(subsync(args[0], args[1])))
    elif cmd == "export":
        for f in args:
            print(json.dumps(export(f)))
