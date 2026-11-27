"""Transcript structure: words -> sentences -> thought units -> topic segments.

- Sentences: split on sentence punctuation (. ? ! । ॥) or a pause >= 0.7 s, capped at 40 words.
- Thought units: consecutive sentences belonging to one idea; a new unit starts after a pause >= 1.2 s, on a
  discourse-shift phrase ("anyway", "let's talk about", "अब बात"), or when a unit passes 75 s.
- Topics: TextTiling-style lexical cohesion between sliding windows of sentences; a boundary where cohesion has a
  clear local dip. Pure Python, language-agnostic (works on Devanagari tokens too).
No speaker diarization yet: `speaker` is None everywhere (Phase 6).
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field

from app.intelligence import lexicon as lx

END_PUNCT = (".", "?", "!", "।", "॥", "…")
STOP = {"the", "a", "an", "and", "or", "but", "to", "of", "in", "on", "for", "is", "are", "was", "were", "it",
        "that", "this", "i", "you", "we", "they", "he", "she", "be", "so", "with", "as", "at", "my", "your", "me",
        "do", "not", "have", "has", "had", "just", "like", "what", "if", "there", "about", "can", "will", "all",
        "hai", "hain", "ka", "ki", "ke", "ko", "se", "main", "mein", "tha", "thi", "ye", "yeh", "woh", "wo", "aur",
        "है", "हैं", "का", "की", "के", "को", "से", "में", "था", "थी", "और", "ये", "वो", "तो", "भी", "ही"}


@dataclass
class Sentence:
    idx: int
    start: float
    end: float
    text: str
    words: list[dict]
    pause_before: float = 0.0
    pause_after: float = 0.0
    unit: int = 0
    topic: int = 0
    speaker: str | None = None

    @property
    def toks(self) -> list[str]:
        return lx.tokens(self.text)

    @property
    def duration(self) -> float:
        return self.end - self.start


@dataclass
class Structure:
    sentences: list[Sentence]
    unit_starts: set[int] = field(default_factory=set)   # sentence idx that begin a thought unit
    topic_starts: set[int] = field(default_factory=set)
    idf: dict[str, float] = field(default_factory=dict)

    def text(self, a: int, b: int) -> str:
        return " ".join(s.text for s in self.sentences[a:b + 1])


def sentences_from_words(words: list[dict], pause_split: float = 0.7, max_words: int = 40) -> list[Sentence]:
    out: list[Sentence] = []
    cur: list[dict] = []

    def flush():
        if cur:
            out.append(Sentence(idx=len(out), start=cur[0]["start"], end=cur[-1]["end"],
                                text=" ".join(w["word"] for w in cur).strip(), words=list(cur)))
            cur.clear()

    for i, w in enumerate(words):
        if cur and w["start"] - cur[-1]["end"] >= pause_split:
            flush()
        cur.append(w)
        if w["word"].rstrip('"\')').endswith(END_PUNCT) or len(cur) >= max_words:
            flush()
    flush()
    for a, b in zip(out, out[1:]):
        gap = max(0.0, b.start - a.end)
        a.pause_after, b.pause_before = gap, gap
    if out:
        out[0].pause_before = out[0].start
        out[-1].pause_after = 2.0
    return out


def _thought_units(sents: list[Sentence], pause_unit: float = 1.2, max_unit_s: float = 75.0) -> set[int]:
    starts, unit, unit_start_t = {0} if sents else set(), 0, sents[0].start if sents else 0.0
    for s in sents[1:]:
        low = s.text.lower()
        shift = any(low.startswith(p) or f" {p}" in low[:40] for p in lx.DISCOURSE_SHIFT)
        if s.pause_before >= pause_unit or shift or s.end - unit_start_t > max_unit_s:
            unit += 1
            starts.add(s.idx)
            unit_start_t = s.start
        s.unit = unit
    return starts


def _content(toks: list[str]) -> list[str]:
    return [t for t in toks if t not in STOP and len(t) > 2 and not t.isdigit()]


def _cos(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def _topics(sents: list[Sentence], window: int = 6, min_gap: int = 8) -> set[int]:
    """TextTiling: cohesion between the `window` sentences before and after each gap; boundaries at deep valleys."""
    n = len(sents)
    if n < 2 * window + 2:
        return {0} if sents else set()
    bags = [Counter(_content(s.toks)) for s in sents]
    gaps = []
    for g in range(window, n - window + 1):
        left, right = Counter(), Counter()
        for b in bags[g - window:g]:
            left.update(b)
        for b in bags[g:g + window]:
            right.update(b)
        gaps.append((g, _cos(left, right)))
    vals = [v for _, v in gaps]
    depth = []
    for i, (g, v) in enumerate(gaps):
        lpeak = max(vals[max(0, i - window):i + 1])
        rpeak = max(vals[i:i + window + 1])
        depth.append((g, (lpeak - v) + (rpeak - v)))
    ds = [d for _, d in depth]
    mean = sum(ds) / len(ds)
    sd = math.sqrt(sum((d - mean) ** 2 for d in ds) / len(ds)) or 1e-9
    cut = mean + 0.5 * sd
    starts = {0}
    last = 0
    for g, d in sorted(depth, key=lambda x: -x[1]):
        if d > cut and d > 0.15 and all(abs(g - s) >= min_gap for s in starts):
            starts.add(g)
            last = max(last, g)
    return starts


def build(words: list[dict]) -> Structure:
    sents = sentences_from_words([w for w in words if w.get("word")])
    st = Structure(sentences=sents)
    st.unit_starts = _thought_units(sents)
    st.topic_starts = _topics(sents)
    topic = 0
    for s in sents:
        if s.idx in st.topic_starts and s.idx:
            topic += 1
        s.topic = topic
    df = Counter()
    for s in sents:
        df.update(set(_content(s.toks)))
    n = max(1, len(sents))
    st.idf = {t: math.log((n + 1) / (c + 1)) + 1 for t, c in df.items()}
    return st


def words_from_transcript(transcript: dict) -> list[dict]:
    return [w for seg in transcript.get("segments", []) for w in seg.get("words", []) if w.get("word")]
