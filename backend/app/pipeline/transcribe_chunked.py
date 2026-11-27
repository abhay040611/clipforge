"""Chunked speech-to-text for long sources (fixes engine finding E4: whole audio in RAM).

The source is never decoded as a whole: each chunk (default 10 min + 3 s overlap) is extracted with ffmpeg
input seeking straight into a numpy buffer (~38 MB per 10 min at 16 kHz float32), transcribed, and released.
Words in the overlap are taken from the chunk where they sit further from the edge.
Language: detected once on the first speech (small model, as in the engine: turbo mislabels Hinglish), unless forced.
Reuses the engine's CUDA DLL setup and its GPU -> CPU fallback rules.
"""
from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from engine.transcribe import _enable_cuda_dlls  # noqa: E402

SR = 16000
_MODELS: dict = {}  # (name, device, compute) -> WhisperModel, reused across jobs in one worker process


def _model(name: str, device: str, compute: str):
    from faster_whisper import WhisperModel
    key = (name, device, compute)
    if key not in _MODELS:
        _MODELS[key] = WhisperModel(name, device=device, compute_type=compute)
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
                 log: Callable[[str], None] = print):
        self.model_size, self.language, self.log = model_size, language, log
        self.device = device
        self.model = None

    def _load(self):
        _enable_cuda_dlls()

        def pick(dev):
            return self.model_size if self.model_size != "auto" else ("large-v3-turbo" if dev == "cuda" else "small")
        tries = [("cuda", "float16"), ("cpu", "int8")] if self.device in (None, "cuda") else [("cpu", "int8")]
        last = None
        for dev, compute in tries:
            try:
                m = _model(pick(dev), dev, compute)
                # surface CUDA problems now (lazy init), with a tiny silent decode
                list(m.transcribe(np.zeros(SR, dtype=np.float32), language="en")[0])
                self.device, self.model, self.model_name = dev, m, pick(dev)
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
            on_progress: Callable[[float], None] | None = None, check: Callable[[], None] | None = None) -> dict:
        if self.model is None:
            self._load()
        lang = self.language
        segments: list[dict] = []
        chunk_langs: list[str] = []
        starts = [i * chunk_s for i in range(int(np.ceil(max(duration, 0.01) / chunk_s)))]
        for idx, cs in enumerate(starts):
            if check:
                check()
            dur = min(chunk_s + overlap_s, duration - cs)
            audio = read_chunk(src, cs, dur, check)
            if audio.size < SR // 4:
                continue
            if lang is None and np.abs(audio).max() > 0.01:
                lang = self.detect_language(audio)
            segs, info = self.model.transcribe(audio, language=lang, word_timestamps=True, vad_filter=True)
            lo = 0.0 if idx == 0 else overlap_s / 2           # keep region inside this chunk (chunk time)
            hi = dur if idx == len(starts) - 1 else chunk_s + overlap_s / 2
            for seg in segs:
                if check:
                    check()
                words = [{"start": round(cs + w.start, 3), "end": round(cs + w.end, 3), "word": w.word.strip()}
                         for w in (seg.words or []) if lo <= (w.start + w.end) / 2 < hi and w.word.strip()]
                if words:
                    segments.append({"start": words[0]["start"], "end": words[-1]["end"],
                                     "text": " ".join(w["word"] for w in words), "words": words})
            chunk_langs.append(info.language)
            del audio
            if on_progress:
                on_progress((idx + 1) / len(starts))
        return {"language": lang, "chunk_languages": chunk_langs, "model": getattr(self, "model_name", None),
                "device": self.device, "segments": segments}
