"""Hooks (heuristic) and diverse final selection (MMR over clip vocabulary)."""
from __future__ import annotations

import math
from collections import Counter

from app.intelligence import lexicon as lx
from app.intelligence.structure import STOP, Structure, _cos

STYLES = ("curiosity", "bold_statement", "question", "revelation", "contrarian")


def heuristic_hooks(st: Structure, span: tuple[int, int]) -> list[dict]:
    """Hooks built only from the speaker's own sentences (verbatim quotes), so nothing is invented.
    Each style uses the sentence that best fits it; styles with no fitting sentence are skipped."""
    a, b = span
    S = st.sentences[a:b + 1]
    picks: dict[str, tuple[float, int]] = {}

    def offer(style, score, s):
        if 4 <= len(s.toks) <= 22 and score > picks.get(style, (0, -1))[0]:
            picks[style] = (score, s.idx)

    for pos, s in enumerate(S):
        low, toks = s.text.lower(), s.toks
        early = 1.0 if pos < max(2, len(S) // 3) else 0.6
        if s.text.rstrip().endswith("?"):
            offer("question", 5 * early, s)
        if lx.has_word(toks, lx.STRONG_CLAIM) and s.text.rstrip().endswith((".", "!", "।")):
            offer("bold_statement", 4 + len(lx.has_word(toks, lx.STRONG_CLAIM)), s)
        if lx.has_word(toks, lx.CURIOSITY) or lx.has_phrase(low, ("turns out", "what happened")):
            offer("curiosity", 4 * early, s)
        if lx.has_phrase(low, ("turns out", "realized", "discovered", "the truth is", "pata chala", "पता चला")) \
                or (lx.has_number(s.text) and pos >= len(S) // 3):
            offer("revelation", 4, s)
        if lx.has_word(toks[:5], lx.CONTRAST) or lx.has_phrase(low, ("most people", "everyone thinks", "nobody")):
            offer("contrarian", 4, s)
    return [{"style": st_, "text": st.sentences[i].text.strip(), "is_quote": True, "source_sentences": [i]}
            for st_, (_, i) in sorted(picks.items(), key=lambda kv: -kv[1][0])][:5]


def _bag(st: Structure, span) -> Counter:
    a, b = span
    c = Counter()
    for s in st.sentences[a:b + 1]:
        c.update(t for t in s.toks if t not in STOP and len(t) > 2)
    return Counter({k: v * st.idf.get(k, 1.0) for k, v in c.items()})


def overlap(a: tuple[int, int], b: tuple[int, int]) -> float:
    inter = max(0, min(a[1], b[1]) - max(a[0], b[0]) + 1)
    return inter / max(1, min(a[1] - a[0] + 1, b[1] - b[0] + 1))


def diverse(st: Structure, cands: list[dict], k: int, lam: float = 0.7) -> list[dict]:
    """Maximal marginal relevance: score minus similarity to what's already picked. Overlapping spans and
    repeats of the same topic are penalised, so k clips cover k different moments where the video allows."""
    if not cands:
        return []
    top = max(c["total_score"] for c in cands) or 1.0
    bags = {id(c): _bag(st, c["span"]) for c in cands}
    chosen: list[dict] = []
    pool = sorted(cands, key=lambda c: -c["total_score"])
    while pool and len(chosen) < k:
        best, best_v = None, -math.inf
        for c in pool:
            if any(overlap(c["span"], p["span"]) > 0.3 for p in chosen):
                continue
            sim = max((_cos(bags[id(c)], bags[id(p)]) for p in chosen), default=0.0)
            same_topic = any(st.sentences[c["span"][0]].topic == st.sentences[p["span"][0]].topic for p in chosen)
            v = lam * c["total_score"] / top - (1 - lam) * (sim + (0.3 if same_topic else 0.0))
            if v > best_v:
                best, best_v = c, v
        if best is None:
            break
        chosen.append(best)
        pool.remove(best)
    return chosen
