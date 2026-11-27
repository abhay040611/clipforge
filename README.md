# ClipForge AI

Local pipeline: long 16:9 video in, captioned 9:16 MP4 out. No cloud, no API keys.

```
scenes ──► transcribe ──► cut ──► audio ──► render 1080x1920 + captions ──► export + check
scdet +    faster-whisper  Silero VAD  EBU R128   Remotion "Vertical"            ffmpeg-skill
gradual    + Silero VAD    + cut.py    loudness.py                               export.py, check.py
```

1. **scenes**: hard cuts from ffmpeg-skill (scdet, frame-exact), plus gradual transitions
   (fades, wipes, slides, dissolves) from `scenedetect_gradual.py`, which compares each frame
   with the frame 0.5 s earlier.
2. **transcribe**: faster-whisper on the GPU (CUDA, falling back to CPU), then words that drifted into
   non-speech are moved back, in order, onto Silero VAD speech regions.
3. **cut**: removes pauses of 0.6 s or more between Silero speech regions. This works under background music,
   where level-based silence detection finds nothing. Every join gets a 4-frame (133 ms) equal-power audio
   crossfade, with the picture cut in the middle of the fade. Bounds are integer frames and samples, so
   picture and sound stay frame-exact. Captions are re-timed through `timemap.json`.
   Setting `cut_crossfade_frames` to 0 goes back to hard cuts via `cut.py`.
4. **audio**: two-pass loudness normalisation to −14 LUFS / −1.5 dBTP.
5. **render**: Remotion, blurred-fill or crop 9:16, word-highlight captions with one sentence per card.
6. **export**: platform preset, then a 13-point platform check.

## Editing your videos

Pick whichever is easiest:

| Way | How |
|---|---|
| **Right-click** | Right-click one or more videos in Explorer, then **Send to → ClipForge** |
| **Drag and drop** | Drop videos (or a whole folder) onto `ClipForge.cmd` |
| **Watch folder** | Double-click `ClipForge Watch.cmd`, leave its window open, and drop videos into `input\clipforge`. Each one is edited, then moved to `input\clipforge\_done` (or `_failed`) |
| **Command line** | `.venv\Scripts\python.exe clipforge.py video1.mp4 video2.mov D:\folder --platform shorts` |

Results go to `output\clipforge\<name>_<platform>.mp4`. Each video's details (transcript, cuts, captions,
loudness, platform check) are in `work\clipforge\<name>\report.json`. Exit code 0 means everything passed,
2 means a platform check failed (the video is still written), and 1 means a video failed.

Options (also settable in `clipforge.config.json`):

| Flag | When to use it |
|---|---|
| `--language hi` | Speech isn't English. Auto-detect can mistake Hindi or Hinglish for English and translate instead of transcribe |
| `--no-captions` | The source already has burned-in captions |
| `--caption-y 250` | Move captions to the top (default 1340, below the picture) |
| `--layout crop` / `blur` | Default `auto`: landscape uses `blur` (the whole frame over a blurred fill), portrait uses `crop` |
| `--platform shorts` | ffmpeg-skill export preset: `reels` (default), `shorts`, `tiktok`… |

What happens with unusual sources (tested on real recordings):
- **No speech or silent audio:** the video is kept whole, nothing is cut, loudness is left alone, and the
  platform check flags the silent audio.
- **No audio track:** a silent track is added so every stage still runs.
- **Already vertical:** `crop` fills the 9:16 frame.
- **Odd or variable frame rates** (120 fps captures, phone VFR): converted to constant frame rate before cutting.

## Layout

| Path | What |
|---|---|
| `clipforge.py` | Orchestrator: the 6 stages, batch mode, `--watch` |
| `ClipForge.cmd` / `ClipForge Watch.cmd` | Drag-and-drop / Send To launcher, and the watch-folder launcher |
| `%APPDATA%\Microsoft\Windows\SendTo\ClipForge.lnk` | The right-click Send To entry; delete it to remove the menu item |
| `tools/verify_sample.py` | Checks a run on the sample against ground truth; exits 1 on failure |
| `remotion/` | Remotion 4.0.547 project: `Vertical.tsx` (blur/crop 9:16), `AnimatedCaptions.tsx` (word highlight + pop) |
| `.claude/skills/ffmpeg-skill/` | kajisho5/ffmpeg-skill 4.17.0, project-local (scripts are Python stdlib only) |
| `.claude/skills/remotion-*/` | Official remotion-dev/skills (14 skills, docs only) |
| `scenedetect_gradual.py` | Gradual-transition detector (lagged frame difference + colour histogram) |
| `tools/make_sample_60s.py` | Builds `input/sample_test.mp4`: a 60 s talk-show sample (see below) |
| `tools/make_test_clip.ps1` | Builds `samples/test_input.mp4`: a 28 s clip with hard cuts and clean speech |
| `requirements.txt` / `requirements.lock.txt` | Python deps (exact pins in the lock file) |

## Setup from scratch

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
cd remotion; npm ci; cd ..
```

Requires FFmpeg 6.1+ on PATH (tested with 9.1), Python 3.12 and Node 24.

## Windows notes (found while testing)

- **Keep the project on a short path.** ctranslate2 (faster-whisper's engine) fails to load its DLL from
  deep folders ("The filename or extension is too long"). `C:\Users\Abhay\clipforge` works.
- **PyAV is pinned to 15.1.0.** faster-whisper 1.2.1 passes `metadata_errors=` to `av.open`, which PyAV 16+ removed.
- **GPU (RTX 3050 6 GB):** the CUDA 12 cuBLAS and cuDNN DLLs are loaded from clip-tools' venv
  (`cuda_dll_dirs` in the config) rather than installing a second 1.9 GB copy. If those files go away,
  transcription falls back to CPU int8 and logs why. To make ClipForge self-contained, install
  `nvidia-cublas-cu12 nvidia-cudnn-cu12` into `.venv`; they're picked up automatically.
- **Remotion pixel format:** renders are forced to `yuv420p` / BT.709. Remotion's default is full-range
  `yuvj420p`, which Reels and iOS reject.
- The Whisper model is reused from `C:\Users\Abhay\clip-tools\models\large-v3-turbo`, so nothing is downloaded twice.

## Test sample and measured results

`tools/make_sample_60s.py` makes everything locally, with nothing downloaded: numpy-drawn artwork (a studio set
with two presenters, a city exterior, an editor screen), six camera framings (push-in, wide, two close-ups, a pan, an
over-the-shoulder shot), five xfade transitions, three Windows TTS voices for the dialogue, and a synthesized
music bed at about −27 dBFS. The true time of every shot and line is written to `samples/sample_timeline.json`.

Results on that sample, 2026-11-27, measured against `sample_timeline.json`:

| Stage | Result |
|---|---|
| Transcription | 109/109 words, 0% WER; GPU 8.8 s vs CPU 26–36 s for 60 s of audio |
| Caption timing | phrase starts: mean error 68 ms, worst 139 ms (raw Whisper: mean 740 ms, worst −5.46 s) |
| Scene detection | 5/5 gradual transitions, within 0.3 s, no false detections |
| Automatic cuts | 60.0 s → 40.50 s; re-transcribing the output still gives 0% WER, so no speech was clipped |
| Smooth joins | level jump at the 14 joins: median 1.2 dB / worst 4.5 dB (hard cuts: 3.0 / 12.5 dB); no clicks |
| A/V sync | audio within 0.1 ms of the time map; a frame-number test video gave 0 of 1215 frames wrong |
| Audio | −19.7 → −14.0 LUFS, true peak −1.0 dBTP in the delivered file |
| Final MP4 | 1080x1920, H.264 High yuv420p BT.709, 30 fps CFR, AAC-LC 48 kHz stereo; 0 of 13 Reels checks failed |

To reproduce: run the pipeline on `input\sample_test.mp4`, then `.venv\Scripts\python.exe tools\verify_sample.py`.

## Known limitations

- **Little real footage tested so far.** Tested on three real recordings (2026-11-27): a silent 47.7 s screen
  recording, a silent 120 fps Chrome capture, and an already-edited 38 s vertical podcast clip with speech.
  Pause cutting hasn't yet been tested on a raw real recording with natural pauses.
- **Burned-in captions aren't detected.** If the source already has text, use `--no-captions` or `--caption-y`.
- **Language auto-detect can be wrong.** On the podcast clip (Hindi subtitles on screen) Whisper said English
  with 93.7% confidence. Pass `--language` when you know it. Devanagari captions haven't been rendered yet.
- **Screen recordings over-detect scenes.** Scrolling counts as a hard cut (30 on the screen recording).
  It's harmless, since scene changes don't drive edits yet.
- **Music is crossfaded, not re-flowed.** Joins are smooth, but the music still skips ahead by the length of
  each removed pause. Fixing that would need the music on a separate track.
- **No speaker labels.** Captions don't say who is speaking (no diarisation).
- **GPU depends on clip-tools** for the CUDA DLLs (see Windows notes).
- **One unexplained render crash.** A Remotion render failed once at 12:34 on 2026-11-27, while another tool was
  encoding several videos in this folder at the same time. The rerun passed, and the next failure will
  write its full log to `work/<name>/render_error.log`.
- **Scene changes aren't used for editing yet.** They're detected and reported but don't drive cut choices or framing.
  The crop layout is a fixed centre crop with no subject tracking.
- **Burned-in captions only.** No subtitle track is muxed, which is the one platform-check warning.
- **yt-dlp download path untested end to end.** It's installed and imports cleanly.

## Shared folder

This folder also contains a separate FFmpeg editing engine (`engine/`, `config/`, `CLAUDE.md`,
`ENGINE_README.md`, `PROJECT_STATUS.md`). It shares `input/`, `output/` and `work/`, but neither
pipeline imports the other.

## Licensing

Remotion is free for individuals and companies of up to 3 people; larger companies need a company
license (see the `remotion-license` skill). Renders pass `--is-production=false` until
`remotion_production` is set to `true` in the config.
