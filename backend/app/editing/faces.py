"""Face tracking -> framing keyframes for intelligent reframing (9:16, 1:1, 16:9, 4:5).

1. Sample frames at `fps` only inside the clip's kept segments (ffmpeg input seek, small resolution, streamed).
2. Detect faces with OpenCV's YuNet (models/face_detection_yunet_2023mar.onnx, MIT licence).
3. Link detections into tracks; with several faces, the subject is the ACTIVE SPEAKER ESTIMATE: the face whose
   mouth region moves most over the last ~2 s (frame-difference energy around the YuNet mouth landmarks), with a
   1.5 s minimum hold so the frame doesn't ping-pong. This is a motion heuristic, not audio-visual diarization.
4. Turn the subject's position into a crop window of the output aspect: face centred horizontally, eyes at about
   38% of the crop height (headroom), clamped to the source frame.
5. Smooth offline (zero lag): hold through short detection gaps, a dead zone so a still speaker stays still,
   then a centred moving average (~1.25 s, looks ahead and back) with a speed cap as a safety net. If faces are found in < 30% of samples, framing falls back to "blur" (whole frame
   over a blurred fill) so nobody's head is cut off by a blind centre crop.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

MODEL = Path(__file__).resolve().parents[2] / "models" / "face_detection_yunet_2023mar.onnx"
SAMPLE_W = 480


@dataclass
class Face:
    t: float                 # output-timeline seconds
    box: tuple               # x, y, w, h normalised to the source frame
    mouth: tuple             # mouth centre (normalised)
    score: float
    motion: float = 0.0
    track: int = -1


def _detector(w: int, h: int):
    import cv2
    if not MODEL.exists():
        raise FileNotFoundError(f"face model missing: {MODEL}")
    return cv2.FaceDetectorYN.create(str(MODEL), "", (w, h), 0.75, 0.3, 50)


def _frames(src: Path, a: float, b: float, fps: float, sw: int, sh: int):
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(src),
           "-vf", f"fps={fps},scale={sw}:{sh}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    size = sw * sh * 3
    i = 0
    try:
        while True:
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            yield i / fps, np.frombuffer(buf, np.uint8).reshape(sh, sw, 3)
            i += 1
    finally:
        p.stdout.close()
        p.wait()


def _segment_frames(src: Path, segments: list[dict], fps: float, sw: int, sh: int, max_gap_s: float = 10.0):
    """(segment index, time within the segment, frame) on a 4-fps grid.

    One ffmpeg pass per group of nearby segments instead of one per segment: every seek decodes from the previous
    keyframe (8 s apart in common uploads), so per-segment passes spent ~3x longer decoding (Phase 11 measurement).
    Segments further apart than `max_gap_s` get their own pass, so a long jump is never decoded through."""
    groups: list[list[int]] = []
    for i, s in enumerate(segments):
        if groups and s["src_in"] - segments[groups[-1][-1]]["src_out"] <= max_gap_s:
            groups[-1].append(i)
        else:
            groups.append([i])
    for g in groups:
        a, b = segments[g[0]]["src_in"], segments[g[-1]]["src_out"]
        for rel, img in _frames(src, a, b, fps, sw, sh):
            t = a + rel
            for i in g:
                if segments[i]["src_in"] <= t < segments[i]["src_out"]:
                    yield i, t - segments[i]["src_in"], img
                    break


def detect(src: Path, src_w: int, src_h: int, segments: list[dict], fps: float = 4.0,
           check=None) -> list[list[Face]]:
    """Per sample (output timeline order): the faces found."""
    import cv2
    sw = SAMPLE_W if src_w >= src_h else int(SAMPLE_W * src_w / src_h) // 2 * 2
    sh = int(round(sw * src_h / src_w / 2)) * 2
    det = _detector(sw, sh)
    out: list[list[Face]] = []
    offsets, acc = [], 0.0
    for seg in segments:
        offsets.append(acc)
        acc += seg["src_out"] - seg["src_in"]
    prev_gray, current = None, -1
    for si, rel, img in _segment_frames(src, segments, fps, sw, sh):
        if si != current:
            current, offset = si, offsets[si]
            prev_gray = None  # a cut: motion across a cut is meaningless
        if check:
            check()
        _, faces = det.detect(img)
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        found = []
        for f in (faces if faces is not None else []):
            x, y, w, h = (float(v) for v in f[:4])
            mx, my = (f[10] + f[12]) / 2, (f[11] + f[13]) / 2  # mouth corners
            motion = 0.0
            if prev_gray is not None:
                r = max(4, int(w * 0.25))
                x0, x1 = max(0, int(mx - r)), min(sw, int(mx + r))
                y0, y1 = max(0, int(my - r)), min(sh, int(my + r))
                if x1 > x0 and y1 > y0:
                    motion = float(np.mean(cv2.absdiff(gray[y0:y1, x0:x1], prev_gray[y0:y1, x0:x1])))
            found.append(Face(offset + rel, (x / sw, y / sh, w / sw, h / sh), (mx / sw, my / sh),
                              float(f[-1]), motion))
        prev_gray = gray
        out.append(found)
    return out


def _link(samples: list[list[Face]], max_dist: float = 0.25, max_gap_s: float = 3.0, fps: float = 4.0) -> None:
    """Assign track ids: each face joins the nearest track seen in the last `max_gap_s` (not just the previous
    sample), so a face that blinks out of detection for a moment keeps its identity."""
    tracks: dict[int, tuple[float, float, float, float]] = {}  # id -> (cx, cy, size, last_t)
    next_id = 0
    for faces in samples:
        used = set()
        for f in sorted(faces, key=lambda x: -x.box[2]):
            cx, cy = f.box[0] + f.box[2] / 2, f.box[1] + f.box[3] / 2
            best, bd = None, max_dist
            for tid, (tx, ty, ts, tt) in tracks.items():
                if tid in used or f.t - tt > max_gap_s:
                    continue
                d = ((cx - tx) ** 2 + (cy - ty) ** 2) ** 0.5 + 0.5 * abs(f.box[2] - ts)
                if d < bd:
                    best, bd = tid, d
            if best is None:
                best, next_id = next_id, next_id + 1
            f.track = best
            used.add(best)
            tracks[best] = (cx, cy, f.box[2], f.t)


def crop_size(src_w: int, src_h: int, aspect: str) -> tuple[float, float]:
    """Largest crop window of the target aspect inside the source, normalised (w, h)."""
    aw, ah = (int(v) for v in aspect.split(":"))
    target = aw / ah
    if src_w / src_h > target:
        return (src_h * target) / src_w, 1.0
    return 1.0, (src_w / target) / src_h


def framing(samples: list[list[Face]], src_w: int, src_h: int, aspect: str, fps: float = 4.0) -> dict:
    """Framing keyframes for the EDL, plus stats. Keyframe box = crop window normalised to the source."""
    cw, ch = crop_size(src_w, src_h, aspect)
    n = len(samples)
    with_face = sum(1 for s in samples if s)
    stats = {"samples": n, "face_samples": with_face, "face_ratio": round(with_face / n, 3) if n else 0.0,
             "tracks": 0, "speaker_switches": 0}
    if cw >= 0.999 and ch >= 0.999:  # same aspect: nothing to reframe
        return {"keys": [{"t": 0.0, "mode": "fixed", "box": {"x": 0, "y": 0, "w": 1, "h": 1}}], "stats": stats}
    if not n or with_face / n < 0.3:
        return {"keys": [{"t": 0.0, "mode": "blur"}], "stats": {**stats, "fallback": "blur (too few faces)"}}
    _link(samples)
    stats["tracks"] = len({f.track for s in samples for f in s})  # restarts at every cut in the source

    # choose the subject per sample: active-speaker estimate with hold
    subject, hold_until, switches, targets = None, -1.0, 0, []
    window = int(2 * fps)
    for i, faces in enumerate(samples):
        t = i / fps
        # eligible subjects: real foreground faces (>= 60% of the largest face, confident detection);
        # small background faces, posters or toys can't steal the frame
        big = max((f.box[2] for f in faces), default=0)
        faces = [f for f in faces if f.box[2] >= 0.6 * big and f.score >= 0.8] or faces
        if faces:
            energy = {}
            for s in samples[max(0, i - window):i + 1]:
                top = max((f.motion for f in s), default=0.0) or 1.0
                sbig = max((f.box[2] for f in s), default=0.0) or 1.0
                for f in s:  # normalised per sample: mouth motion and face size count equally
                    energy[f.track] = energy.get(f.track, 0.0) + f.motion / top + f.box[2] / sbig
            present = {f.track for f in faces}
            best = max(present, key=lambda k: energy.get(k, 0.0))
            if subject not in present or (best != subject and t >= hold_until
                                          and energy.get(best, 0) > 1.3 * energy.get(subject, 0)):
                if subject is not None and subject != best:
                    switches += 1
                subject, hold_until = best, t + 1.5
            f = next(x for x in faces if x.track == subject)
            fx, fy = f.box[0] + f.box[2] / 2, f.box[1] + f.box[3] * 0.4  # eye line
            targets.append((t, fx, fy))
        else:
            targets.append((t, None, None))
    stats["speaker_switches"] = switches

    # Offline smoothing (the whole clip is known in advance, so no lag):
    # 1) fill gaps by holding the last position (up to 1.5 s, then the frame centre)
    filled, last, lost_since = [], None, None
    for t_, fx, fy in targets:
        if fx is None:
            lost_since = t_ if lost_since is None else lost_since
            fx, fy = last if (last and t_ - lost_since <= 1.5) else (last or (0.5, 0.4))
        else:
            lost_since = None
            last = (fx, fy)
        filled.append((t_, min(max(fx - cw / 2, 0.0), 1.0 - cw), min(max(fy - ch * 0.38, 0.0), 1.0 - ch)))
    # 2) dead zone: ignore moves smaller than 5% of the crop (keeps a still speaker perfectly still)
    held, hx, hy = [], filled[0][1], filled[0][2]
    for t_, x, y in filled:
        if abs(x - hx) > 0.05 * cw:
            hx = x
        if abs(y - hy) > 0.05 * ch:
            hy = y
        held.append((t_, hx, hy))
    # 3) centred moving average over ~1.25 s (looks ahead as well as back: no lag), 4) speed cap as a safety net
    r = max(1, int(round(0.625 * fps)))
    keys, px, py = [], None, None
    max_step = 1.5 * cw / fps
    for i, (t_, _, _) in enumerate(held):
        win = held[max(0, i - r):i + r + 1]
        ax = sum(w[1] for w in win) / len(win)
        ay = sum(w[2] for w in win) / len(win)
        if px is not None:
            ax = px + max(-max_step, min(max_step, ax - px))
            ay = py + max(-max_step, min(max_step, ay - py))
        px, py = ax, ay
        keys.append({"t": round(t_, 3), "mode": "track", "subject": "speaker",
                     "box": {"x": round(px, 4), "y": round(py, 4), "w": round(cw, 4), "h": round(ch, 4)}})
    # drop redundant keyframes, but keep the last still key before every move so interpolation holds still
    def moved(a, b):
        return abs(a["box"]["x"] - b["box"]["x"]) > 0.002 or abs(a["box"]["y"] - b["box"]["y"]) > 0.002
    slim = [k for i, k in enumerate(keys)
            if i in (0, len(keys) - 1) or moved(k, keys[i - 1]) or moved(keys[i + 1], k)]
    return {"keys": slim, "stats": stats}


def coverage(video: Path, fps: float = 4.0, start: float = 0.0, dur: float | None = None) -> list[bool]:
    """For a RENDERED video: per sample, is a face detected (i.e. visible in frame)? Used to measure framing."""
    from engine.util import media_info
    info = media_info(video)
    sw = SAMPLE_W if info["width"] >= info["height"] else int(SAMPLE_W * info["width"] / info["height"]) // 2 * 2
    sh = int(round(sw * info["height"] / info["width"] / 2)) * 2
    det = _detector(sw, sh)
    out = []
    for _, img in _frames(video, start, start + (dur or info["duration"]), fps, sw, sh):
        _, f = det.detect(img)
        out.append(f is not None and len(f) > 0)
    return out
