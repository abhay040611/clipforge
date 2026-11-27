"""Scene-change detection that also catches gradual transitions (fades, wipes, slides, dissolves).

ffmpeg's scdet (used by ffmpeg-skill scenes.py) scores each frame against the previous one, so a
0.5 s dissolve spreads its change over ~15 frames and no single frame crosses the threshold.
Here every frame is compared with the frame LAG frames earlier (default 0.5 s): across a transition
that difference rises to the full shot-to-shot difference and peaks once, in the middle, while
slow camera moves and noise inside a shot stay low.

Frames are streamed from ffmpeg at a small size (96x54), so memory stays flat on long videos.
"""
from __future__ import annotations

import subprocess
from collections import deque

import numpy as np

W, H = 96, 54


def _hist(f: np.ndarray) -> np.ndarray:
    px = f.reshape(-1, 3).astype(np.int64) // 16
    return np.concatenate([np.bincount(px[:, c], minlength=16) for c in range(3)]) / (W * H)


def detect(path: str, fps: float = 15.0, lag_sec: float = 0.5, min_gap_sec: float = 1.0,
           abs_min: float = 14.0, strong: float = 28.0, hist_min: float = 0.2,
           rel: float = 3.0, window_sec: float = 4.0) -> dict:
    """Return {"cuts": [seconds...], "scores": [...], "hist": [...]}.

    A local peak of the lagged pixel difference (0..255) is a cut when it is `rel` times the
    median of the surrounding `window_sec` AND either above `strong`, or above `abs_min` with a
    colour-histogram change above `hist_min` (0..1). The histogram confirms moderate peaks
    because moving objects inside a shot change pixels but barely change the colour mix.
    Candidates closer than `min_gap_sec` keep the strongest. Times are the transition's middle.

    Thresholds were tuned on synthetic test clips (see README); check them on real footage.
    """
    lag = max(1, int(round(lag_sec * fps)))
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-i", path, "-an",
           "-vf", f"fps={fps},scale={W}:{H}:flags=area,format=rgb24", "-f", "rawvideo", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    size = W * H * 3
    ring: deque = deque(maxlen=lag + 1)
    hring: deque = deque(maxlen=lag + 1)
    scores, hscores = [], []
    while True:
        buf = proc.stdout.read(size)
        if len(buf) < size:
            break
        raw = np.frombuffer(buf, dtype=np.uint8)
        f = raw.astype(np.int16)
        ring.append(f)
        hring.append(_hist(raw))
        full = len(ring) > lag
        scores.append(float(np.mean(np.abs(f - ring[0]))) if full else 0.0)
        hscores.append(float(np.abs(hring[-1] - hring[0]).sum() / 6) if full else 0.0)
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg frame read failed for {path}")

    s = np.array(scores)
    half = max(1, int(window_sec * fps / 2))
    cands = []
    for i in range(lag, len(s)):
        lo, hi = max(lag, i - half), min(len(s), i + half + 1)
        base = float(np.median(s[lo:hi]))
        is_peak = s[i] >= s[max(lag, i - 1)] and s[i] >= s[min(len(s) - 1, i + 1)]
        big = s[i] > strong or (s[i] > abs_min and hscores[i] > hist_min)
        if is_peak and big and s[i] > rel * max(base, 1.0):
            cands.append(i)
    keep: list = []
    for i in cands:
        if keep and (i - keep[-1]) / fps < min_gap_sec:
            if s[i] > s[keep[-1]]:
                keep[-1] = i
        else:
            keep.append(i)
    # score at frame i compares frames i-lag..i, so the transition's middle is lag/2 earlier
    cuts = [round((i - lag / 2) / fps, 3) for i in keep]
    return {"cuts": cuts, "scores": [round(float(s[i]), 1) for i in keep],
            "hist": [round(hscores[i], 3) for i in keep], "fps": fps, "lag_sec": lag_sec}


if __name__ == "__main__":
    import json
    import sys

    print(json.dumps(detect(sys.argv[1]), indent=2))
