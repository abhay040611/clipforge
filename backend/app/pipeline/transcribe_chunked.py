"""Chunked speech-to-text for long sources (fixes engine finding E4: whole audio in RAM).

The source is never decoded as a whole: each chunk (default 10 min + 3 s overlap) is extracted with ffmpeg
input seeking straight into a numpy buffer (~38 MB per 10 min at 16 kHz float32), transcribed, and released.
Words in the overlap are taken from the chunk where they sit further from the edge.
Language: detected once on the first speech (small model, as in the engine: turbo mislabels Hinglish), unless forced.
Reuses the engine's CUDA DLL setup and its GPU -> CPU fallback rules.
Phase 11, measured on a 30-min video (RTX 3050 6 GB, medians of 3 alternating runs, identical words): decoding the
next chunk while the current one is transcribed: 55.6 s -> 50.7 s. TRANSCRIBE_PARALLEL=2 also transcribes two chunks at
once on one model: 49.6 s, only ~2% more, with more GPU memory, so the default is 1. Results are stitched in chunk
order either way.
"""
from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from engine.transcribe import _enable_cuda_dlls  # noqa: E402

SR = 16000
_MODELS: dict = {}  # (name, device, compute) -> WhisperModel, reused across jobs in one worker process


def _model(name: str, device: str, compute: str, workers: int = 1):
    from faster_whisper import WhisperModel
    key = (name, device, compute, workers)
    if key not in _MODELS:
        _MODELS[key] = WhisperModel(name, device=device, compute_type=compute, num_workers=workers)
    return _MODELS[key]


def read_chunk(src: Path, start: float, dur: float, check: Callable[[], None] | None = None) -> np.ndarray:
    """Decode [start, start+dur) of the audio as mono 16 kHz float32, streaming."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(src),
           "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    parts, n = [], 0
    try:
        while True:
            if check:
                check()
            b = proc.stdout.read(1 << 20)
            if not b:
                break
            parts.append(b)
            n += len(b)
    except BaseException:
        proc.kill()
        raise
    finally:
        proc.stdout.close()
        proc.wait()
    return np.frombuffer(b"".join(parts)[: n // 4 * 4], dtype=np.float32).copy()


class ChunkedTranscriber:
    def __init__(self, model_size: str = "auto", language: str | None = None, device: str | None = None,
                 log: Callable[[str], None] = print, parallel: int | None = None):
        from app.core.config import get_settings
        self.model_size, self.language, self.log = model_size, language, log
        self.device = device
        self.model = None
        self.parallel = max(1, parallel if parallel is not None else get_settings().transcribe_parallel)

    def _load(self):
        _enable_cuda_dlls()

        def pick(dev):
            return self.model_size if self.model_size != "auto" else ("large-v3-turbo" if dev == "cuda" else "small")
        tries = [("cuda", "float16"), ("cpu", "int8")] if self.device in (None, "cuda") else [("cpu", "int8")]
        last = None
        for dev, compute in tries:
            try:
                m = _model(pick(dev), dev, compute, self.parallel if dev == "cuda" else 1)
                # surface CUDA problems now (lazy init), with a tiny silent decode
                list(m.transcribe(np.zeros(SR, dtype=np.float32), language="en")[0])
                self.device, self.model, self.model_name = dev, m, pick(dev)
                if dev != "cuda":
                    self.parallel = 1
                self.log(f"whisper {pick(dev)} on {dev} ({compute})")
                return
            except Exception as e:  # noqa: BLE001
                last = e
                self.log(f"{dev} not usable ({str(e).splitlines()[0][:80]})")
        raise RuntimeError(f"no usable whisper device: {last}")

    def detect_language(self, audio: np.ndarray) -> str:
        det = _model("small", self.device, "float16" if self.device == "cuda" else "int8")
        lang, prob, _ = det.detect_language(audio[: SR * 30])
        self.log(f"language detected: {lang} ({prob:.0%})")
        return lang

    def run(self, src: Path, duration: float, chunk_s: float = 600.0, overlap_s: float = 3.0,
            on_progress: Callable[[float], None] | None = None, check: Callable[[], None] | None = None,
            prefetch: bool = True) -> dict:
        if self.model is None:
            self._load()
        lang = self.language
        segments: list[dict] = []
        chunk_langs: list[str] = []
        starts = [i * chunk_s for i in range(int(np.ceil(max(duration, 0.01) / chunk_s)))]
        durs = [min(chunk_s + overlap_s, duration - cs) for cs in starts]
        if self.parallel > 1 and len(starts) > 1:
            return self._run_parallel(src, starts, durs, chunk_s, overlap_s, lang, on_progress, check)
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="audio-prefetch") if prefetch else None
        nxt = pool.submit(read_chunk, src, starts[0], durs[0], check) if pool else None
        try:
            return self._run(src, starts, durs, chunk_s, overlap_s, lang, segments, chunk_langs, pool, nxt, on_progress, check)
        finally:
            if pool:
                pool.shutdown(wait=True, cancel_futures=True)

    def _words(self, audio, lang, idx, cs, dur, n, chunk_s, overlap_s, check):
        segs, info = self.model.transcribe(audio, language=lang, word_timestamps=True, vad_filter=True)
        lo = 0.0 if idx == 0 else overlap_s / 2  # keep region inside this chunk (chunk time)
        hi = dur if idx == n - 1 else chunk_s + overlap_s / 2
        out = []
        for seg in segs:
            if check:
                check()
            words = [{"start": round(cs + w.start, 3), "end": round(cs + w.end, 3), "word": w.word.strip()}
                     for w in (seg.words or []) if lo <= (w.start + w.end) / 2 < hi and w.word.strip()]
            if words:
                out.append({"start": words[0]["start"], "end": words[-1]["end"],
                            "text": " ".join(w["word"] for w in words), "words": words})
        return out, info.language

    def _run_parallel(self, src, starts, durs, chunk_s, overlap_s, lang, on_progress, check) -> dict:
        """N chunks in flight on one model; each task decodes then transcribes its own chunk (so decoding overlaps
        transcription too). At most N chunks of audio are in memory."""
        n = len(starts)
        first = read_chunk(src, starts[0], durs[0], check)
        if lang is None:  # every chunk needs the language: detect it first, as the sequential path does
            probe, i = first, 0
            while np.abs(probe).max() <= 0.01 and i + 1 < n:
                i += 1
                probe = read_chunk(src, starts[i], durs[i], check)
            if np.abs(probe).max() > 0.01:
                lang = self.detect_language(probe)
            del probe

        def task(idx):
            audio = first if idx == 0 else read_chunk(src, starts[idx], durs[idx], check)
            if audio.size < SR // 4:
                return [], None
            return self._words(audio, lang, idx, starts[idx], durs[idx], n, chunk_s, overlap_s, check)
        results: dict[int, tuple] = {}
        with ThreadPoolExecutor(max_workers=self.parallel, thread_name_prefix="whisper") as pool:
            futures = {pool.submit(task, i): i for i in range(n)}
            try:
                from concurrent.futures import as_completed
                for done, f in enumerate(as_completed(futures), 1):
                    results[futures[f]] = f.result()
                    if on_progress:
                        on_progress(done / n)
            except BaseException:
                for f in futures:
                    f.cancel()
                raise
        segments, chunk_langs = [], []
        for i in range(n):
            segs, lng = results[i]
            segments += segs
            if lng is not None:
                chunk_langs.append(lng)
        return {"language": lang, "chunk_languages": chunk_langs, "model": getattr(self, "model_name", None),
                "device": self.device, "segments": segments, "parallel": self.parallel}

    def _run(self, src, starts, durs, chunk_s, overlap_s, lang, segments, chunk_langs, pool, nxt, on_progress, check) -> dict:
        for idx, cs in enumerate(starts):
            if check:
                check()
            dur = durs[idx]
            if pool:
                audio = nxt.result()  # decoded while the previous chunk was being transcribed
                if idx + 1 < len(starts):
                    nxt = pool.submit(read_chunk, src, starts[idx + 1], durs[idx + 1], check)
            else:
                audio = read_chunk(src, cs, dur, check)
            if audio.size < SR // 4:
                continue
            if lang is None and np.abs(audio).max() > 0.01:
                lang = self.detect_language(audio)
            segs, chunk_lang = self._words(audio, lang, idx, cs, dur, len(starts), chunk_s, overlap_s, check)
            segments += segs
            chunk_langs.append(chunk_lang)
            del audio
            if on_progress:
                on_progress((idx + 1) / len(starts))
        return {"language": lang, "chunk_languages": chunk_langs, "model": getattr(self, "model_name", None),
                "device": self.device, "segments": segments}
