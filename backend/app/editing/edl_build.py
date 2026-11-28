"""Automatic editing: a clip candidate + its preset -> an EDL (the document the editor and renderer share).

Decisions made here, all visible and editable in the EDL:
- segments: silence/filler cuts inside the clip window (engine cut rules, preset pause threshold)
- captions: word-level, on the edited timeline; emphasis on strong claims, numbers and emotional words;
  language mode "hinglish_latin" transliterates Devanagari; position inside the platform safe zone
- framing: face-tracked crop windows (app.editing.faces) or a blurred-fill fallback
- effects: a few punch-ins on emphasised moments, spaced by the preset's interval
- titles: optional title card using the verified title (never an unverified quote)
- audio: voice enhancement / denoise flags, loudness target, optional user music with ducking
- broll: only user-supplied, licensed assets are placed; suggestions are returned separately, not invented footage
"""
from __future__ import annotations

from app.editing import styles
from app.editing.translit import to_hinglish
from app.intelligence import lexicon as lx
from app.intelligence import presets as ipresets
from app.pipeline import engine_adapter as ea
from app.schemas.edl import EDL

SUPPORTED_LANGUAGE_MODES = ("source", "hinglish_latin")


def _remap(t: float, segments: list[dict]) -> float | None:
    off = 0.0
    for s in segments:
        if t < s["src_in"]:
            return None
        if t <= s["src_out"]:
            return off + t - s["src_in"]
        off += s["src_out"] - s["src_in"]
    return None


def caption_words(words: list[dict], segments: list[dict], remove_fillers: bool, language_mode: str) -> list[dict]:
    out = []
    fillers = {f.lower() for f in lx.FILLERS} | {"um", "uh", "umm", "uhh"}
    for w in words:
        token = "".join(ch for ch in w["word"].lower() if ch.isalnum() or "ऀ" <= ch <= "ॿ")
        if remove_fillers and token in {"um", "umm", "uh", "uhh", "er", "erm", "hmm"}:
            continue
        mid = _remap((w["start"] + w["end"]) / 2, segments)
        if mid is None:
            continue
        s = _remap(w["start"], segments)
        e = _remap(w["end"], segments)
        s = mid - 0.08 if s is None else s
        e = mid + 0.08 if e is None else e
        text = w["word"].strip()
        if language_mode == "hinglish_latin":
            text = to_hinglish(text)
        toks = lx.tokens(w["word"])
        emph = bool(lx.has_word(toks, lx.STRONG_CLAIM | lx.EMOTION)) or lx.has_number(w["word"])
        if text:
            out.append({"t": round(max(0.0, s), 3), "d": round(max(0.05, e - s), 3), "text": text[:64],
                        "emph": emph and token not in fillers})
    out.sort(key=lambda x: x["t"])
    for a, b in zip(out, out[1:]):  # no overlaps (libass would stack them)
        if a["t"] + a["d"] > b["t"]:
            a["d"] = round(max(0.05, b["t"] - a["t"]), 3)
    return out


def punch_ins(words: list[dict], every: float, scale: float, total: float) -> list[dict]:
    if every <= 0 or scale <= 1.0:
        return []
    out, last = [], -every
    for w in words:
        if w["emph"] and w["t"] - last >= every and 0.8 <= w["t"] <= total - 1.5:
            out.append({"t": round(max(0.0, w["t"] - 0.1), 3), "d": 1.2, "type": "punch_in", "scale": scale})
            last = w["t"]
    return out


def build(*, words: list[dict], silences: list, start: float, end: float, preset: str, aspect: str,
          source: dict, title: str | None, framing: list[dict] | None = None, caption_template: str | None = None,
          language_mode: str = "source", captions: bool = True, music: dict | None = None,
          broll: list[dict] | None = None) -> tuple[dict, dict]:
    """Returns (edl, notes). `source` = {asset_id, fps, duration_s}."""
    if language_mode not in SUPPORTED_LANGUAGE_MODES:
        raise ValueError(f"language mode {language_mode!r} needs translation, which isn't available yet; "
                         f"use one of {SUPPORTED_LANGUAGE_MODES}")
    st = styles.get(preset)
    ip = ipresets.get(preset)
    eng = ea.load_preset("reels", None)
    eng["silence_cut"]["min_silence"] = st["min_pause"]
    eng["remove_fillers"] = st["remove_fillers"]
    eng["max_duration"] = ip["max_s"] + 5
    eng["fps"] = 30
    sil = [s for s in silences if s[1] - s[0] >= st["min_pause"]]
    keeps = ea.plan_clip(sil, words, (start, end), eng)
    segments = [{"src_in": round(a, 4), "src_out": round(b, 4)} for a, b in keeps]
    total = sum(s["src_out"] - s["src_in"] for s in segments)
    cw = caption_words([w for w in words if start - 1 <= w["start"] <= end + 1], segments, st["remove_fillers"],
                       language_mode)
    titles = []
    if st["title_card"] and title:
        t_text = to_hinglish(title) if language_mode == "hinglish_latin" else title
        titles.append({"t": 0.0, "d": min(st["title_s"], max(1.0, total - 0.5)), "text": t_text[:200],
                       "style": "card"})
    edl = {
        "aspect": aspect, "preset": preset, "source": source, "segments": segments,
        "captions": {"enabled": captions, "template": caption_template or st["caption_template"],
                     "position": {"x": 0.5, "y": styles.SAFE_CAPTION_Y[aspect]}, "language_mode": language_mode,
                     "words_per_card": st["words_per_card"], "words": cw},
        "framing": framing or [{"t": 0.0, "mode": "blur"}],
        "broll": broll or [],
        "audio": {"enhance": st["enhance"], "denoise": st["denoise"], "target_lufs": st["target_lufs"],
                  "true_peak_db": -1.0,
                  **({"music": {**music, "gain_db": music.get("gain_db", st["music_gain_db"])}} if music else {})},
        "titles": titles,
        "effects": punch_ins(cw, st["punch_every_s"], st["punch_scale"], total),
    }
    EDL.model_validate(edl)  # never hand the renderer an invalid document
    notes = {"output_duration_s": round(total, 2), "cuts": len(segments) - 1,
             "removed_s": round((end - start) - total, 2), "punch_ins": len(edl["effects"]),
             "caption_words": len(cw), "broll_suggestions": broll_suggestions(cw)}
    return edl, notes


def broll_suggestions(words: list[dict], limit: int = 4) -> list[dict]:
    """Moments that could use visual support, with a search phrase built from the speaker's own words.
    Suggestions only: footage is placed when the user supplies a licensed asset."""
    out, last = [], -6.0
    for i, w in enumerate(words):
        tok = w["text"].strip(".,!?").lower()
        if len(tok) > 5 and tok not in lx.FILLERS and (w["emph"] or lx.has_number(w["text"])) and w["t"] - last > 6:
            phrase = " ".join(x["text"].strip(".,!?") for x in words[max(0, i - 1):i + 2])
            out.append({"t": w["t"], "d": 2.5, "query": phrase[:60]})
            last = w["t"]
        if len(out) >= limit:
            break
    return out
