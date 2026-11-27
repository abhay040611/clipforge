"""Evaluate moment detection on the labelled benchmark set.

    cd backend
    .venv\\Scripts\\python.exe -m benchmarks.eval_moments [--set benchmarks/moments/set_v1.json] [--llm]

Per video, the detector returns k picks (k = number of labelled good moments). Metrics, at sentence level:
- hit: a pick and a labelled moment with IoU >= 0.5
- recall@k = labelled moments hit / labelled moments; precision@k = picks that hit / picks
- boundary_exact: hits whose start and end are within 1 sentence of the label
- avoid_violations: picks that include any sentence of an intro / sponsor / outro / admin span
- quotes_verified: every hook marked as a quote matches the transcript (should always be 100%)
Short-form bounds (12-50 s) are used for every video because the benchmark transcripts are short.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.intelligence import detect, presets, verify
from app.intelligence.structure import build

HERE = Path(__file__).resolve().parent


def synth_words(sentences: list[str]) -> tuple[list[dict], list[int]]:
    """Word timings for the text (about 2.7 words/s), '<pause>' = 1.6 s of silence. Returns words and, for each
    real sentence, its raw position and first word index (to map detector sentences back to labels)."""
    t, words, first_word = 0.0, [], []  # first_word: (raw position in the labelled list, first word index)
    for pos, s in enumerate(sentences):
        if s == "<pause>":
            t += 1.6
            continue
        first_word.append((pos, len(words)))
        for w in s.split():
            d = 0.26 + 0.012 * len(w)
            words.append({"start": round(t, 3), "end": round(t + d, 3), "word": w})
            t += d + 0.07
        t += 0.35
    return words, first_word


def iou(a, b) -> float:
    inter = max(0, min(a[1], b[1]) - max(a[0], b[0]) + 1)
    union = (a[1] - a[0] + 1) + (b[1] - b[0] + 1) - inter
    return inter / union if union else 0.0


def run(set_path: Path, use_llm: bool) -> dict:
    data = json.loads(set_path.read_text(encoding="utf-8"))
    provider = None
    if use_llm:
        from app.intelligence.llm import default_provider
        provider = default_provider()
        if provider is None:
            raise SystemExit("no LLM provider configured (set ANTHROPIC_API_KEY)")
    rows, totals = [], {"good": 0, "hits": 0, "picks": 0, "pick_hits": 0, "exact": 0, "avoid": 0,
                        "quotes": 0, "quotes_ok": 0}
    saved = {}
    for v in data["videos"]:
        real = [s for s in v["sentences"] if s != "<pause>"]
        words, first_word = synth_words(v["sentences"])
        st = build(words)
        # map detector sentence idx -> labelled sentence idx via the first word
        # labels use positions in the raw list (including '<pause>' entries)
        w2label = {}
        for li, (pos, wi) in enumerate(first_word):
            for k in range(wi, first_word[li + 1][1] if li + 1 < len(first_word) else len(words)):
                w2label[k] = pos
        det_to_label = {}
        wi = 0
        for s in st.sentences:
            det_to_label[s.idx] = w2label[wi]
            wi += len(s.words)
        assert len(st.sentences) == len(real), (v["id"], len(st.sentences), len(real))

        p = presets.PRESETS[v["preset"]]
        saved[v["preset"]] = (p["min_s"], p["max_s"], p["target_s"])
        p["min_s"], p["max_s"], p["target_s"] = 12, 50, 25
        try:
            res = detect.detect({"segments": [{"words": words}]}, v["preset"], len(v["good"]), provider)
        finally:
            p["min_s"], p["max_s"], p["target_s"] = saved[v["preset"]]
        picks = [(det_to_label[m["start_sentence"]], det_to_label[m["end_sentence"]]) for m in res["moments"]]
        goods = [(g["start"], g["end"]) for g in v["good"]]
        avoids = [(a["start"], a["end"]) for a in v["avoid"]]
        hit_labels = {gi for gi, g in enumerate(goods) if any(iou(g, pk) >= 0.5 for pk in picks)}
        pick_hits = [pk for pk in picks if any(iou(g, pk) >= 0.5 for g in goods)]
        exact = sum(1 for g in goods if any(iou(g, pk) >= 0.5 and abs(g[0] - pk[0]) <= 1 and abs(g[1] - pk[1]) <= 1
                                            for pk in picks))
        viol = [pk for pk in picks if any(max(pk[0], a[0]) <= min(pk[1], a[1]) for a in avoids)]
        q = [(h, m) for m in res["moments"] for h in m["hooks"] if h.get("is_quote")]
        q_ok = sum(1 for h, m in q if verify.quote_ok(h["text"], m["transcript"]))
        rows.append({"id": v["id"], "language": v["language"], "preset": v["preset"], "method": res["method"],
                     "labels": goods, "picks": picks, "recall": round(len(hit_labels) / len(goods), 2),
                     "precision": round(len(pick_hits) / max(1, len(picks)), 2), "boundary_exact": exact,
                     "avoid_violations": viol, "top_titles": [m["title"][:70] for m in res["moments"]],
                     "scores": [m["total_score"] for m in res["moments"]], "warning": res.get("warning")})
        totals["good"] += len(goods)
        totals["hits"] += len(hit_labels)
        totals["picks"] += len(picks)
        totals["pick_hits"] += len(pick_hits)
        totals["exact"] += exact
        totals["avoid"] += len(viol)
        totals["quotes"] += len(q)
        totals["quotes_ok"] += q_ok
    summary = {"videos": len(rows), "recall@k": round(totals["hits"] / totals["good"], 3),
               "precision@k": round(totals["pick_hits"] / max(1, totals["picks"]), 3),
               "boundary_exact_of_labels": round(totals["exact"] / totals["good"], 3),
               "avoid_violations": totals["avoid"],
               "quotes_verified": f"{totals['quotes_ok']}/{totals['quotes']}"}
    return {"summary": summary, "videos": rows}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default=str(HERE / "moments" / "set_v1.json"))
    ap.add_argument("--llm", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args()
    r = run(Path(a.set), a.llm)
    for v in r["videos"]:
        print(f"{v['id']:<20} {v['method']:<9} recall {v['recall']:.2f} precision {v['precision']:.2f} "
              f"exact {v['boundary_exact']} labels {v['labels']} picks {v['picks']} avoid {v['avoid_violations']}")
    print(json.dumps(r["summary"], indent=2))
    if a.out:
        Path(a.out).write_text(json.dumps(r, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
