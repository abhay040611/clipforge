"""Anti-fabrication checks, enforced in code for everything shown to users as the speaker's words.

- A hook/title marked as a quote must match the transcript of its cited sentences (word-level, >= 0.9 of the
  quote's words, in order) - otherwise it is rejected.
- A paraphrased hook must not introduce numbers that aren't in the clip, and most of its content words (>= 50%)
  must come from the clip. It is labelled "paraphrase" so the UI shows it as on-screen text, never as a quote.
- Cited sentence ids must exist and lie inside (or right next to) the clip.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from app.intelligence import lexicon as lx
from app.intelligence.structure import STOP, Structure

_NUM = re.compile(r"\d+(?:[.,]\d+)?")


def _norm(text: str) -> list[str]:
    return lx.tokens(text)


def quote_ok(quote: str, source: str) -> bool:
    q, s = _norm(quote), _norm(source)
    if not q:
        return False
    m = SequenceMatcher(a=q, b=s, autojunk=False)
    matched = sum(bl.size for bl in m.get_matching_blocks())
    return matched / len(q) >= 0.9


def numbers_ok(text: str, clip_text: str) -> bool:
    return set(_NUM.findall(text)) <= set(_NUM.findall(clip_text))


def grounded(text: str, clip_text: str, min_share: float = 0.5) -> bool:
    content = [t for t in _norm(text) if t not in STOP and len(t) > 2]
    if not content:
        return True
    clip = set(_norm(clip_text))
    return sum(1 for t in content if t in clip) / len(content) >= min_share


def check_hook(st: Structure, span: tuple[int, int], hook: dict) -> tuple[bool, str]:
    a, b = span
    clip_text = st.text(a, b)
    ids = [i for i in hook.get("source_sentences", []) if isinstance(i, int)]
    if any(i < a - 1 or i > b + 1 or i >= len(st.sentences) for i in ids):
        return False, "cites sentences outside the clip"
    text = (hook.get("text") or "").strip()
    if not text or len(text) > 160:
        return False, "empty or too long"
    if not numbers_ok(text, clip_text):
        return False, "contains a number the speaker didn't say"
    if hook.get("is_quote"):
        source = " ".join(st.sentences[i].text for i in ids) if ids else clip_text
        if not quote_ok(text, source):
            return False, "quote doesn't match the transcript"
        return True, "verbatim"
    if not grounded(text, clip_text):
        return False, "paraphrase not grounded in what was said"
    return True, "paraphrase"


def check_evidence(st: Structure, span: tuple[int, int], ids) -> list[int]:
    a, b = span
    return sorted({i for i in ids if isinstance(i, int) and a <= i <= b})
