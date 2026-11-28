"""Phase 5: moment detection units, anti-fabrication, LLM plumbing (fake provider), benchmark gates."""
import json
from pathlib import Path

import pytest

from app.intelligence import detect, heuristic, presets, refine, select, structure, verify
from app.intelligence.llm import LLMError, Usage
from benchmarks.eval_moments import run as run_benchmark, synth_words

BENCH = Path(__file__).resolve().parents[1] / "benchmarks" / "moments"
SENTS = [
    "Hey everyone, welcome back to the show.",
    "This episode is brought to you by Lumen, use code SAVE20.",
    "<pause>",
    "Here's something nobody tells you about debt.",
    "The interest rate is not the biggest problem.",
    "The biggest problem is that you never see the money leave.",
    "When I paid in cash for three months, I spent thirty percent less.",
    "That's why I tell people to make spending painful again.",
    "<pause>",
    "So what did your family think?",
    "Honestly, my dad thought I was crazy.",
    "But selling the car paid off eleven thousand dollars in one day.",
    "And that's the best decision I ever made.",
    "<pause>",
    "Thanks for watching, see you next week.",
]


@pytest.fixture()
def st():
    words, _ = synth_words(SENTS)
    return structure.build(words)


def transcript():
    return {"segments": [{"words": synth_words(SENTS)[0]}]}


# ------------------------------------------------------------------ structure / refine / scoring
def test_sentences_units_and_housekeeping(st):
    assert len(st.sentences) == 12
    assert st.sentences[2].text.startswith("Here's something")
    assert {0, 2, 7, 11} <= st.unit_starts  # long pauses start new thoughts
    from app.intelligence import lexicon as lx
    assert lx.is_housekeeping(st.sentences[0].text) and lx.is_housekeeping(st.sentences[1].text)
    assert lx.is_housekeeping(st.sentences[11].text) and not lx.is_housekeeping(st.sentences[3].text)


def test_sentence_split_on_devanagari_danda_and_pause():
    words = [{"start": 0, "end": .3, "word": "यह"}, {"start": .35, "end": .6, "word": "सच"},
             {"start": .65, "end": .9, "word": "है।"}, {"start": 1.0, "end": 1.2, "word": "अब"},
             {"start": 2.5, "end": 2.8, "word": "next"}]
    s = structure.sentences_from_words(words)
    assert [x.text for x in s] == ["यह सच है।", "अब", "next"]


def test_refine_cuts_housekeeping_and_keeps_setup(st):
    (a, b), notes = refine.refine(st, (0, 6), 5, 60)
    assert a == 2 and any("housekeeping" in n for n in notes)
    # starting on "The interest rate..." is fine; starting on "But selling the car" pulls in its setup
    (a, b), notes = refine.refine(st, (9, 10), 1, 60)
    assert a == 8 and "setup" in " ".join(notes)
    # ending on a question pulls in the answer
    (a, b), notes = refine.refine(st, (7, 7), 1, 60)
    assert b == 8 and "answer" in " ".join(notes)


def test_candidates_never_include_housekeeping(st):
    spans = heuristic.candidate_spans(st, 5, 60)
    from app.intelligence import lexicon as lx
    assert spans and all(not lx.is_housekeeping(st.sentences[i].text) for a, b in spans for i in range(a, b + 1))


def test_scores_have_all_dimensions_with_rationale_and_evidence(st):
    sc = heuristic.score_span(st, (2, 6))
    assert set(sc) == set(presets.DIMENSIONS)
    for d in sc.values():
        assert 0 <= d["score"] <= 10 and d["rationale"] and isinstance(d["evidence"], list)
    assert sc["hook_strength"]["score"] > heuristic.score_span(st, (8, 10))["hook_strength"]["score"] - 3
    assert "strong claim" in sc["hook_strength"]["rationale"]


def test_all_ten_presets_valid():
    assert len(presets.PRESETS) == 10
    for name in presets.PRESETS:
        p = presets.get(name)
        assert p["min_s"] < p["target_s"] < p["max_s"] and set(p["weights"]) == set(presets.DIMENSIONS)
        assert set(p["prefer"]) <= set(presets.CATEGORIES)


def test_diverse_selection_never_overlaps(st):
    cands = [{"span": s, "total_score": float(10 - i % 5)} for i, s in
             enumerate(heuristic.candidate_spans(st, 3, 60))]
    picked = select.diverse(st, cands, 3)
    for i, a in enumerate(picked):
        for b in picked[i + 1:]:
            assert select.overlap(a["span"], b["span"]) <= 0.3


# ------------------------------------------------------------------ anti-fabrication
@pytest.mark.parametrize("hook,ok,why", [
    ({"text": "Here's something nobody tells you about debt.", "is_quote": True, "source_sentences": [2]}, True, "verbatim"),
    ({"text": "Here's something nobody tells you", "is_quote": True, "source_sentences": [2]}, True, "verbatim"),
    ({"text": "Nobody tells you the truth about loans and banks", "is_quote": True, "source_sentences": [2]}, False, "quote"),
    ({"text": "She spent 50 percent less in cash", "is_quote": False, "source_sentences": [5]}, False, "number"),
    ({"text": "Why paying cash makes spending painful", "is_quote": False, "source_sentences": [5, 6]}, True, "paraphrase"),
    ({"text": "Celebrities hide their crypto fortunes offshore", "is_quote": False, "source_sentences": [3]}, False, "grounded"),
    ({"text": "Here's something nobody tells you about debt.", "is_quote": True, "source_sentences": [11]}, False, "outside"),
])
def test_hook_verification(st, hook, ok, why):
    good, label = verify.check_hook(st, (2, 6), hook)
    assert good is ok, label
    if not ok:
        assert why in label


def test_heuristic_hooks_are_all_verbatim(st):
    hooks = select.heuristic_hooks(st, (2, 6))
    assert hooks
    for h in hooks:
        assert h["is_quote"] and verify.check_hook(st, (2, 6), h)[0]


# ------------------------------------------------------------------ LLM path (fake provider)
class FakeProvider:
    name, model = "fake", "fake-model"

    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response, error, []

    def complete_json(self, system, user, schema, max_tokens):
        self.calls.append(user)
        if self.error:
            raise self.error
        return self.response, Usage("fake", "fake-model", tokens_in=1000, tokens_out=200, cost_usd=0.008)


def _moment(s0, s1, hooks, title="", title_is_quote=False):
    return {"start_sentence": s0, "end_sentence": s1, "category": "strong_opinion", "title": title,
            "title_is_quote": title_is_quote, "why": "contrarian take with a payoff",
            "scores": {d: {"score": 7, "rationale": f"{d} reason", "evidence": [s0, 99]} for d in presets.DIMENSIONS},
            "hooks": hooks}


def test_llm_moments_verified_refined_and_labelled():
    hooks = [{"style": "bold_statement", "text": "The interest rate is not the biggest problem.", "is_quote": True,
              "source_sentences": [3]},
             {"style": "curiosity", "text": "Nobody tells you this: banks double your debt every 3 years.",
              "is_quote": True, "source_sentences": [2]},
             {"style": "question", "text": "Why does paying cash make you spend less?", "is_quote": False,
              "source_sentences": [5]}]
    resp = {"moments": [_moment(0, 6, hooks, "The biggest problem is that you never see the money leave.", True),
                        _moment(8, 40, hooks),   # out of range: dropped
                        _moment(9, 3, hooks)]}   # reversed: dropped
    fp = FakeProvider(resp)
    res = detect.detect(transcript(), "podcast_viral", 1, fp)
    assert res["method"] == "llm" and len(fp.calls) == 1 and "S2 [" in fp.calls[0]
    m = res["moments"][0]
    assert m["method"] == "llm" and m["start_sentence"] == 2  # intro + sponsor cut by refinement
    assert any("housekeeping" in n for n in m["refinements"])
    assert m["title_is_quote"] and m["title"].startswith("The biggest problem")
    texts = [h["text"] for h in m["hooks"]]
    assert "The interest rate is not the biggest problem." in texts
    assert all("banks double" not in t for t in texts)  # fabricated quote rejected
    assert any("banks double" in r["text"] for r in m["rejected_hooks"])
    assert all(99 not in d["evidence"] for d in m["scores"].values())  # invalid evidence ids dropped
    assert m["total_score"] == 7.0 and res["usages"][0]["cost_usd"] == 0.008


def test_llm_failure_falls_back_to_heuristic_with_warning():
    res = detect.detect(transcript(), "podcast_viral", 2, FakeProvider(error=LLMError("the model declined")))
    assert res["method"] == "heuristic" and "declined" in res["warning"] and res["moments"]
    assert all(m["method"] == "heuristic" for m in res["moments"])


def test_no_provider_uses_heuristic_and_scores_are_labelled():
    res = detect.detect(transcript(), "educational", 2, None)
    assert res["method"] == "heuristic" and res["warning"] is None
    for m in res["moments"]:
        assert m["score_label"].startswith("editorial estimate")
        assert m["start"] < m["end"] and m["transcript"]


def test_empty_transcript():
    assert detect.detect({"segments": []}, "podcast_viral", 3)["moments"] == []


def test_prompt_and_schema_shape():
    from app.intelligence.llm import MOMENTS_SCHEMA, SYSTEM, format_transcript
    item = MOMENTS_SCHEMA["properties"]["moments"]["items"]
    assert item["additionalProperties"] is False and set(item["required"]) >= {"start_sentence", "hooks", "scores"}
    assert "never put words in the speaker's mouth" in SYSTEM
    words, _ = synth_words(SENTS)
    txt = format_transcript(structure.build(words))
    assert txt.splitlines()[0].startswith("S0 [00:00]")


# ------------------------------------------------------------------ benchmark gates (regression)
def test_benchmark_gates():
    """Locks in current quality so later changes can't silently regress. Numbers are on hand-written synthetic
    transcripts (see benchmarks/moments/*.json notes), not real-world accuracy."""
    for name, min_recall, max_avoid in (("set_v1.json", 0.95, 1), ("heldout_v1.json", 0.95, 0)):
        s = run_benchmark(BENCH / name, use_llm=False)["summary"]
        assert s["recall@k"] >= min_recall and s["avoid_violations"] <= max_avoid, (name, s)
        ok, total = map(int, s["quotes_verified"].split("/"))
        assert ok == total


def test_short_source_relaxes_length_and_says_so():
    res = detect.detect(transcript(), "documentary", 2, None)  # documentary wants 40-120 s; the source has ~15 s moments
    assert res["moments"]
    assert all(any("minimum" in n for n in m["refinements"]) for m in res["moments"])
