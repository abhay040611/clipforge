"""Generate input/sample_test.mp4: a ~60 s, 1920x1080, original talk-show style test video.

Everything is made locally; nothing is downloaded:
  - artwork (studio set with two presenters, city exterior, editor screen) drawn with numpy
  - "camera shots" (wide, close-ups, over-the-shoulder, push-ins) via ffmpeg zoompan on that art
  - scene transitions via ffmpeg xfade (fade, wipe, slide, circle, dissolve)
  - English dialogue from Windows' built-in TTS voices (System.Speech)
  - an original synthesized music bed (chords, bass, kick, hats) mixed under the speech

Writes samples/sample_timeline.json with every shot and spoken line (ground truth for testing).
Run: .venv\\Scripts\\python.exe tools\\make_sample_60s.py
"""
from __future__ import annotations

import json
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "input" / "sample_test.mp4"
BUILD = ROOT / "samples" / "build"
SR = 48000
FPS = 30
T = 0.6  # transition length, seconds
W, H = 3840, 2160  # art is drawn at 4K so close-ups stay sharp

VOICES = {
    "narrator": "Microsoft Hazel Desktop",
    "zira": "Microsoft Zira Desktop",
    "david": "Microsoft David Desktop",
}

# (art, framing, duration, transition INTO this shot, lines). A line is (speaker, text, pause_after).
SHOTS = [
    ("city", "push_in", 7.0, None, [
        ("narrator", "Tonight on The Workshop, two makers talk about editing video without the cloud.", 0.4),
    ]),
    ("studio", "wide", 12.5, "fade", [
        ("zira", "Welcome back. I'm Zira, and with me is David, who builds tools for creators.", 2.0),
        ("david", "Thanks for having me. It's great to be here.", 0.4),
    ]),
    ("studio", "cu_david", 11.5, "wipeleft", [
        ("david", "Most creators spend hours cutting pauses and typing captions by hand.", 2.2),
        ("david", "That is the part we want to automate.", 0.4),
    ]),
    ("studio", "cu_zira", 9.0, "slideleft", [
        ("zira", "So what happens when you drop a long recording into the editor?", 0.4),
    ]),
    ("screen", "pan", 11.5, "circleopen", [
        ("david", "First it transcribes every word. Then it finds the scene changes and removes the dead air.", 1.8),
        ("david", "Finally it renders a vertical clip with captions.", 0.4),
    ]),
    ("studio", "ots", 11.5, "dissolve", [
        ("zira", "And all of that runs on your own computer?", 0.5),
        ("david", "Every step. No uploads, no subscriptions.", 0.5),
        ("zira", "Fantastic. Thanks, David.", 0.4),
    ]),
]


# ------------------------------------------------------------------ drawing helpers

def canvas(top, bottom):
    t = np.linspace(0, 1, H)[:, None, None]
    img = (np.array(top) * (1 - t) + np.array(bottom) * t) * np.ones((H, W, 3))
    return img


def rect(img, x0, y0, x1, y1, col):
    img[max(0, y0):min(H, y1), max(0, x0):min(W, x1)] = col


def circle(img, cx, cy, r, col, ry=None):
    ry = ry or r
    y0, y1, x0, x1 = max(0, cy - ry), min(H, cy + ry), max(0, cx - r), min(W, cx + r)
    yy, xx = np.ogrid[y0:y1, x0:x1]
    m = ((xx - cx) / r) ** 2 + ((yy - cy) / ry) ** 2 <= 1
    img[y0:y1, x0:x1][m] = col


def person(img, cx, base_y, shirt, skin, hair, scale=1.0):
    s = lambda v: int(v * scale)
    # torso and shoulders
    circle(img, cx, base_y - s(330), s(330), shirt, ry=s(260))
    rect(img, cx - s(330), base_y - s(330), cx + s(330), base_y, shirt)
    rect(img, cx - s(70), base_y - s(600), cx + s(70), base_y - s(480), skin)  # neck
    head_y = base_y - s(760)
    circle(img, cx, head_y + s(20), s(185), hair, ry=s(215))  # hair behind
    circle(img, cx, head_y + s(40), s(165), skin, ry=s(195))  # face
    circle(img, cx, head_y - s(110), s(170), hair, ry=s(80))  # fringe
    for dx in (-60, 60):
        circle(img, cx + s(dx), head_y + s(30), s(22), (0.08, 0.08, 0.1))
        circle(img, cx + s(dx) + s(6), head_y + s(24), s(7), (1, 1, 1))
    rect(img, cx - s(55), head_y + s(120), cx + s(55), head_y + s(138), (0.45, 0.15, 0.15))  # mouth


def studio():
    img = canvas((0.06, 0.08, 0.20), (0.22, 0.10, 0.30))
    # window with night skyline behind the presenters
    rect(img, 500, 260, 3340, 1250, (0.05, 0.07, 0.16))
    rng = np.random.default_rng(7)
    x = 520
    while x < 3320:
        bw, bh = int(rng.integers(120, 260)), int(rng.integers(250, 850))
        rect(img, x, 1250 - bh, x + bw, 1250, (0.10, 0.12, 0.22))
        for wy in range(1250 - bh + 30, 1230, 60):
            for wx in range(x + 20, x + bw - 30, 50):
                if rng.random() < 0.45:
                    rect(img, wx, wy, wx + 22, wy + 30, (0.95, 0.80, 0.45))
        x += bw + int(rng.integers(10, 40))
    for xx in range(500, 3341, 710):  # window frame
        rect(img, xx - 12, 260, xx + 12, 1250, (0.02, 0.02, 0.05))
    rect(img, 488, 248, 3352, 272, (0.02, 0.02, 0.05))
    rect(img, 488, 1238, 3352, 1262, (0.02, 0.02, 0.05))
    # shelves and lamps
    rect(img, 120, 700, 420, 2160, (0.18, 0.11, 0.08))
    rect(img, 3420, 700, 3720, 2160, (0.18, 0.11, 0.08))
    for yy in (900, 1200, 1500):
        rect(img, 140, yy, 400, yy + 18, (0.30, 0.20, 0.13))
        rect(img, 3440, yy, 3700, yy + 18, (0.30, 0.20, 0.13))
        circle(img, 230, yy - 60, 55, (0.85, 0.35, 0.25))
        rect(img, 3500, yy - 140, 3560, yy, (0.25, 0.55, 0.85))
    circle(img, 270, 520, 120, (1.0, 0.85, 0.55))  # lamp glow
    circle(img, 3570, 520, 120, (1.0, 0.85, 0.55))
    # presenters
    person(img, 1350, 1750, (0.85, 0.25, 0.35), (0.93, 0.76, 0.62), (0.20, 0.12, 0.08))  # Zira
    person(img, 2500, 1750, (0.20, 0.45, 0.75), (0.72, 0.52, 0.38), (0.08, 0.06, 0.05))  # David
    # desk
    rect(img, 600, 1650, 3240, 2160, (0.30, 0.18, 0.11))
    rect(img, 600, 1650, 3240, 1690, (0.55, 0.38, 0.24))
    rect(img, 1240, 1560, 1300, 1650, (0.75, 0.75, 0.78))  # mics
    rect(img, 2560, 1560, 2620, 1650, (0.75, 0.75, 0.78))
    circle(img, 1270, 1540, 45, (0.15, 0.15, 0.17))
    circle(img, 2590, 1540, 45, (0.15, 0.15, 0.17))
    return img


def city():
    img = canvas((0.98, 0.55, 0.30), (0.25, 0.12, 0.35))
    circle(img, 2600, 1150, 260, (1.0, 0.86, 0.55))
    rng = np.random.default_rng(11)
    for layer, (col, hmin, hmax) in enumerate([((0.30, 0.16, 0.34), 500, 1000), ((0.12, 0.07, 0.18), 700, 1500)]):
        x = -50
        while x < W:
            bw, bh = int(rng.integers(160, 380)), int(rng.integers(hmin, hmax))
            rect(img, x, H - bh, x + bw, H, col)
            if layer == 1:
                for wy in range(H - bh + 40, H - 40, 70):
                    for wx in range(x + 25, x + bw - 35, 60):
                        if rng.random() < 0.35:
                            rect(img, wx, wy, wx + 26, wy + 36, (1.0, 0.82, 0.45))
            x += bw + int(rng.integers(0, 30))
    return img


def screen():
    img = canvas((0.07, 0.07, 0.09), (0.04, 0.04, 0.05))
    rect(img, 0, 0, W, 110, (0.13, 0.13, 0.16))  # title bar
    rect(img, 240, 220, 2440, 1460, (0.0, 0.0, 0.0))  # preview
    prev = canvas((0.15, 0.35, 0.55), (0.05, 0.10, 0.20))[220:1460, 240:2440]
    img[220:1460, 240:2440] = prev
    person(img, 1340, 1460, (0.20, 0.45, 0.75), (0.72, 0.52, 0.38), (0.08, 0.06, 0.05), scale=0.9)
    rect(img, 2560, 220, 3640, 1460, (0.11, 0.11, 0.14))  # transcript panel
    rng = np.random.default_rng(3)
    for i, yy in enumerate(range(280, 1400, 70)):
        rect(img, 2620, yy, 2620 + int(rng.integers(500, 960)), yy + 30, (0.45, 0.80, 0.55) if i == 4 else (0.55, 0.55, 0.6))
    # timeline: clips and a waveform
    rect(img, 120, 1580, 3720, 2080, (0.10, 0.10, 0.12))
    x = 160
    for c in [(0.30, 0.55, 0.90), (0.95, 0.55, 0.25), (0.40, 0.75, 0.45), (0.80, 0.35, 0.60)] * 2:
        cw = int(rng.integers(300, 520))
        rect(img, x, 1620, x + cw, 1760, c)
        x += cw + 14
    amp = np.abs(np.sin(np.linspace(0, 60, 3500))) * rng.uniform(0.2, 1, 3500)
    for i, a in enumerate(amp):
        h = int(a * 120)
        rect(img, 160 + i, 1920 - h, 161 + i, 1920 + h, (0.35, 0.85, 0.75))
    rect(img, 1500, 1590, 1512, 2070, (1.0, 0.25, 0.25))  # playhead
    return img


def save_ppm(img, path):
    data = (np.clip(img, 0, 1) * 255).astype(np.uint8)
    with open(path, "wb") as f:
        f.write(f"P6 {W} {H} 255\n".encode())
        f.write(data.tobytes())


# ------------------------------------------------------------------ audio

def tts(lines):
    """Synthesize each line to a 48 kHz mono WAV with Windows System.Speech."""
    jobs = []
    for i, (spk, text, _) in enumerate(lines):
        path = BUILD / f"line_{i:02d}.wav"
        jobs.append({"voice": VOICES[spk], "text": text, "path": str(path)})
    jf = BUILD / "tts_jobs.json"
    jf.write_text(json.dumps(jobs), encoding="utf-8")
    ps = f"""
Add-Type -AssemblyName System.Speech
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo({SR}, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
foreach ($j in (Get-Content -Raw '{jf}' | ConvertFrom-Json)) {{
  $s = New-Object System.Speech.Synthesis.SpeechSynthesizer
  $s.SelectVoice($j.voice); $s.Rate = 0
  $s.SetOutputToWaveFile($j.path, $fmt); $s.Speak($j.text); $s.Dispose()
}}
"""
    with tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False, dir=BUILD) as f:
        f.write(ps)
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", f.name], check=True)
    out = []
    for j in jobs:
        with wave.open(j["path"]) as w:
            a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        nz = np.nonzero(np.abs(a) > 0.01)[0]  # trim TTS leading/trailing silence
        a = a[max(0, nz[0] - 480): nz[-1] + 2400]
        a *= 10 ** (-16 / 20) / (np.sqrt(np.mean(a ** 2)) + 1e-9)  # speech at about -16 dBFS RMS
        out.append(a)
    return out


def music(total):
    """Original 92 BPM lo-fi bed: Am-F-C-G pads, bass, kick and hats."""
    n = int(total * SR)
    t = np.arange(n) / SR
    beat = 60 / 92
    bar = 4 * beat
    chords = [(57, 60, 64), (53, 57, 60), (48, 52, 55), (55, 59, 62)]  # MIDI notes
    hz = lambda m: 440 * 2 ** ((m - 69) / 12)
    out = np.zeros(n, dtype=np.float64)
    idx = (t // bar).astype(int) % 4
    for k, ch in enumerate(chords):
        m = idx == k
        for note in ch:
            f = hz(note)
            out[m] += 0.10 * (np.sin(2 * np.pi * f * t[m]) + 0.3 * np.sin(2 * np.pi * 2 * f * t[m] + 0.5))
        out[m] += 0.18 * np.sin(2 * np.pi * hz(ch[0] - 12) * t[m])  # bass
    out *= 0.6 + 0.4 * np.sin(2 * np.pi * t / bar) ** 2  # slow pad swell
    pos = t % beat
    out += 0.55 * np.sin(2 * np.pi * (50 + 80 * np.exp(-pos * 30)) * pos) * np.exp(-pos * 9)  # kick
    rng = np.random.default_rng(5)
    hat_pos = (t + beat / 2) % beat
    out += 0.06 * rng.standard_normal(n) * np.exp(-hat_pos * 60)  # off-beat hats
    fade = np.minimum(1, np.minimum(t / 2.0, (total - t) / 2.5))
    out *= np.clip(fade, 0, 1)
    out *= 10 ** (-27 / 20) / np.sqrt(np.mean(out ** 2))  # bed at about -27 dBFS RMS
    return out


def write_wav(path, mono):
    st = np.repeat(np.clip(mono, -1, 1)[:, None], 2, axis=1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((st * 32767).astype(np.int16).tobytes())


# ------------------------------------------------------------------ video

FRAMING = {  # zoom start, zoom end, centre (x, y) in 4K art pixels
    "push_in": (1.0, 1.25, (2200, 1300)),
    "wide": (1.08, 1.0, (1920, 1150)),
    "cu_david": (2.4, 2.5, (2500, 1050)),
    "cu_zira": (2.4, 2.5, (1350, 1050)),
    "pan": (1.35, 1.35, None),
    "ots": (1.7, 1.75, (2250, 1200)),
}


def zoompan(framing, dur):
    z0, z1, c = FRAMING[framing]
    n = int(round(dur * FPS))
    z = f"{z0}+({z1}-{z0})*on/{n}"
    if c is None:  # horizontal pan across the screen art
        x = f"(iw-iw/zoom)*on/{n}"
        y = "(ih-ih/zoom)/2"
    else:
        x = f"max(0,min(iw-iw/zoom,{c[0]}-iw/zoom/2))"
        y = f"max(0,min(ih-ih/zoom,{c[1]}-ih/zoom/2))"
    return f"zoompan=z='{z}':x='{x}':y='{y}':d={n}:s=1920x1080:fps={FPS}"


FONT = "C\\:/Windows/Fonts/arialbd.ttf"


def lower_third(name, role, start, end):
    box = (f"drawbox=x=90:y=820:w=640:h=150:color=black@0.55:t=fill:enable='between(t,{start},{end})',"
           f"drawbox=x=90:y=820:w=10:h=150:color=0xFFD60A:t=fill:enable='between(t,{start},{end})'")
    t1 = f"drawtext=fontfile='{FONT}':text='{name}':x=125:y=840:fontsize=58:fontcolor=white:enable='between(t,{start},{end})'"
    t2 = f"drawtext=fontfile='{FONT}':text='{role}':x=127:y=912:fontsize=36:fontcolor=0xDDDDDD:enable='between(t,{start},{end})'"
    return f"{box},{t1},{t2}"


def main():
    BUILD.mkdir(parents=True, exist_ok=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    print("drawing artwork ...")
    for name, fn in (("studio", studio), ("city", city), ("screen", screen)):
        save_ppm(fn(), BUILD / f"{name}.ppm")

    print("synthesizing speech ...")
    all_lines = [ln for s in SHOTS for ln in s[4]]
    clips = tts(all_lines)

    # Shot k starts on the output timeline at sum(d_j) - k*T for j < k.
    starts =[sum(s[2] for s in SHOTS[:k]) - k * T for k in range(len(SHOTS))]
    total = sum(s[2] for s in SHOTS) - T * (len(SHOTS) - 1)

    speech = np.zeros(int(total * SR) + SR)
    timeline, li = {"duration": round(total, 3), "shots": [], "lines": []}, 0
    for k, (art, framing, dur, trans, lines) in enumerate(SHOTS):
        t0 = starts[k]
        cur = t0 + (0.9 if k else 0.8)  # first words after the transition settles
        shot_end = t0 + dur - (T if k < len(SHOTS) - 1 else 0.8)
        for spk, text, pause in lines:
            a = clips[li]
            i0 = int(cur * SR)
            speech[i0:i0 + len(a)] += a
            end = cur + len(a) / SR
            if end > shot_end + 0.05:
                print(f"  WARNING: line {li} runs past shot {k} ({end:.2f} > {shot_end:.2f})")
            timeline["lines"].append({"speaker": spk, "start": round(cur, 2), "end": round(end, 2),
                                      "pause_after": pause, "text": text})
            cur = end + pause
            li += 1
        timeline["shots"].append({"index": k, "art": art, "framing": framing, "start": round(t0, 3),
                                  "end": round(t0 + dur, 3), "transition_in": trans})
    speech = speech[: int(total * SR)]
    bed = music(total)
    mix = speech + bed
    mix *= 10 ** (-1.5 / 20) / max(1e-9, np.max(np.abs(mix)))  # peak -1.5 dBFS
    write_wav(BUILD / "mix.wav", mix)
    write_wav(BUILD / "music_only.wav", bed)

    print("rendering shots and transitions ...")
    arts = sorted({s[0] for s in SHOTS})
    inputs, fc = [], []
    for a in arts:
        inputs += ["-i", str(BUILD / f"{a}.ppm")]
    split_counts = {a: sum(1 for s in SHOTS if s[0] == a) for a in arts}
    for ai, a in enumerate(arts):
        outs = "".join(f"[{a}{i}]" for i in range(split_counts[a]))
        fc.append(f"[{ai}:v]split={split_counts[a]}{outs}")
    used = {a: 0 for a in arts}
    for k, (art, framing, dur, _, _) in enumerate(SHOTS):
        lab = f"{art}{used[art]}"
        used[art] += 1
        extra = ""
        if framing == "wide":
            extra = "," + lower_third("ZIRA", "Host", 0.8, 5.5)
        elif framing == "cu_david":
            extra = "," + lower_third("DAVID", "Toolmaker", 0.8, 5.0)
        fc.append(f"[{lab}]{zoompan(framing, dur)},format=yuv420p,setsar=1{extra}[s{k}]")
    prev = "s0"
    for k in range(1, len(SHOTS)):
        off = sum(s[2] for s in SHOTS[:k]) - k * T
        fc.append(f"[{prev}][s{k}]xfade=transition={SHOTS[k][3]}:duration={T}:offset={off:.3f}[x{k}]")
        prev = f"x{k}"
    # show logo, light sensor noise for a camera feel
    fc.append(f"[{prev}]drawtext=fontfile='{FONT}':text='THE WORKSHOP':x=w-tw-60:y=50:fontsize=40:"
              f"fontcolor=white@0.8,noise=alls=5:allf=t,format=yuv420p[v]")
    script = BUILD / "filter.txt"
    script.write_text(";\n".join(fc), encoding="utf-8")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *inputs, "-i", str(BUILD / "mix.wav"),
           "-/filter_complex", str(script), "-map", "[v]", "-map", f"{len(arts)}:a",
           "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-r", str(FPS),
           "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}", "-movflags", "+faststart", str(OUT)]
    subprocess.run(cmd, check=True)
    (ROOT / "samples" / "sample_timeline.json").write_text(json.dumps(timeline, indent=2), encoding="utf-8")
    print(f"wrote {OUT} ({total:.2f} s); ground truth: samples/sample_timeline.json")


if __name__ == "__main__":
    main()
