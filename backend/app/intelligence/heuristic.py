"""Deterministic moment candidates and the 10-dimension scorer (method = "heuristic").

Every dimension score is built from named signals, and its rationale lists them, so a user can see why a clip
scored what it did. These are editorial estimates for ranking, NOT predictions of views or virality.
"""
from __future__ import annotations

from app.intelligence import lexicon as lx
from app.intelligence.presets import DIMENSIONS
from app.intelligence.structure import Sentence, Structure

Span = tuple[int, int]  # inclusive sentence indices


def _clip(v: float) -> float:
    return round(max(0.0, min(10.0, v)), 1)


def _dim(score: float, reasons: list[str], evidence: list[int]) -> dict:
    return {"score": _clip(score), "rationale": "; ".join(reasons) if reasons else "no strong signal",
            "evidence": sorted(set(evidence))[:6]}


# ------------------------------------------------------------------ candidate windows
def candidate_spans(st: Structure, min_s: float, max_s: float, ends_need_pause: float = 0.35) -> list[Span]:
    """Every window that starts at a sentence start and ends at a sentence end, within the duration bounds.
    Starts are restricted to thought-unit starts or sentences that open strongly (question, contrast, claim),
    ends to sentences followed by a pause or a unit end - so no candidate begins or ends mid-thought."""
    S = st.sentences
    house = [lx.is_housekeeping(s.text) for s in S]
    good_start = [(s.idx in st.unit_starts or _opens_strong(s)) and not house[s.idx] for s in S]
    good_end = [s.pause_after >= ends_need_pause or (s.idx + 1) in st.unit_starts or s.idx == len(S) - 1
                for s in S]
    spans = []
    for a, s in enumerate(S):
        if not good_start[a]:
            continue
        for b in range(a, len(S)):
            dur = S[b].end - s.start
            if dur > max_s or house[b]:  # never run into housekeeping (breaks, plugs, outros)
                break
            if dur >= min_s and good_end[b] and not _bad_end(S[b]):
                spans.append((a, b))
    return spans


def _opens_strong(s: Sentence) -> bool:
    low, toks = s.text.lower(), s.toks
    return (s.text.rstrip().endswith("?") or bool(lx.has_word(toks[:4], lx.CONTRAST | lx.STRONG_CLAIM))
            or bool(lx.has_phrase(low[:60], lx.OPINION)))


def _bad_end(s: Sentence) -> bool:
    toks = s.toks
    return bool(toks) and toks[-1] in lx.TRAILING_BAD_ENDS and not s.text.rstrip().endswith((".", "!", "?", "।"))


# ------------------------------------------------------------------ scoring
def score_span(st: Structure, span: Span) -> dict:
    a, b = span
    S = st.sentences[a:b + 1]
    text = " ".join(s.text for s in S)
    low = text.lower()
    toks = lx.tokens(text)
    first, last = S[0], S[-1]
    ft, fl = first.toks, first.text.lower()
    dur = max(0.1, last.end - first.start)
    n_words = len(toks) or 1
    third = max(1, len(S) // 3)
    out: dict[str, dict] = {}

    # hook strength: how the first sentence opens
    r, sc, ev = [], 4.0, [first.idx]
    if first.text.rstrip().endswith("?"):
        sc += 2.0; r.append("opens with a question")
    if c := lx.has_word(ft[:6], lx.STRONG_CLAIM):
        sc += 2.0; r.append(f"strong claim word ({', '.join(c[:2])})")
    if c := lx.has_word(ft[:6], lx.CONTRAST):
        sc += 1.0; r.append(f"contrast ({c[0]})")
    if lx.has_phrase(fl[:60], lx.OPINION):
        sc += 1.5; r.append("states an opinion up front")
    if "you" in ft[:8] or "aap" in ft[:8] or "tum" in ft[:8]:
        sc += 0.8; r.append("speaks to the viewer")
    if lx.has_number(first.text):
        sc += 0.8; r.append("concrete number")
    if any(fl.startswith(w) for w in lx.WARMUP_STARTS):
        sc -= 2.5; r.append("starts with a warm-up word")
    if len(ft) > 28:
        sc -= 1.0; r.append("long first sentence")
    out["hook_strength"] = _dim(sc, r, ev)

    # curiosity: open loop early, resolved later
    r, sc, ev = [], 3.0, []
    early = S[:third]
    qs = [s for s in early if s.text.rstrip().endswith("?")]
    if qs:
        sc += 2.5; r.append("asks a question early"); ev += [s.idx for s in qs]
        if any(not s.text.rstrip().endswith("?") for s in S[third:]):
            sc += 1.5; r.append("then answers it")
    if c := lx.has_word(lx.tokens(" ".join(s.text for s in early)), lx.CURIOSITY):
        sc += 1.5; r.append(f"curiosity cue ({', '.join(c[:2])})"); ev.append(first.idx)
    if lx.has_phrase(low, ("turns out", "what happened", "pata chala", "पता चला")):
        sc += 1.0; r.append("reveal phrase")
    out["curiosity"] = _dim(sc, r, ev)

    # emotional intensity
    r, ev = [], []
    emo = [s for s in S if lx.has_word(s.toks, lx.EMOTION)]
    excl = sum(s.text.count("!") for s in S)
    inten = sum(1 for t in toks if t in lx.INTENSIFIERS)
    sc = 2.5 + min(4.0, 1.3 * len(emo)) + min(1.5, 0.5 * excl) + min(1.5, inten * 6 / n_words * 10)
    if emo:
        r.append(f"{len(emo)} emotional sentence(s)"); ev += [s.idx for s in emo]
    if excl:
        r.append(f"{excl} exclamation(s)")
    if inten:
        r.append("intensifiers")
    if lx.has_word(toks, lx.HUMOR):
        sc += 1.5; r.append("humour cue")
    out["emotional_intensity"] = _dim(sc, r, ev)

    # information value
    r, ev = [], []
    nums = [s for s in S if lx.has_number(s.text)]
    steps = lx.has_phrase(low, lx.STEPS)
    rare = [t for t in toks if st.idf.get(t, 0) > 2.5 and len(t) > 4]
    sc = 2.5 + min(2.5, 0.8 * len(nums)) + min(2.0, len(steps)) + min(3.0, 30 * len(rare) / n_words)
    if nums:
        r.append(f"{len(nums)} sentence(s) with numbers"); ev += [s.idx for s in nums]
    if steps:
        r.append(f"explains steps ({steps[0]})")
    if rare:
        r.append(f"specific terms ({', '.join(sorted(set(rare))[:3])})")
    out["information_value"] = _dim(sc, r, ev)

    # storytelling
    r, ev = [], []
    story = [s for s in S if lx.has_phrase(s.text.lower(), lx.STORY)]
    past = sum(1 for t in toks if t in {"was", "were", "had", "did", "went", "said", "told", "tha", "thi", "था", "थी"})
    sc = 2.0 + min(4.0, 1.5 * len(story)) + min(2.5, 25 * past / n_words)
    if story:
        r.append("narrative markers"); ev += [s.idx for s in story]
    if past:
        r.append("past-tense narration")
    if story and lx.has_phrase(last.text.lower(), lx.CONCLUSION):
        sc += 1.5; r.append("story resolves")
    out["storytelling"] = _dim(sc, r, ev)

    # context completeness
    r, sc, ev = [], 7.0, [first.idx, last.idx]
    if first.idx in st.unit_starts:
        sc += 1.5; r.append("starts at the beginning of a thought")
    else:
        sc -= 1.5; r.append("starts inside a thought")
    if ft and ft[0] in lx.BACK_REFERENCE_STARTS:
        sc -= 2.5; r.append(f"first word '{ft[0]}' may refer to something earlier")
    if (last.idx + 1) in st.unit_starts or last.idx == len(st.sentences) - 1:
        sc += 1.0; r.append("ends where the thought ends")
    if last.text.rstrip().endswith("?"):
        sc -= 2.0; r.append("ends on an unanswered question")
    if len({s.topic for s in S}) > 1:
        sc -= 1.0; r.append("crosses a topic change")
    extra_units = len({s.unit for s in S}) - 1
    if extra_units > 0:
        sc -= 1.2 * extra_units; r.append(f"spans {extra_units + 1} separate thoughts")
    if any(lx.is_housekeeping(s.text) for s in S):
        sc -= 4.0; r.append("contains housekeeping (intro/plug/break/outro)")
    out["context_completeness"] = _dim(sc, r, ev)

    # retention: pacing and dead air
    r, ev = [], []
    wps = n_words / dur
    inner_pauses = sum(max(0.0, s.pause_before - 0.6) for s in S[1:])
    fill = sum(1 for t in toks if t in lx.FILLERS) / n_words
    sc = 7.0
    if 2.0 <= wps <= 3.6:
        sc += 1.5; r.append(f"good pace ({wps:.1f} words/s)")
    else:
        sc -= 1.5; r.append(f"pace {wps:.1f} words/s")
    if inner_pauses > 2.5:
        sc -= min(3.0, inner_pauses / 2); r.append(f"{inner_pauses:.1f}s of pauses inside")
    if fill > 0.03:
        sc -= min(2.5, fill * 40); r.append(f"filler words {fill:.0%}")
    out["retention"] = _dim(sc, r, ev)

    # shareability: quotable lines, opinions
    r, ev = [], []
    quotable = [s for s in S if 5 <= len(s.toks) <= 16 and s.text.rstrip().endswith((".", "!"))
                and (lx.has_word(s.toks, lx.STRONG_CLAIM) or lx.has_phrase(s.text.lower(), lx.OPINION))]
    sc = 3.0 + min(4.0, 2.0 * len(quotable))
    if quotable:
        r.append("quotable line"); ev += [s.idx for s in quotable]
    if lx.has_phrase(low, lx.OPINION):
        sc += 1.5; r.append("clear point of view")
    if lx.has_word(toks, lx.HUMOR):
        sc += 1.0; r.append("humour")
    out["shareability"] = _dim(sc, r, ev)

    # replay: twist / punchline near the end
    r, ev = [], [last.idx]
    tail = " ".join(s.text for s in S[-2:]).lower()
    sc = 3.0
    if lx.has_word(lx.tokens(tail), lx.CONTRAST):
        sc += 2.0; r.append("twist near the end")
    if lx.has_word(lx.tokens(tail), lx.HUMOR) or "!" in tail:
        sc += 1.5; r.append("punchline energy")
    if dur <= 35:
        sc += 1.5; r.append("short enough to rewatch")
    out["replay"] = _dim(sc, r, ev)

    # ending strength
    r, sc, ev = [], 4.0, [last.idx]
    ll = last.text.lower()
    if lx.has_phrase(ll, lx.CONCLUSION):
        sc += 3.0; r.append("conclusive ending")
    if last.text.rstrip().endswith((".", "!", "।")):
        sc += 1.0; r.append("ends on a full sentence")
    if last.pause_after >= 0.8:
        sc += 1.0; r.append("natural pause after")
    if last.text.rstrip().endswith("?"):
        sc -= 2.0; r.append("ends on a question")
    if lx.has_word(last.toks, lx.STRONG_CLAIM):
        sc += 1.0; r.append("ends on a strong line")
    out["ending_strength"] = _dim(sc, r, ev)

    assert set(out) == set(DIMENSIONS)
    return out


def category(st: Structure, span: Span, scores: dict) -> str:
    a, b = span
    S = st.sentences[a:b + 1]
    low = " ".join(s.text for s in S).lower()
    if lx.has_word(lx.tokens(low), lx.HUMOR):
        return "funny"
    if any(s.text.rstrip().endswith("?") for s in S[:2]) and scores["curiosity"]["score"] >= 6:
        return "qa_payoff"
    if scores["storytelling"]["score"] >= 6.5:
        return "emotional_story" if scores["emotional_intensity"]["score"] >= 5 else "unexpected_conclusion"
    if lx.has_phrase(low, lx.OPINION):
        return "strong_opinion"
    if scores["information_value"]["score"] >= 6.5:
        return "educational_insight"
    if lx.has_word(lx.tokens(low), lx.STRONG_CLAIM):
        return "powerful_statement"
    return "surprising_statement" if scores["hook_strength"]["score"] >= 6 else "educational_insight"
