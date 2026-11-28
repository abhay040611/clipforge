"""EDL captions + titles -> one .ass subtitle file (rendered by libass inside the ffmpeg pass).

Templates: bold_pop (word-by-word, active word pops), clean_subtitle (sentence lines, soft box), karaoke (line,
words light up as spoken), boxed (opaque box, accent on emphasised words), minimal (small, lowercase).
Emphasised words (EDL `emph`) always get the accent colour. Devanagari text switches to a Devanagari font.
Positions come from the EDL (fractions of the frame), defaulting to the platform safe zone for the aspect.
"""
from __future__ import annotations

import os
from pathlib import Path

from app.editing.styles import SAFE_TITLE_Y
from app.editing.translit import has_devanagari

# ASS colours are &HAABBGGRR
WHITE, BLACK, YELLOW, ACCENT, SOFT = "&H00FFFFFF", "&H00000000", "&H0000E6FF", "&H0055D7FF", "&H80000000"
# Linux images (infra/docker) ship Liberation Sans (Arial's metrics; styles use the Bold flag) instead of Arial
LATIN_BOLD = "Arial Black" if os.name == "nt" else "Liberation Sans"
LATIN = "Arial" if os.name == "nt" else "Liberation Sans"
DEVANAGARI = "Nirmala UI" if os.name == "nt" else "Noto Sans Devanagari"

TEMPLATES = {
    "bold_pop":       {"font": LATIN_BOLD, "size": 0.052, "outline": 0.0075, "box": False, "upper": True},
    "clean_subtitle": {"font": LATIN, "size": 0.036, "outline": 0.0, "box": True, "upper": False},
    "karaoke":        {"font": LATIN_BOLD, "size": 0.042, "outline": 0.006, "box": False, "upper": False},
    "boxed":          {"font": LATIN_BOLD, "size": 0.042, "outline": 0.0, "box": True, "upper": True},
    "minimal":        {"font": LATIN, "size": 0.034, "outline": 0.003, "box": False, "upper": False},
}


def _ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _esc(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def _cards(words: list[dict], per: int) -> list[list[dict]]:
    """Group words into on-screen cards: at most `per` words, break at sentence ends and pauses."""
    cards, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        end_sent = w["text"].rstrip().endswith((".", "?", "!", "।"))
        gap = (nxt["t"] - (w["t"] + w["d"])) if nxt else 1.0
        if len(cur) >= per or end_sent or gap > 0.6 or nxt is None:
            cards.append(cur)
            cur = []
    return cards


def _srt_ts(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_srt(edl: dict, out: Path, per_line: int = 7) -> int:
    """Caption sidecar (.srt) from the same EDL words the burned-in captions use. Returns the cue count."""
    cap = edl.get("captions") or {}
    words = cap.get("words") or [] if cap.get("enabled", True) else []
    cues = _cards(words, per_line) if words else []
    lines = []
    for i, card in enumerate(cues, 1):
        lines += [str(i), f"{_srt_ts(card[0]['t'])} --> {_srt_ts(card[-1]['t'] + card[-1]['d'])}",
                  " ".join(w["text"] for w in card), ""]
    out.write_text("\n".join(lines), encoding="utf-8")
    return len(cues)


def build_ass(edl: dict, size: tuple[int, int], out: Path) -> int:
    """Write the .ass file. Returns the number of dialogue events."""
    W, H = size
    cap = edl.get("captions") or {}
    tpl = TEMPLATES.get(cap.get("template", "bold_pop"), TEMPLATES["bold_pop"])
    words = cap.get("words") or []
    deva = any(has_devanagari(w["text"]) for w in words)
    font = cap.get("font") or (DEVANAGARI if deva else tpl["font"])
    fs = int(cap.get("font_size") or tpl["size"] * H)
    outline = max(0, int(tpl["outline"] * H))
    y = float((cap.get("position") or {}).get("y", 0.7))
    x = float((cap.get("position") or {}).get("x", 0.5))
    margin_v = int(H * (1 - y))
    border_style = 3 if tpl["box"] else 1
    back = SOFT if tpl["box"] else BLACK
    title_font = DEVANAGARI if any(has_devanagari(t["text"]) for t in edl.get("titles", [])) else LATIN_BOLD
    head = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 0",
        "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        f"Style: Cap,{font},{fs},{WHITE},{YELLOW},{BLACK},{back},1,0,0,0,100,100,0,0,{border_style},"
        f"{outline if not tpl['box'] else 18},0,2,{int(W * 0.08)},{int(W * 0.08)},{margin_v},1",
        f"Style: Title,{title_font},{int(H * 0.040)},{WHITE},{WHITE},{BLACK},&H99000000,1,0,0,0,100,100,0,0,3,24,0,8,"
        f"{int(W * 0.07)},{int(W * 0.07)},{int(H * 0.08)},1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    events = []
    pos = f"\\an2\\pos({int(W * x)},{int(H * y)})"

    def word_txt(w, active=False):
        t = _esc(w["text"])
        if tpl["upper"] and not deva:
            t = t.upper()
        if active and cap.get("template") in ("bold_pop", None):
            return "{\\c" + YELLOW + "\\fscx112\\fscy112}" + t + "{\\r}"
        if w.get("emph"):
            return "{\\c" + ACCENT + "}" + t + "{\\r}"
        return t

    if cap.get("enabled", True) and words:
        per = int(cap.get("words_per_card") or 3)
        template = cap.get("template", "bold_pop")
        for card in _cards(words, per):
            c0, c1 = card[0]["t"], card[-1]["t"] + card[-1]["d"]
            if template == "bold_pop":
                for i, w in enumerate(card):  # one event per word: the card with that word active
                    s = w["t"] if i else c0
                    e = card[i + 1]["t"] if i + 1 < len(card) else c1
                    text = " ".join(word_txt(x, x is w) for x in card)
                    events.append(f"Dialogue: 0,{_ts(s)},{_ts(e)},Cap,,0,0,0,,{{{pos}}}{text}")
            elif template == "karaoke":
                parts = []
                for i, w in enumerate(card):
                    nxt = card[i + 1]["t"] if i + 1 < len(card) else c1
                    parts.append("{\\kf" + str(max(1, int((nxt - w["t"]) * 100))) + "}" + word_txt(w))
                events.append(f"Dialogue: 0,{_ts(c0)},{_ts(c1)},Cap,,0,0,0,,{{{pos}}}" + " ".join(parts))
            else:
                text = " ".join(word_txt(w) for w in card)
                if template == "minimal" and not deva:
                    text = text.lower()
                events.append(f"Dialogue: 0,{_ts(c0)},{_ts(c1)},Cap,,0,0,0,,{{{pos}}}{text}")
    ty = None
    for t in edl.get("titles", []):
        ty = ty or int(H * SAFE_TITLE_Y.get(edl.get("aspect", "9:16"), 0.12))
        events.append(f"Dialogue: 1,{_ts(t['t'])},{_ts(t['t'] + t['d'])},Title,,0,0,0,,"
                      f"{{\\an8\\pos({W // 2},{ty})\\fad(200,250)}}{_esc(t['text'])}")
    out.write_text("\n".join(head + events) + "\n", encoding="utf-8")
    return len(events)
