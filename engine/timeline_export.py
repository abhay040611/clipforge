"""Export the engine's edit as a DaVinci Resolve timeline (FCPXML 1.10) + subtitles (.srt).

The finished MP4 is always rendered as usual. These files let you open the same cuts in Resolve and
fine-tune them by hand: File > Import > Timeline... (pick the .fcpxml), then drag the .srt onto the timeline.
"""
from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from xml.sax.saxutils import escape

from .cut import Range, remap
from .render import snap


def _t(seconds: float, fps: int) -> str:
    """Rational time on the frame grid, e.g. 451/30s."""
    frames = round(seconds * fps)
    f = Fraction(frames, fps)
    return f"{f.numerator}/{f.denominator}s" if f.denominator != 1 else f"{f.numerator}s"


def write_fcpxml(src: Path, keeps: list[Range], preset: dict, info: dict, out: Path) -> Path:
    fps = int(round(preset["fps"]))
    keeps = snap(keeps, fps)
    w, h = preset["width"], preset["height"]
    sw, sh = info.get("width") or w, info.get("height") or h
    total = sum(b - a for a, b in keeps)
    name = escape(out.stem)
    clips, offset = [], 0.0
    for i, (a, b) in enumerate(keeps, 1):
        clips.append(f'        <asset-clip ref="r3" name="{escape(src.stem)} {i}" offset="{_t(offset, fps)}" '
                     f'start="{_t(a, fps)}" duration="{_t(b - a, fps)}" format="r2" tcFormat="NDF"/>')
        offset += b - a
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.10">
  <resources>
    <format id="r1" frameDuration="1/{fps}s" width="{w}" height="{h}"/>
    <format id="r2" frameDuration="1/{fps}s" width="{sw}" height="{sh}"/>
    <asset id="r3" name="{escape(src.stem)}" start="0s" duration="{_t(info['duration'], fps)}" hasVideo="1" hasAudio="1" format="r2" audioSources="1" audioChannels="2" audioRate="48000">
      <media-rep kind="original-media" src="{escape(src.resolve().as_uri())}"/>
    </asset>
  </resources>
  <library>
    <event name="ClipForge Engine">
      <project name="{name}">
        <sequence format="r1" duration="{_t(total, fps)}" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">
          <spine>
{chr(10).join(clips)}
          </spine>
        </sequence>
      </project>
    </event>
  </library>
</fcpxml>
"""
    out.write_text(xml, encoding="utf-8")
    return out


def _srt_ts(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(words: list[dict], keeps: list[Range], preset: dict, out: Path, per_line: int = 7) -> Path | None:
    """Subtitles on the edited timeline (cut-out words and fillers dropped)."""
    if not words:
        return None
    fillers = {f.lower() for f in preset.get("fillers", [])} if preset.get("remove_fillers") else set()
    tl = []
    for w in words:
        token = "".join(ch for ch in w["word"].lower() if ch.isalnum())
        mid = remap((w["start"] + w["end"]) / 2, keeps)
        if token in fillers or mid is None:
            continue
        s = remap(w["start"], keeps)
        e = remap(w["end"], keeps)
        s = mid - 0.1 if s is None else s
        e = mid + 0.1 if e is None else e
        tl.append((s, e, w["word"].strip()))
    lines, n = [], 0
    for i in range(0, len(tl), per_line):
        chunk = tl[i:i + per_line]
        nxt = tl[i + per_line][0] if i + per_line < len(tl) else chunk[-1][1] + 0.3
        n += 1
        lines += [str(n), f"{_srt_ts(chunk[0][0])} --> {_srt_ts(min(chunk[-1][1] + 0.15, nxt))}",
                  " ".join(c[2] for c in chunk), ""]
    out.write_text("\n".join(lines), encoding="utf-8")
    return out
