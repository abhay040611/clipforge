"""Moment detection orchestrator: structure -> candidates (LLM or heuristic) -> refine -> verify -> score -> diverse
selection. Both paths go through the same refinement and verification, and every result says which method made it.
"""
from __future__ import annotations

from app.intelligence import heuristic, presets, refine, select, verify
from app.intelligence.llm import MOMENTS_SCHEMA, SYSTEM, LLMError, Provider, Usage, user_prompt
from app.intelligence.structure import Structure, build, words_from_transcript

MAX_SENTENCES_PER_CALL = 1500
MAX_SPANS = 6000


def _finish(st: Structure, c: dict, preset: dict) -> dict:
    a, b = c["span"]
    start, end = refine.times(st, c["span"])
    return {"start": round(start, 3), "end": round(end, 3), "start_sentence": a, "end_sentence": b,
            "duration_s": round(end - start, 2), "category": c["category"], "title": c["title"],
            "title_is_quote": c.get("title_is_quote", True), "why": c.get("why"), "scores": c["scores"],
            "total_score": c["total_score"], "method": c["method"], "hooks": c["hooks"],
            "rejected_hooks": c.get("rejected_hooks", []), "refinements": c.get("notes", []),
            "transcript": st.text(a, b), "topic": st.sentences[a].topic,
            "score_label": "editorial estimate, not a prediction of views"}


def _heuristic(st: Structure, preset: dict) -> list[dict]:
    min_s, relaxed = preset["min_s"], None
    spans = heuristic.candidate_spans(st, min_s, preset["max_s"])
    if not spans:  # short or choppy source: nothing fits the preset - relax the minimum length, say so
        min_s = min(10.0, preset["min_s"])
        spans = heuristic.candidate_spans(st, min_s, preset["max_s"])
        relaxed = f"shorter than the preset's {preset['min_s']} s minimum: no complete moment that long exists"
    if len(spans) > MAX_SPANS:  # very long sources: keep an even spread
        step = len(spans) / MAX_SPANS
        spans = [spans[int(i * step)] for i in range(MAX_SPANS)]
    out, seen = [], set()
    for sp in spans:
        sp2, notes = refine.refine(st, sp, min_s, preset["max_s"])
        if relaxed:
            notes = [relaxed, *notes]
        if sp2 in seen:
            continue
        seen.add(sp2)
        dur = st.sentences[sp2[1]].end - st.sentences[sp2[0]].start
        if dur < min_s * 0.75:
            continue
        scores = heuristic.score_span(st, sp2)
        total = presets.total(scores, preset)
        # gentle preference for the preset's ideal length
        total = round(total - min(1.0, abs(dur - preset["target_s"]) / preset["target_s"]), 1)
        cat = heuristic.category(st, sp2, scores)
        if cat in preset["prefer"]:
            total = round(total + 0.3, 1)
        out.append({"span": sp2, "scores": scores, "total_score": total, "category": cat, "method": "heuristic",
                    "notes": notes})
    return out


def _llm(st: Structure, preset: dict, count: int, provider: Provider, usages: list[Usage]) -> list[dict]:
    n = len(st.sentences)
    windows = [(0, n - 1)] if n <= MAX_SENTENCES_PER_CALL else [
        (a, min(n - 1, a + MAX_SENTENCES_PER_CALL - 1)) for a in range(0, n, MAX_SENTENCES_PER_CALL - 100)]
    per = max(count, 4) if len(windows) == 1 else max(3, count // len(windows) + 2)
    out = []
    for a, b in windows:
        data, usage = provider.complete_json(SYSTEM, user_prompt(st, preset, per * 2, a, b), MOMENTS_SCHEMA, 32000)
        usages.append(usage)
        for m in data.get("moments", []):
            s0, s1 = m.get("start_sentence"), m.get("end_sentence")
            if not (isinstance(s0, int) and isinstance(s1, int) and a <= s0 <= s1 <= b):
                continue
            sp, notes = refine.refine(st, (s0, s1), preset["min_s"], preset["max_s"])
            if (sp[0], sp[1]) != (s0, s1):
                notes.insert(0, f"model picked S{s0}-S{s1}")
            scores = {}
            for d in presets.DIMENSIONS:
                v = (m.get("scores") or {}).get(d) or {}
                try:
                    sc = max(0.0, min(10.0, float(v.get("score", 0))))
                except (TypeError, ValueError):
                    sc = 0.0
                scores[d] = {"score": round(sc, 1), "rationale": str(v.get("rationale", ""))[:300],
                             "evidence": verify.check_evidence(st, sp, v.get("evidence", []))}
            hooks, rejected = [], []
            for h in (m.get("hooks") or [])[:6]:
                ok, label = verify.check_hook(st, sp, h)
                (hooks if ok else rejected).append({**{k: h.get(k) for k in ("style", "text", "is_quote",
                                                                               "source_sentences")},
                                                    "verified": label if ok else None,
                                                    **({} if ok else {"reason": label})})
            title = (m.get("title") or "").strip()[:120]
            t_ok, _ = verify.check_hook(st, sp, {"text": title, "is_quote": bool(m.get("title_is_quote")),
                                                 "source_sentences": list(range(sp[0], sp[1] + 1))})
            if not t_ok:
                title = ""
            out.append({"span": sp, "scores": scores, "total_score": presets.total(scores, preset),
                        "category": m.get("category") if m.get("category") in presets.CATEGORIES else "surprising_statement",
                        "method": "llm", "title": title, "title_is_quote": bool(m.get("title_is_quote")) and bool(title),
                        "why": str(m.get("why", ""))[:400], "hooks": hooks, "rejected_hooks": rejected, "notes": notes})
    return out


def detect(transcript: dict, preset_name: str = "podcast_viral", count: int = 8,
           provider: Provider | None = None) -> dict:
    preset = presets.get(preset_name)
    st = build(words_from_transcript(transcript))
    usages: list[Usage] = []
    method, warning = "heuristic", None
    cands: list[dict] = []
    if not st.sentences:
        return {"moments": [], "method": method, "preset": preset_name, "sentences": 0, "topics": 0,
                "usages": [], "warning": "no speech found"}
    if provider is not None:
        try:
            cands = _llm(st, preset, count, provider, usages)
            method = "llm"
        except LLMError as e:
            warning = f"AI analysis unavailable ({e}); used the heuristic method"
    if len(cands) < count:  # top up (or fall back) with heuristic candidates
        cands += _heuristic(st, preset)
    for c in cands:
        if not c.get("hooks"):
            c["hooks"] = [{**h, "verified": "verbatim"} for h in select.heuristic_hooks(st, c["span"])]
        if not c.get("title"):
            best = next((h for h in c["hooks"] if h.get("is_quote")), None)
            c["title"], c["title_is_quote"] = ((best["text"][:120], True) if best
                                               else (st.sentences[c["span"][0]].text[:120], True))
    picked = select.diverse(st, cands, count)
    moments = [_finish(st, c, preset) for c in sorted(picked, key=lambda c: -c["total_score"])]
    return {"moments": moments, "method": method if any(m["method"] == "llm" for m in moments) else "heuristic",
            "preset": preset_name, "sentences": len(st.sentences), "topics": len(st.topic_starts),
            "units": len(st.unit_starts), "usages": [u.__dict__ for u in usages], "warning": warning}
