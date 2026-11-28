"""Transcription modes A/B: sequential vs prefetch vs parallel, alternating runs in one process (same GPU state).

    cd backend
    .venv\\Scripts\\python.exe -m benchmarks.transcribe_ab [video] [--repeats 3]

A laptop GPU's speed drifts between runs (heat), so the modes are interleaved and the median is reported.
Words must be identical across modes. Results: benchmarks/perf/transcribe_ab.json.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

from app.pipeline import engine_adapter  # noqa: F401 - puts the engine on sys.path
from app.pipeline.transcribe_chunked import ChunkedTranscriber
from engine.util import media_info

ROOT = Path(__file__).resolve().parents[2]
MODES = {"sequential": dict(parallel=1, prefetch=False), "prefetch": dict(parallel=1, prefetch=True),
         "parallel2": dict(parallel=2, prefetch=True)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video", nargs="?", default=str(ROOT / "samples" / "audit" / "audit_30min.mp4"))
    ap.add_argument("--repeats", type=int, default=3)
    a = ap.parse_args()
    src = Path(a.video)
    d = media_info(src)["duration"]
    trs = {k: ChunkedTranscriber("auto", "en", log=lambda m: None, parallel=v["parallel"]) for k, v in MODES.items()}
    for t in trs.values():
        t._load()
    runs, words = {k: [] for k in MODES}, {}
    for rep in range(a.repeats):
        for k, v in MODES.items():
            t0 = time.perf_counter()
            r = trs[k].run(src, d, prefetch=v["prefetch"])
            runs[k].append(round(time.perf_counter() - t0, 1))
            words[k] = [(w["word"], w["start"]) for s in r["segments"] for w in s["words"]]
            print(rep, k, runs[k][-1], len(words[k]), flush=True)
    out = {"video": src.name, "duration_s": round(d, 1), "identical_words": len({tuple(w) for w in words.values()}) == 1,
           "median_s": {k: statistics.median(v) for k, v in runs.items()}, "runs_s": runs}
    p = Path(__file__).resolve().parent / "perf" / "transcribe_ab.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
