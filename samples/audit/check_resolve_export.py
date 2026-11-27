"""Validate a Resolve export: FCPXML parses, clips are contiguous, total length = MP4 length,
cut points = the engine's (frame-snapped) edit plan, source link resolves, SRT is well-formed."""
import json
import re
import subprocess
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

mp4 = Path(sys.argv[1])
plan = json.load(open(sys.argv[2]))["keeps"]
fps = int(sys.argv[3]) if len(sys.argv) > 3 else 30


def rt(s: str) -> Fraction:
    s = s.rstrip("s")
    return Fraction(s) if "/" in s else Fraction(s)


root = ET.parse(mp4.with_suffix(".fcpxml")).getroot()
clips = root.findall(".//spine/asset-clip")
src = urllib.request.url2pathname(urllib.parse.urlparse(root.find(".//media-rep").get("src")).path)
off, contiguous = Fraction(0), True
for c in clips:
    contiguous &= rt(c.get("offset")) == off
    off += rt(c.get("duration"))
dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                            str(mp4)], capture_output=True, text=True).stdout)
snapped = [(round(a * fps) / fps, round(b * fps) / fps) for a, b in plan]
snapped = [(a, b) for a, b in snapped if b - a >= 1 / fps]
starts_match = all(abs(float(rt(c.get("start"))) - a) < 0.5 / fps for c, (a, _) in zip(clips, snapped))
srt = mp4.with_suffix(".srt")
srt_ok, srt_n, srt_last = None, 0, 0.0
if srt.exists():
    blocks = srt.read_text(encoding="utf-8").strip().split("\n\n")
    ts = re.findall(r"(\d\d):(\d\d):(\d\d),(\d{3}) --> (\d\d):(\d\d):(\d\d),(\d{3})", srt.read_text(encoding="utf-8"))
    srt_n = len(blocks)
    srt_last = max((int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000 for *_, h, m, s, ms in ts), default=0)
    srt_ok = len(ts) == srt_n and srt_last <= dur + 0.5
res = {"clips": len(clips), "plan_segments": len(snapped), "contiguous": contiguous,
       "timeline_s": round(float(off), 3), "mp4_s": round(dur, 3), "length_match": abs(float(off) - dur) <= 2 / fps,
       "cut_points_match": starts_match and len(clips) == len(snapped), "source_exists": Path(src).exists(),
       "srt_blocks": srt_n, "srt_ok": srt_ok}
res["passed"] = all(res[k] for k in ("contiguous", "length_match", "cut_points_match", "source_exists")) and srt_ok is not False
print(json.dumps(res))
