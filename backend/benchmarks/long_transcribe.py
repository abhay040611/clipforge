"""Benchmark: chunked transcription of a long source with bounded memory (Phase 4 exit test).

    cd backend
    .venv\\Scripts\\python.exe -m benchmarks.long_transcribe --hours 2 --out <scratch dir>

1. Builds a synthetic source: the project's narration sample looped for N hours under a 320x180 test pattern.
2. Runs pipeline.transcribe_chunked.ChunkedTranscriber on it while sampling resident memory (this process + ffmpeg
   children) every 0.25 s.
3. Measures the engine's original approach for comparison: decode the whole file to 16 kHz and hold it in RAM the
   way engine/transcribe.py does (int16 + float32 copies) - memory only, no transcription.
Writes results JSON next to the source.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import threading
import time
import wave
from pathlib import Path

import numpy as np
import psutil

ROOT = Path(__file__).resolve().parents[2]
NARRATION = ROOT / "samples" / "narration.wav"


def make_source(path: Path, seconds: int) -> None:
    if path.exists():
        return
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-stream_loop", "-1", "-i", str(NARRATION),
                    "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30", "-t", str(seconds),
                    "-map", "1:v", "-map", "0:a", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "35",
                    "-c:a", "aac", "-b:a", "64k", str(path)], check=True)


class PeakRSS:
    def __init__(self):
        self.peak = 0
        self.samples = []
        self._stop = threading.Event()

    def _total(self) -> int:
        me = psutil.Process()
        total = me.memory_info().rss
        for ch in me.children(recursive=True):
            try:
                total += ch.memory_info().rss
            except psutil.NoSuchProcess:
                pass
        return total

    def __enter__(self):
        self.base = self._total()

        def loop():
            while not self._stop.is_set():
                v = self._total()
                self.peak = max(self.peak, v)
                self.samples.append(v)
                time.sleep(0.25)
        self.t = threading.Thread(target=loop, daemon=True)
        self.t.start()
        return self

    def __exit__(self, *a):
        self._stop.set()
        self.t.join()


def engine_style_memory(src: Path, work: Path) -> dict:
    """What engine/transcribe.py holds in RAM for this file: the 16 kHz wav as int16, plus a float32 copy."""
    wav = work / "audio16k.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav)],
                   check=True)
    with PeakRSS() as m:
        with wave.open(str(wav), "rb") as wf:
            pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
        audio = pcm.astype(np.float32) / 32768.0
        time.sleep(1.0)
        held = pcm.nbytes + audio.nbytes
        del pcm, audio
    wav.unlink()
    return {"peak_rss_mb": round(m.peak / 2**20), "baseline_rss_mb": round(m.base / 2**20),
            "audio_buffers_mb": round(held / 2**20)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=2.0)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="auto")
    ap.add_argument("--chunk", type=float, default=600.0)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    seconds = int(a.hours * 3600)
    src = out / f"long_{seconds}s.mp4"
    t0 = time.time()
    make_source(src, seconds)
    print(f"source ready: {src} ({src.stat().st_size / 2**20:.0f} MB) in {time.time() - t0:.0f}s", flush=True)

    from app.pipeline.transcribe_chunked import ChunkedTranscriber
    tr = ChunkedTranscriber(a.model, None, log=lambda m: print("  ", m, flush=True))
    tr._load()  # model loads are one-time costs, not per-hour costs: do them before measuring
    from app.pipeline.transcribe_chunked import _model
    _model("small", tr.device, "float16" if tr.device == "cuda" else "int8")  # language detector
    timeline = []
    with PeakRSS() as mem:
        t1 = time.time()

        def on_progress(f):
            timeline.append({"done": round(f, 3), "rss_mb": round(mem._total() / 2**20)})
            print(f"  {f:.0%}  rss {timeline[-1]['rss_mb']} MB", flush=True)
        result = tr.run(src, float(seconds), chunk_s=a.chunk, on_progress=on_progress)
        took = time.time() - t1
    words = [w for s in result["segments"] for w in s["words"]]
    gaps = [b["start"] - a_["end"] for a_, b in zip(words, words[1:])]
    report = {
        "source_seconds": seconds, "source_mb": round(src.stat().st_size / 2**20),
        "model": result["model"], "device": result["device"], "chunk_s": a.chunk,
        "transcribe_seconds": round(took), "realtime_factor": round(seconds / took, 1),
        "words": len(words), "segments": len(result["segments"]), "language": result["language"],
        "chunked_peak_rss_mb": round(mem.peak / 2**20), "chunked_baseline_rss_mb": round(mem.base / 2**20),
        "chunked_growth_mb": round((mem.peak - mem.base) / 2**20),
        "words_monotonic": all(b["start"] >= a_["start"] for a_, b in zip(words, words[1:])),
        "max_gap_between_words_s": round(max(gaps), 2) if gaps else None,
        "last_word_end_s": words[-1]["end"] if words else None,
        "rss_after_each_chunk_mb": [x["rss_mb"] for x in timeline],
        "words_per_chunk_window": [sum(1 for w in words if i * a.chunk <= w["start"] < (i + 1) * a.chunk)
                                   for i in range(int(seconds // a.chunk))],
    }
    report["engine_style"] = engine_style_memory(src, out)
    (out / "long_transcribe_results.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
