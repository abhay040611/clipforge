"""Smoke run of the automatic editor on a local video (no database / storage needed).

    cd backend
    .venv\\Scripts\\python.exe -m benchmarks.edit_smoke <video> --aspect 1:1 --preset podcast_viral --out <dir>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.editing import edl_build, faces, render_edl
from app.pipeline import engine_adapter as ea
from app.pipeline.transcribe_chunked import ChunkedTranscriber
from engine.util import media_info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--aspect", default="9:16")
    ap.add_argument("--preset", default="podcast_viral")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, default=None)
    ap.add_argument("--language-mode", default="source")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    src, out = Path(a.video), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    info = media_info(src)
    end = a.end or info["duration"]
    tr = ChunkedTranscriber("auto", None, log=print).run(src, info["duration"])
    words = [w for s in tr["segments"] for w in s["words"]]
    sil = ea.detect_silences(src, ea.load_preset())
    edl, notes = edl_build.build(words=words, silences=sil, start=a.start, end=end, preset=a.preset, aspect=a.aspect,
                                 source={"asset_id": "local", "fps": info["fps"] or 30, "duration_s": info["duration"]},
                                 title=None, language_mode=a.language_mode)
    samples = faces.detect(src, info["width"], info["height"], edl["segments"])
    fr = faces.framing(samples, info["width"], info["height"], a.aspect)
    edl["framing"] = fr["keys"]
    (out / "edl.json").write_text(json.dumps(edl, indent=1, ensure_ascii=False), encoding="utf-8")
    rep = render_edl.render(edl, src, info, out / "work", out / f"edit_{a.aspect.replace(':', 'x')}.mp4")
    print(json.dumps({"notes": notes, "framing": fr["stats"], "keys": len(fr["keys"]), "qc_passed": rep["passed"],
                      "failed": [c for c in rep["checks"] if not c["ok"]], "lufs": rep["measured"]["lufs"]},
                     indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
