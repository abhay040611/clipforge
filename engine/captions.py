"""Generate styled .ass captions (burned in by ffmpeg) on the edited timeline."""
from __future__ import annotations

import re
from pathlib import Path

from .cut import Range, remap

HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{styles}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

# ASS colours are &HAABBGGRR
WHITE, YELLOW, BLACK = "&H00FFFFFF", "&H0000E5FF", "&H00000000"


def _styles(style: str, w: int, h: int) -> str:
    if style == "reels":
        size = int(h * 0.045)
        return (f"Style: Main,Arial Black,{size},{WHITE},{WHITE},{BLACK},&H80000000,"
                f"-1,0,0,0,100,100,0,0,1,{max(4, size // 12)},2,2,60,60,{int(h * 0.28)},1")
    size = int(h * 0.05)
    return (f"Style: Main,Arial,{size},{WHITE},{WHITE},{BLACK},&H80000000,"
            f"-1,0,0,0,100,100,0,0,1,{max(2, size // 18)},1,2,80,80,{int(h * 0.06)},1")


def _ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _clean(text: str) -> str:
    return text.replace("{", "(").replace("}", ")").replace("\n", " ").strip()


def _timeline_words(words: list[dict], keeps: list[Range], fillers: set[str]) -> list[dict]:
    out = []
    for w in words:
        if re.sub(r"[^\w]", "", w["word"].lower()) in fillers:
            continue
        if remap((w["start"] + w["end"]) / 2, keeps) is None:  # word was cut out
            continue
        s = remap(w["start"], keeps)
        e = remap(w["end"], keeps)
        if s is None and e is None:
            continue
        s = e - 0.15 if s is None else s
        e = s + 0.15 if e is None else e
        out.append({"start": s, "end": max(e, s + 0.05), "word": _clean(w["word"])})
    return out


def build_ass(words: list[dict], keeps: list[Range], preset: dict, out: Path) -> int:
    """Writes the .ass file and returns the number of caption events."""
    cfg = preset["captions"]
    w, h, style = preset["width"], preset["height"], cfg.get("style", "bottom")
    n = max(1, int(cfg.get("words_per_chunk", 3)))
    fillers = {f.lower() for f in preset.get("fillers", [])} if preset.get("remove_fillers") else set()
    tw = _timeline_words(words, keeps, fillers)
    chunks = [tw[i:i + n] for i in range(0, len(tw), n)]

    events = []
    for ci, chunk in enumerate(chunks):
        if not chunk:
            continue
        # never let a chunk overlap the next one (libass would stack them)
        limit = chunks[ci + 1][0]["start"] if ci + 1 < len(chunks) else float("inf")
        if style == "reels":
            # one event per word: whole chunk visible, active word highlighted & popped
            for i, word in enumerate(chunk):
                end = chunk[i + 1]["start"] if i + 1 < len(chunk) else min(word["end"] + 0.1, limit)
                parts = []
                for j, other in enumerate(chunk):
                    txt = other["word"].upper()
                    if j == i:
                        parts.append(f"{{\\c{YELLOW}\\fscx112\\fscy112}}{txt}{{\\c{WHITE}\\fscx100\\fscy100}}")
                    else:
                        parts.append(txt)
                events.append((word["start"], end, " ".join(parts)))
        else:
            events.append((chunk[0]["start"], min(chunk[-1]["end"] + 0.15, limit),
                           " ".join(x["word"] for x in chunk)))

    lines = [HEADER.format(w=w, h=h, styles=_styles(style, w, h))]
    for s, e, txt in events:
        lines.append(f"Dialogue: 0,{_ts(s)},{_ts(e)},Main,,0,0,0,,{txt}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(events)
