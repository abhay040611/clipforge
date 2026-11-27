"""Speech-to-text with word timestamps (faster-whisper). Works for Hindi, English and Hinglish."""
from __future__ import annotations

from pathlib import Path

from .util import ffmpeg, log, read_json, write_json


def _enable_cuda_dlls() -> None:
    """Make pip-installed NVIDIA DLLs (nvidia-cublas-cu12, nvidia-cudnn-cu12) loadable on Windows.
    No-op when they are not installed: transcription then falls back to CPU."""
    import os
    try:
        import nvidia
    except ImportError:
        return
    for base in list(nvidia.__path__):
        for pkg in os.listdir(base):
            bin_dir = os.path.join(base, pkg, "bin")
            if os.path.isdir(bin_dir) and bin_dir not in os.environ.get("PATH", ""):
                os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")
                if hasattr(os, "add_dll_directory"):
                    os.add_dll_directory(bin_dir)


def available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def transcribe(src: Path, job: Path, model_size: str = "small", language: str | None = None) -> dict | None:
    """Writes job/transcript.json and job/transcript.txt. Returns the transcript or None."""
    out = job / "transcript.json"
    if out.exists():
        log("Transcript cached, reusing")
        return read_json(out)
    if not available():
        log("faster-whisper not installed: skipping transcript (no captions / filler removal)")
        return None

    _enable_cuda_dlls()
    from faster_whisper import WhisperModel

    wav = job / "audio16k.wav"
    ffmpeg(["-i", src, "-vn", "-ac", "1", "-ar", "16000", wav])

    log(f"Transcribing with whisper '{model_size}' (first run downloads the model)...")
    # Pass decoded samples, not a path: avoids faster-whisper's PyAV decoder (breaks on some av versions)
    import wave

    import numpy as np
    with wave.open(str(wav), "rb") as wf:
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    audio = pcm.astype(np.float32) / 32768.0

    # "auto": large-v3-turbo on GPU (far better Hindi, still fast), small on CPU (turbo is slow there)
    def pick(device: str) -> str:
        if model_size != "auto":
            return model_size
        return "large-v3-turbo" if device == "cuda" else "small"

    def run(device: str, compute: str):
        lang = language
        if lang is None and pick(device) == "large-v3-turbo":
            # turbo mis-identifies Hinglish as English (and then translates it); small identifies it
            # correctly (integration audit), so let small pick the language first
            detector = WhisperModel("small", device=device, compute_type=compute)
            lang, prob, _ = detector.detect_language(audio[: 16000 * 30])
            log(f"Language detected by small model: {lang} ({prob:.0%})")
        model = WhisperModel(pick(device), device=device, compute_type=compute)
        segs, inf = model.transcribe(audio, language=lang, word_timestamps=True, vad_filter=True)
        return list(segs), inf  # segments are lazy: force decoding here so GPU errors surface now

    try:
        segments, info = run("cuda", "float16")
        log(f"Transcribed on GPU (CUDA float16, model {pick('cuda')})")
    except Exception as e:  # no NVIDIA GPU / CUDA libraries missing -> CPU
        log(f"GPU not usable ({str(e).splitlines()[0][:80]}), using CPU (model {pick('cpu')})")
        segments, info = run("cpu", "int8")
    if language is None and info.language_probability < 0.9:
        # Hinglish is often detected as English and then TRANSLATED (seen in integration audit)
        log(f"WARNING: language guess '{info.language}' is uncertain ({info.language_probability:.0%}). "
            f"For Hindi/Hinglish re-run with --language hi")

    data = {"language": info.language, "segments": []}
    for seg in segments:
        data["segments"].append({
            "start": round(seg.start, 3), "end": round(seg.end, 3), "text": seg.text.strip(),
            "words": [{"start": round(w.start, 3), "end": round(w.end, 3), "word": w.word.strip()}
                      for w in (seg.words or [])],
        })
    write_json(out, data)
    lines = [f"[{fmt(s['start'])} - {fmt(s['end'])}] {s['text']}" for s in data["segments"]]
    (job / "transcript.txt").write_text("\n".join(lines), encoding="utf-8")
    wav.unlink(missing_ok=True)
    log(f"Transcript: {len(data['segments'])} segments, language={info.language}")
    return data


def fmt(t: float) -> str:
    m, s = divmod(t, 60)
    return f"{int(m):02d}:{s:05.2f}"


def all_words(transcript: dict | None) -> list[dict]:
    if not transcript:
        return []
    return [w for s in transcript["segments"] for w in s["words"] if w["word"]]
