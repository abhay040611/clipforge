"""Encoder settings by measurement: speed, size and VMAF against a lossless reference, on real clips.

    cd backend
    .venv\\Scripts\\python.exe -m benchmarks.encoder_quality

For each sample, 20 s of the source is laid out exactly as a 9:16 render (blurred-background layout) into a
lossless FFV1 reference; each candidate encodes that reference; VMAF (libvmaf, default model) is computed against it (both aligned by frame number: libvmaf mis-pairs frames by timestamp otherwise).
Results: benchmarks/perf/encoder_quality.json.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

from app.editing.render_edl import blur_fill

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "work" / "bench" / "encoders"
SAMPLES = {"talk": ("samples/audit/audit_talk.mp4", 10), "vertical": ("samples/audit/audit_vertical.mp4", 10),
           "game60": ("samples/audit/audit_game.mp4", 5), "long": ("samples/audit/audit_long.mp4", 120)}
NV = ["-c:v", "h264_nvenc", "-rc", "vbr", "-b:v", "0", "-profile:v", "high"]
CANDIDATES = {
    "x264 medium crf20 (current)": ["-c:v", "libx264", "-preset", "medium", "-crf", "20"],
    "x264 veryfast crf20": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"],
    "nvenc p4 hq cq21": [*NV, "-preset", "p4", "-tune", "hq", "-cq", "21"],
    "nvenc p4 hq cq23": [*NV, "-preset", "p4", "-tune", "hq", "-cq", "23"],
    "nvenc p4 hq cq23 aq": [*NV, "-preset", "p4", "-tune", "hq", "-cq", "23", "-spatial-aq", "1"],
    "nvenc p5 hq cq23": [*NV, "-preset", "p5", "-tune", "hq", "-cq", "23"],
    "nvenc p4 hq cq27": [*NV, "-preset", "p4", "-tune", "hq", "-cq", "27"],
    "nvenc p4 hq cq29": [*NV, "-preset", "p4", "-tune", "hq", "-cq", "29"],
    "nvenc p4 hq cq29 bf3": [*NV, "-preset", "p4", "-tune", "hq", "-cq", "29", "-bf", "3"],
    "nvenc p5 hq cq29 bf3": [*NV, "-preset", "p5", "-tune", "hq", "-cq", "29", "-bf", "3"],
    "nvenc p4 hq cq31": [*NV, "-preset", "p4", "-tune", "hq", "-cq", "31"],
    "nvenc p5 hq cq23 aq la (first try)": [*NV, "-preset", "p5", "-tune", "hq", "-cq", "23", "-spatial-aq", "1",
                                           "-bf", "3", "-b_ref_mode", "middle", "-rc-lookahead", "20"],
}


def ff(args, cwd=None):
    return subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-y", *args], cwd=cwd, capture_output=True, text=True,
                          check=True)


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, (rel, start) in SAMPLES.items():
        ref = WORK / f"{name}_ref.mkv"
        ff(["-ss", str(start), "-t", "20", "-i", str(ROOT / rel), "-filter_complex",
            f"[0:v]fps=30,{blur_fill(1080, 1920)},format=yuv420p[v]", "-map", "[v]", "-c:v", "ffv1", str(ref)])
        for label, enc in CANDIDATES.items():
            out = WORK / f"{name}_{re.sub(r'[^a-z0-9]+', '_', label.lower())}.mp4"
            t0 = time.perf_counter()
            ff(["-i", str(ref), *enc, "-pix_fmt", "yuv420p", str(out)])
            secs = time.perf_counter() - t0
            r = ff(["-i", str(out), "-i", str(ref), "-lavfi", "[0:v]setpts=N/30/TB[d];[1:v]setpts=N/30/TB[r];[d][r]libvmaf=n_threads=8", "-f", "null", "-"])
            vmaf = float(re.search(r"VMAF score: ([\d.]+)", r.stderr).group(1))
            rows.append({"sample": name, "encoder": label, "encode_s": round(secs, 2), "fps": round(600 / secs, 1),
                         "kbps": round(out.stat().st_size * 8 / 20 / 1000), "vmaf": round(vmaf, 2)})
            print(rows[-1], flush=True)
    by = {}
    for r in rows:
        by.setdefault(r["encoder"], []).append(r)
    summary = {k: {"mean_vmaf": round(sum(x["vmaf"] for x in v) / len(v), 2), "min_vmaf": min(x["vmaf"] for x in v),
                   "mean_kbps": round(sum(x["kbps"] for x in v) / len(v)),
                   "mean_encode_s": round(sum(x["encode_s"] for x in v) / len(v), 2)} for k, v in by.items()}
    out = Path(__file__).resolve().parent / "perf" / "encoder_quality.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
