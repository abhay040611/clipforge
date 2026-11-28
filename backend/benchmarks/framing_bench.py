"""Framing benchmark: does the reframed output keep the face in frame?

    cd backend
    .venv\\Scripts\\python.exe -m benchmarks.framing_bench <landscape video with one moving face> --out <dir>

Renders 9:16 twice from the same EDL: face-tracked, and a fixed centre crop (baseline). For each 1/4-second sample
where the SOURCE shows a face, checks whether the OUTPUT shows a face (detected = visible, not cut off).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.editing import edl_build, faces, render_edl
from app.pipeline import engine_adapter as ea  # noqa: F401  (repo root on sys.path for `engine`)
from engine.util import media_info


def measure(src: Path, out_dir: Path, aspect: str = "9:16") -> dict:
    info = media_info(src)
    dur = info["duration"]
    words = [{"start": 0.2, "end": 0.6, "word": "test"}]  # captions aren't what's measured here
    edl, _ = edl_build.build(words=words, silences=[], start=0.0, end=dur, preset="interview", aspect=aspect,
                             source={"asset_id": "local", "fps": 30, "duration_s": dur}, title=None, captions=False)
    src_faces = faces.coverage(src)
    samples = faces.detect(src, info["width"], info["height"], edl["segments"])
    fr = faces.framing(samples, info["width"], info["height"], aspect)
    results = {"source_face_samples": sum(src_faces), "samples": len(src_faces), "framing_stats": fr["stats"]}
    cw, ch = faces.crop_size(info["width"], info["height"], aspect)
    variants = {"tracked": fr["keys"],
                "centre_crop": [{"t": 0, "mode": "fixed", "box": {"x": (1 - cw) / 2, "y": (1 - ch) / 2, "w": cw, "h": ch}}]}
    for name, keys in variants.items():
        e = {**edl, "framing": keys}
        out = out_dir / f"{name}.mp4"
        rep = render_edl.render(e, src, info, out_dir / f"work_{name}", out)
        got = faces.coverage(out)
        n = min(len(got), len(src_faces))
        both = [got[i] for i in range(n) if src_faces[i]]
        results[name] = {"face_in_frame": round(sum(both) / max(1, len(both)), 3), "qc_passed": rep["passed"]}
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    r = measure(Path(a.video), out)
    (out / "framing_results.json").write_text(json.dumps(r, indent=2))
    print(json.dumps(r, indent=2))


if __name__ == "__main__":
    main()
