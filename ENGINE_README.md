# Claude Code Editing Engine

Automatic video editing for **YouTube, Podcasts, Gaming and Reels/Shorts/TikTok**, driven by Claude Code,
with a **final quality check on every output**.

Raw video in → silence & filler cuts → reframe (16:9 / 9:16) → captions → loudness → encode → **QC** → output.

---

## 1. Installation (Windows)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

What it installs:
- Python 3.12 and FFmpeg (via winget, if missing)
- `faster-whisper` + numpy from `requirements-engine.txt` (speech-to-text for captions and filler removal,
  works with Hindi/English/Hinglish)
- on PCs with an NVIDIA GPU: CUDA 12 cuBLAS + cuDNN 9 (~1 GB) for GPU transcription

It installs into system Python and does not touch ClipForge's `.venv` or `requirements.txt`. The first
transcription downloads the whisper models (`small`, plus `large-v3-turbo` on GPU).

Manual equivalent:

```powershell
winget install -e --id Gyan.FFmpeg
pip install -r requirements-engine.txt
pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"   # NVIDIA GPU only
```

Without `faster-whisper` the engine still works (silence cuts, reframe, loudness, QC), just no captions or filler removal.

---

## 2. Use it

**With Claude Code (recommended):** open this folder in Claude Code and just talk:
> "input/podcast/ep12.mp4 edit karo, phir 5 shorts bhi bana do"

Claude follows `CLAUDE.md` (the master prompt) and the skills in `.claude/skills/`.

**Directly:**

```powershell
python -m engine edit raw.mp4 --type youtube
python -m engine edit raw.mp4 --type podcast --captions
python -m engine edit gameplay.mp4 --type gaming
python -m engine edit clip.mp4 --type reels --platform instagram
python -m engine clips podcast.mp4 --count 5 --auto      # auto-pick shorts from a long video
python -m engine qc output\youtube\raw_youtube.mp4 --type youtube
```

**Fully automatic (watch folder):**

```powershell
python -m engine watch --reels 3
```

Drop files into `input\youtube`, `input\podcast`, `input\gaming` or `input\reels`. Each one gets edited and
QC-checked, and long videos also get 3 Shorts. Finished sources move to `input\_done` (or `input\_failed`).

---

## 3. Folder structure

```
.
├── CLAUDE.md                  # master prompt: Claude's role, workflow, rules
├── .claude/
│   └── skills/
│       ├── edit-video/        # edit any video for a platform
│       ├── make-reels/        # Claude picks viral moments -> clips.json -> Shorts
│       ├── quality-check/     # what each QC failure means + how to fix it
│       └── platform-styles/   # style reference + how to tune presets
├── config/presets.json        # ALL platform styles (pacing, captions, loudness, size, QC limits)
├── engine/
│   ├── __main__.py            # CLI: edit | clips | transcribe | qc | watch
│   ├── transcribe.py          # faster-whisper, word timestamps -> transcript.json/.txt
│   ├── cut.py                 # silence detection + filler removal -> keep ranges
│   ├── captions.py            # styled .ass captions (reels pop-words / bottom subtitles)
│   ├── render.py              # one-pass ffmpeg: cut, reframe, captions, loudnorm, x264
│   ├── highlights.py          # auto-pick best moments (energy + speech + hook words)
│   ├── qc.py                  # final quality check
│   ├── presets.py, util.py
├── scripts/install.ps1
├── input/<type>/              # raw footage (watch folders)
├── work/engine/<video>/           # transcript, cut plan, captions, clips.json
└── output/<type>/             # final .mp4 + thumbnail .jpg + .qc.json report
```

---

## 4. Architecture

```
            ┌──────────── Claude Code (CLAUDE.md + skills) ─────────────┐
            │  picks type · chooses reel moments · reads QC · fixes     │
            └───────────────────────────┬───────────────────────────────┘
                                        │ python -m engine ...
 raw video ─► transcribe ─► cut plan ─► captions ─► render ─► QC ──PASS──► output/
             (whisper)    (silence +   (.ass on    (ffmpeg     │
                           fillers)     new time)   1 pass)    └─FAIL─► auto-fix loudness
                                                                         └► Claude fixes (skill)
```

- **One-pass render**: cutting, reframing, captions and loudness happen in a single ffmpeg run (no quality loss
  from re-encoding). Cut points snap to the frame grid so audio never drifts out of sync.
- **Captions on the edited timeline**: word times are remapped through the cut plan; cut-out words and fillers never appear.
- **QC checks**: streams, resolution, fps, duration/platform limit, loudness (EBU R128), true peak, black frames,
  frozen video, dead air, captions. A FAIL is never delivered; loudness is auto-corrected once.

---

## 5. Platform styles (defaults)

| Type | Output | Pacing | Captions | Loudness |
|---|---|---|---|---|
| YouTube | 1920x1080 30fps | cut pauses > 0.6s | optional | -14 LUFS |
| Podcast | 1920x1080 30fps | cut pauses > 1.2s (natural) | optional | -16 LUFS |
| Gaming | 1920x1080 60fps | only dead air > 3s | optional | -14 LUFS |
| Reels/Shorts | 1080x1920 30fps, blurred bg | cut pauses > 0.35s | 3-word pop captions | -14 LUFS, ≤60/90s |

Change anything in `config/presets.json`.
