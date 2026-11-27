"""Check a ClipForge run of input/sample_test.mp4 against the generator's ground truth.

Run after:  .venv\\Scripts\\python.exe clipforge.py input\\sample_test.mp4
Then:       .venv\\Scripts\\python.exe tools\\verify_sample.py

Measures, independently of the pipeline's own report:
  smoothness  level jump in the 30 ms either side of every join (cut.mp4)
  sync        each kept source chunk located in the final MP4 by cross-correlation
  captions    first word of every scripted line vs its true start, on the output timeline
  clipping    the final MP4 transcribed again (0% WER = no speech lost)
  scenes      detected transitions vs the generator's shot list
Exits 1 if any measure is outside its limit.
"""
from __future__ import annotations

import json
import re
import statistics as st
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import clipforge as cf  # noqa: E402

WORK = ROOT / "work" / "clipforge" / "sample_test"
FINAL = ROOT / "output" / "clipforge" / "sample_test_reels.mp4"
LIMITS = {"join_jump_db": 6.0, "sync_ms": 5.0, "caption_mean_ms": 120, "caption_worst_ms": 250, "wer": 0.02}


def audio(path, sr):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                         capture_output=True).stdout
    return np.frombuffer(raw, np.float32)


def wer(ref, hyp):
    d = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        p, d[0] = d[0], i
        for j, h in enumerate(hyp, 1):
            p, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, p + (r != h))
    return d[-1] / len(ref)


def main() -> int:
    gt = json.loads((ROOT / "samples" / "sample_timeline.json").read_text())
    tm = json.loads((WORK / "timemap.json").read_text())
    rep = json.loads((WORK / "report.json").read_text())
    if "error" in rep:
        print("pipeline run failed:", rep["error"])
        return 1
    fails = []

    x = audio(WORK / "cut.mp4", 48000)
    jumps = []
    for k in tm["kept"][:-1]:
        i, w = int(k["output_end"] * 48000), 1440
        pre, post = np.sqrt(np.mean(x[i - w:i] ** 2)), np.sqrt(np.mean(x[i:i + w] ** 2))
        jumps.append(abs(20 * np.log10((post + 1e-9) / (pre + 1e-9))))
    worst = max(jumps) if jumps else 0.0
    print(f"smoothness  {len(jumps)} joins, level jump median {st.median(jumps) if jumps else 0:.1f} dB, worst {worst:.1f} dB")
    if worst > LIMITS["join_jump_db"]:
        fails.append("smoothness")

    src, fin = audio(ROOT / "input" / "sample_test.mp4", 16000), audio(FINAL, 16000)
    errs = []
    for k in tm["kept"]:
        mid = (k["source_start"] + k["source_end"]) / 2
        half = min(0.5, (k["source_end"] - k["source_start"]) / 2 - 0.15)
        chunk = src[int((mid - half) * 16000):int((mid + half) * 16000)]
        exp = k["output_start"] + (mid - half - k["source_start"])
        lo = int((exp - 0.3) * 16000)
        cc = np.correlate(fin[max(0, lo):lo + len(chunk) + 9600], chunk, "valid")
        errs.append(((max(0, lo) + int(np.argmax(cc))) / 16000 - exp) * 1000)
    sync = max(errs, key=abs)
    print(f"sync        {len(errs)} ranges, worst {sync:+.1f} ms")
    if abs(sync) > LIMITS["sync_ms"]:
        fails.append("sync")

    caps = json.loads((WORK / "captions.json").read_text())
    words = json.loads((WORK / "words.json").read_text())["words"]
    norm = lambda s: re.sub(r"[^a-z0-9']", "", s.lower())
    i, ce = 0, []
    for line in gt["lines"]:
        first = norm(line["text"].split()[0])
        while norm(words[i]["word"]) != first:
            i += 1
        t = cf.map_time(line["start"], tm) or cf.map_time(line["start"] + 0.15, tm)
        ce.append((caps[i]["startMs"] / 1000 - t) * 1000)
        i += 1
    mean_ce, worst_ce = st.mean(map(abs, ce)), max(ce, key=abs)
    print(f"captions    line starts vs truth: mean |err| {mean_ce:.0f} ms, worst {worst_ce:+.0f} ms")
    if mean_ce > LIMITS["caption_mean_ms"] or abs(worst_ce) > LIMITS["caption_worst_ms"]:
        fails.append("captions")

    from faster_whisper import WhisperModel
    cfg = cf.load_config()
    try:
        cf._add_cuda_dlls(cfg)
        model = WhisperModel(cfg["whisper_model"], device="cuda", compute_type="int8_float16")
        segs = list(model.transcribe(str(FINAL), language="en")[0])
    except Exception:
        model = WhisperModel(cfg["whisper_model"], device="cpu", compute_type="int8")
        segs = list(model.transcribe(str(FINAL), language="en")[0])
    tok = lambda s: re.sub(r"[^a-z0-9' ]", " ", s.lower()).split()
    w = wer(tok(" ".join(l["text"] for l in gt["lines"])), tok(" ".join(s.text for s in segs)))
    print(f"clipping    final re-transcribed WER {w:.1%}")
    if w > LIMITS["wer"]:
        fails.append("clipping")

    cuts = [c["time"] for c in rep["stages"]["scenes"]["cuts"]]
    mids = [s["start"] + 0.3 for s in gt["shots"][1:]]
    found = sum(any(abs(c - m) <= 0.6 for c in cuts) for m in mids)
    print(f"scenes      {found}/{len(mids)} transitions found, {len(cuts) - found} extra")
    if found < len(mids) or len(cuts) > len(mids):
        fails.append("scenes")

    print("RESULT", "PASS" if not fails else f"FAIL: {', '.join(fails)}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
