"""Phase 11 throughput benchmark: the real pipeline functions on a fixed set of videos, timed per stage.

    cd backend
    .venv\\Scripts\\python.exe -m benchmarks.throughput --label baseline [--encoder x264|nvenc] [--concurrency 1]
                                                     [--clips 3] [--videos talk,game] [--fresh-analysis]

Per video: transcribe -> silences -> moments (heuristic) -> for each of the top clips: EDL -> face tracking -> render
(+ QC). Analyses are cached in work/bench/cache (timed once; --fresh-analysis re-runs them), so render experiments
don't re-transcribe. --concurrency N renders N clips at once (separate ffmpeg processes), like N render workers.
A clip "fails" if anything raises or QC does not pass. Results: benchmarks/perf/<label>.json.
No database, storage or network: the job wrappers around these functions are thin (download/upload/DB rows).
"""
from __future__ import annotations

import argparse
import json
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import inspect
import os

ROOT = Path(__file__).resolve().parents[2]
# Samples, cache and outputs can live in another checkout, so the same harness can time an older commit (worktree)
DATA = Path(os.environ.get("BENCH_DATA_ROOT", ROOT))
SET = {  # name -> (file, why it is in the set)
    "talk": ("samples/audit/audit_talk.mp4", "66 s 1080p30 talking"),
    "game": ("samples/audit/audit_game.mp4", "40 s 1080p60 gameplay"),
    "vertical": ("samples/audit/audit_vertical.mp4", "66 s 1080x1920 vertical"),
    "long": ("samples/audit/audit_long.mp4", "261 s 1080p30"),
    "hour_half": ("samples/audit/audit_30min.mp4", "30 min 1080p30"),
}
CACHE = DATA / "work" / "bench" / "cache"
OUT = DATA / "backend" / "benchmarks" / "perf"


def analyse(name: str, src: Path, info: dict, fresh: bool) -> dict:
    from app.intelligence.detect import detect
    from app.pipeline import engine_adapter as ea
    from app.pipeline.transcribe_chunked import ChunkedTranscriber
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"{name}.json"
    if f.exists() and not fresh:
        return json.loads(f.read_text(encoding="utf-8")) | {"cached": True}
    t0 = time.perf_counter()
    tr = ChunkedTranscriber("auto", None, log=lambda m: None)
    tr._load()
    t_load = time.perf_counter() - t0
    t0 = time.perf_counter()
    transcript = tr.run(src, info["duration"])
    t_tr = time.perf_counter() - t0
    t0 = time.perf_counter()
    silences = ea.detect_silences(src, ea.load_preset())
    t_sil = time.perf_counter() - t0
    t0 = time.perf_counter()
    moments = detect(transcript, "podcast_viral", 8, None)
    t_mom = time.perf_counter() - t0
    res = {"transcript": transcript, "silences": silences, "moments": moments["moments"],
           "timings": {"model_load_s": round(t_load, 2), "transcribe_s": round(t_tr, 2), "silences_s": round(t_sil, 2),
                       "moments_s": round(t_mom, 2)}}
    f.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    return res | {"cached": False}


def clip(name: str, k: int, src: Path, info: dict, analysis: dict, moment: dict, encoder: str, work: Path) -> dict:
    from app.editing import edl_build, faces, render_edl
    from app.schemas.edl import EDL
    row = {"video": name, "clip": k, "start": moment["start"], "end": moment["end"]}
    try:
        t0 = time.perf_counter()
        words = [w for s in analysis["transcript"]["segments"] for w in s["words"]]
        edl, _ = edl_build.build(words=words, silences=analysis["silences"], start=moment["start"], end=moment["end"],
                                 preset="podcast_viral", aspect="9:16",
                                 source={"asset_id": "bench", "fps": info["fps"] or 30, "duration_s": info["duration"]},
                                 title=moment["title"] if moment.get("title_is_quote", True) else None)
        t1 = time.perf_counter()
        samples = faces.detect(src, info["width"], info["height"], edl["segments"])
        fr = faces.framing(samples, info["width"], info["height"], "9:16")
        edl["framing"] = fr["keys"]
        EDL.model_validate(edl)
        t2 = time.perf_counter()
        d = work / f"{name}_{k}"
        d.mkdir(parents=True, exist_ok=True)
        extra = {"encoder": encoder} if "encoder" in inspect.signature(render_edl.render).parameters else {}
        rep = render_edl.render(edl, src, {**info, "has_audio": True}, d / "render", d / "out.mp4", {}, None, **extra)
        t3 = time.perf_counter()
        out_s = rep["measured"]["duration"]
        row |= {"ok": bool(rep["passed"]), "output_s": round(out_s, 2), "edl_s": round(t1 - t0, 3),
                "faces_s": round(t2 - t1, 2), "render_s": round(t3 - t2, 2), "total_s": round(t3 - t0, 2),
                "render": rep.get("timings"), "encoder": rep.get("encoder", "x264"), "bytes": (d / "out.mp4").stat().st_size,
                "qc_failed": [c["check"] for c in rep["checks"] if not c["ok"]]}
    except Exception as e:  # noqa: BLE001 - a benchmark records failures, it doesn't stop on them
        row |= {"ok": False, "error": f"{e.__class__.__name__}: {str(e)[:300]}", "trace": traceback.format_exc()[-800:]}
    return row


def main():
    from app.pipeline import engine_adapter  # noqa: F401 - puts the engine on sys.path
    from engine.util import media_info
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--encoder", default="x264")
    ap.add_argument("--concurrency", type=int, default=1)
    ap.add_argument("--clips", type=int, default=3)
    ap.add_argument("--videos", default=",".join(SET))
    ap.add_argument("--fresh-analysis", action="store_true")
    a = ap.parse_args()
    work = DATA / "work" / "bench" / a.label
    work.mkdir(parents=True, exist_ok=True)
    videos, jobs = [], []
    for name in a.videos.split(","):
        src = DATA / SET[name][0]
        info = media_info(src)
        an = analyse(name, src, info, a.fresh_analysis)
        videos.append({"video": name, "about": SET[name][1], "duration_s": round(info["duration"], 1),
                       "fps": info["fps"], "size": f"{info['width']}x{info['height']}", "analysis_cached": an["cached"],
                       **an["timings"], "moments_found": len(an["moments"]),
                       "transcribe_rtf": round(info["duration"] / max(an["timings"]["transcribe_s"], 1e-6), 1)})
        print(f"{name}: {videos[-1]}", flush=True)
        jobs += [(name, k, src, info, an, m) for k, m in enumerate(an["moments"][: a.clips])]
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=a.concurrency) as pool:
        rows = list(pool.map(lambda j: clip(*j, a.encoder, work), jobs))
    wall = time.perf_counter() - t0
    for r in rows:
        print({k: r.get(k) for k in ("video", "clip", "ok", "output_s", "faces_s", "render_s", "render", "error")}, flush=True)
    ok = [r for r in rows if r["ok"]]
    out_s = sum(r["output_s"] for r in ok)
    summary = {"label": a.label, "encoder": a.encoder, "concurrency": a.concurrency, "clips": len(rows),
               "failed": len(rows) - len(ok), "failure_rate": round((len(rows) - len(ok)) / max(len(rows), 1), 3),
               "render_wall_s": round(wall, 1), "output_s": round(out_s, 1),
               "output_s_per_wall_s": round(out_s / wall, 3) if wall else None,
               "mean_clip_total_s": round(sum(r["total_s"] for r in ok) / max(len(ok), 1), 2),
               "stage_share": {k: round(sum(r[k] for r in ok) / max(sum(r["total_s"] for r in ok), 1e-6), 3)
                               for k in ("edl_s", "faces_s", "render_s")}}
    OUT.mkdir(exist_ok=True)
    (OUT / f"{a.label}.json").write_text(json.dumps({"summary": summary, "videos": videos, "clips": rows}, indent=1,
                                                    ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
