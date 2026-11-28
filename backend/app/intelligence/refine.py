"""Boundary refinement. Applied to every candidate, from the heuristic or from the LLM.

Rules (in order):
0. Cut housekeeping (greetings, plugs, breaks, outros) at either edge.
1. Skip warm-up openers: drop leading sentences that are only filler/warm-up ("So, um.", "Okay so", "हाँ तो").
2. Keep the setup: if the first sentence leans on the previous one (starts with "that/this/it/and/but/because",
   "वो/ये/और") inside the same thought unit, start one sentence earlier (at most 2 times).
3. Don't end on a question: if the clip ends on a question and the next sentence answers it, include the answer.
4. Respect the preset length: trim from the end at sentence boundaries; never below min length if avoidable.
Clips always start at a sentence's first word and end at a sentence's last word, so no word is ever cut.
"""
from __future__ import annotations

from app.intelligence import lexicon as lx
from app.intelligence.structure import Structure

Span = tuple[int, int]


def _is_warmup(text: str) -> bool:
    toks = lx.tokens(text)
    low = text.lower().strip()
    if not toks:
        return True
    content = [t for t in toks if t not in lx.FILLERS and t not in {w for p in lx.WARMUP_STARTS for w in p.split()}]
    return len(content) <= 1 or (len(toks) <= 4 and any(low.startswith(w) for w in lx.WARMUP_STARTS))


def refine(st: Structure, span: Span, min_s: float, max_s: float) -> tuple[Span, list[str]]:
    S = st.sentences
    a, b = span
    notes: list[str] = []
    while a < b and lx.is_housekeeping(S[a].text):
        notes.append(f"cut housekeeping at the start '{S[a].text[:30]}'")
        a += 1
    while b > a and lx.is_housekeeping(S[b].text):
        notes.append(f"cut housekeeping at the end '{S[b].text[:30]}'")
        b -= 1
    while a < b and _is_warmup(S[a].text) and S[b].end - S[a + 1].start >= min_s * 0.8:
        notes.append(f"skipped warm-up '{S[a].text[:30]}'")
        a += 1
    for _ in range(2):
        ft = S[a].toks
        if a > 0 and ft and ft[0] in lx.BACK_REFERENCE_STARTS and S[a].unit == S[a - 1].unit \
                and S[b].end - S[a - 1].start <= max_s:
            a -= 1
            notes.append("included the setup sentence it depends on")
        else:
            break
    answer_fits = b + 1 < len(S) and S[b + 1].end - S[a].start <= max_s * 1.1
    if S[b].text.rstrip().endswith("?") and answer_fits and not lx.is_housekeeping(S[b + 1].text):
        b += 1
        notes.append("included the answer to the closing question")
    while b > a and S[b].end - S[a].start > max_s:
        b -= 1
        notes.append("trimmed to preset length")
    return (a, b), notes


def times(st: Structure, span: Span) -> tuple[float, float]:
    a, b = span
    return st.sentences[a].start, st.sentences[b].end
