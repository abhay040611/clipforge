# Integration Report — Claude Code Editing Engine inside ClipForge

_Audit date: 2026-11-27 · Machine: Windows 11, RTX 3050 6 GB Laptop GPU (driver 610.88), FFmpeg 9.1, Python 3.12.10_

> ## Round 2 update (later on 2026-11-27) — supersedes the verdict below
>
> **Final regression suite: 18/18 tests + watch folder PASS** on the final code (15 in the main run, the last 3
> resumed in a separate window after a session restart killed them; the code did not change in between).
>
> **New since round 1, all tested:**
> | Item | Result |
> |---|---|
> | **Real camera footage** (38 s vertical Hinglish clip, copy of a file in Downloads) | Reels + YouTube QC PASS; loudness -13.9 LUFS |
> | **Hindi transcription** | `large-v3-turbo` + `--language hi`: readable Devanagari. Found: turbo auto-detect *translated* Hinglish to English, so the small model now detects the language first (hi 100%, en 100% verified) |
> | **Hindi captions render** (Devanagari) | PASS, checked on a frame; subtitle sync median 10 ms (timing-only check, calibrated with shifted-caption controls) |
> | **30-minute video** (1820 s source, 336 cuts) | QC PASS; found + fixed: ffmpeg cannot parse >~100-150 flat cut terms → grouped expression (tested to 5000 cuts) |
> | **Caption drift on long videos** | Found: +30 → -140 ms over 30 min (captions used un-rounded cuts). Fixed: cuts snapped once for captions + render. Now +10/+10/+10/+20 ms per quarter |
> | **Per-output plan files** | Found: same video edited for 2 platforms overwrote `edit_plan.json`/`captions.ass`. Fixed: `edit_plan_<tag>.json`, `captions_<tag>.ass` |
> | **`install.ps1`** | Fixed (no longer installs ClipForge's `requirements.txt` into system Python; adds CUDA libs on NVIDIA PCs and the Resolve script); ran OK, exit 0, PyAV in both envs untouched |
> | **Fresh environment** | New empty venv + only `requirements-engine.txt` + CUDA libs → GPU edit QC PASS |
> | **Engine inside ClipForge `.venv`** | Works, CPU fallback (`small`), QC PASS |
> | **DaVinci Resolve export** (`.fcpxml` + `.srt` beside every MP4) | 9 timelines validated: clip count = cut count, cut points identical, contiguous, length = MP4 (±1 frame; 336 clips on the 30-min video), source link resolves |
> | **Resolve menu script** (Workspace > Scripts > Utility > ClipForge Import Latest Edit) | Installed. **UNCONFIRMED**: on-screen import test blocked by another app's window; free Resolve cannot be scripted from outside |
> | **Beginner launchers** (`Edit My Video.bat`, `Auto Mode.bat`, `Setup or Repair.bat`) | All run: drag-drop path with spaces, Windows PowerShell 5.1 + PowerShell 7, YouTube/Podcast/Reel/Shorts menu options |
> | **Final measurements** | A/V sync worst 1 ms (30/60 fps, reels), 3.4 ms over 50 cuts; subtitles median 10 ms everywhere; 23/23 MP4 exports PASS |
>
> **Still UNCONFIRMED:** Resolve importing the timeline on screen (needs one click by you); Claude Code loading the 4
> engine skills (start a new session to check). Two outputs have true peak -1.4 / -1.0 dBFS vs the strict -1.5
> ceiling (inside QC's +0.5 dB tolerance).
>
> **Verdict:** every required automated test passes on the final code, including real footage and a 30-minute video.
> Not called production-ready until the Resolve import is confirmed by hand.

_Round 1 verdict (kept for history):_ **every required automated test PASSES. The engine is NOT yet called production-ready**, because two things
are still unconfirmed: it has never processed real camera/phone footage, and Claude Code has not yet loaded the 4
restored engine skills in a live session (see UNCONFIRMED).

All numbers below come from test runs and measurements in this audit. Raw evidence is in `samples\audit\`:
`run_log.txt` (full suite log), `sync_results.jsonl`, `export_results.jsonl`, plus every output's `.qc.json` in `output\<type>\`.

---

## Summary

| Area | Result |
|---|---|
| Engine files copied (15/15) | PASS |
| Claude skills present and valid (19/19) | PASS on disk · loading of 4 engine skills UNCONFIRMED |
| Python dependencies + `pip check` (system + `.venv`) | PASS |
| CUDA transcription on RTX 3050 | PASS |
| 4 editing profiles (YouTube, podcast, gaming, reels) | PASS |
| Automatic Shorts + Claude-picked Shorts | PASS |
| YouTube long-form (4.4 min source) | PASS |
| A/V sync 30fps, 60fps, reels, 50 cuts | PASS |
| Subtitle sync vs fresh transcription | PASS |
| Final MP4 exports (17/17) | PASS |
| Loudness + true peak (17/17) | PASS |
| Watch-folder automation | PASS |
| ClipForge files preserved / engine workspace isolated | PASS |
| Real footage, Hindi, 30 min+ videos, fresh install | UNCONFIRMED (not tested) |

---

## PASS — tested and working

### 1. Engine files copied
All 15 files present in `C:\Users\Abhay\clipforge`, with every earlier fix included (checked by content):
`engine\` (10 files), `config\presets.json`, `scripts\install.ps1`, `CLAUDE.md`, `ENGINE_README.md`, `PROJECT_STATUS.md`.

### 2. Claude skills: 19/19 valid
Each has a `SKILL.md` with frontmatter whose `name` matches its folder and a non-empty `description`:
`ffmpeg-skill`, 14 × `remotion-*` (ClipForge), plus `edit-video`, `make-reels`, `quality-check`, `platform-styles` (engine).
The 4 engine skills were **missing after the move** (the app does not copy `.claude` folders), so they were recreated
from their original content in this audit.

### 3. Dependencies
| | System Python (engine) | `.venv` (ClipForge) |
|---|---|---|
| faster-whisper | 1.2.1 | 1.2.1 |
| ctranslate2 | 4.9.1 | 4.9.1 |
| av (PyAV) | 19.0.2 | 15.1.0 (pinned) |
| numpy | 2.5.5 | 2.5.5 |
| nvidia-cublas-cu12 / nvidia-cudnn-cu12 | 12.9.2.10 / 9.28.1.4 (installed in this audit) | not installed |
| `pip check` | No broken requirements | No broken requirements |

### 4. CUDA transcription
`ctranslate2.get_cuda_device_count()` = 1; CUDA compute types include float16. Every transcription in the final
suite logged **`Transcribed on GPU (CUDA float16)`** (8 runs). Example: a 28 s clip transcribed in 7 s end to end,
including model load. CPU fallback is still in the code.

### 5–8. Editing profiles, Shorts, long-form (final regression suite, all on fresh outputs)

| Test | Source | Result | Cut | Time |
|---|---|---|---|---|
| YouTube | 66 s talk, 1080p30 | QC PASS | 42% removed | 18 s |
| Podcast | ClipForge sample copy, 28 s | QC PASS | 31% | 10 s |
| Gaming | 40 s, 1080p60, 6 s dead air | QC PASS, 60fps kept | 13% (dead air) | 16 s |
| Reels (Shorts, blur) | 66 s talk | QC PASS, 111 caption events | 49% | 20 s |
| Reels (TikTok, crop) | 66 s talk | QC PASS | 49% | 10 s |
| Vertical source → YouTube (blur) | 1080x1920 | QC PASS | 42% | 23 s |
| YouTube long-form + captions | 261 s | QC PASS, 64 caption events | 42% | 93 s |
| Auto Shorts (`--count 3 --auto`) | 261 s | 3/3 QC PASS | ~49% each | 137 s |
| Claude-picked Shorts (`--clips-file`) | 261 s | 2/2 QC PASS | 42–49% | 35 s |
| Watch folder | dropped into `input\podcast\` | QC PASS, moved to `input\_done\` | | |

### 9. Audio/video and subtitle synchronization (measured)
**A/V sync method:** test clips with a white flash and a 1 kHz beep at the same instants, run through the engine, then
every beep onset in the output audio is compared with every flash onset in the output video. The method was
validated on the untouched sources first (0 ms offset).

| Test | Cuts | Beeps / flashes found | Worst offset | Limit |
|---|---|---|---|---|
| 30fps → YouTube | 12 | 12 / 12 | 0.8 ms | 33 ms (1 frame) |
| 60fps → gaming | 5 | 12 / 12 | 1.0 ms | 17 ms |
| 30fps → reels (blur, 9:16) | 12 | 12 / 12 | 1.0 ms | 33 ms |
| **2-minute clip, 50 cuts** → YouTube | 50 | 50 / 50 | **3.4 ms** drift vs source | 45 ms |

**Subtitle sync method:** each output was transcribed again from scratch (GPU), and every caption's start time was
compared with when its word is actually spoken in the output.

| Output | Captions matched | Median | 95th percentile |
|---|---|---|---|
| Reels (word-by-word) | 111 / 111 | 20 ms | 70 ms |
| YouTube long-form (7-word subtitles) | 64 / 64 | 50 ms | 100 ms |
| Short 1 (Claude-picked) | 68 / 68 | 20 ms | 80 ms |
| Short 2 (Claude-picked) | 67 / 68 | 20 ms | 60 ms |

One long-form caption showed 1.55 s. Inspection showed a **measurement artifact**: the caption starts with "a", and
the matcher paired it with an earlier "a" in the transcript. It is not a caption error.

### 10. Final MP4 exports: 17/17 PASS
Every file: H.264, yuv420p, AAC 48 kHz, `+faststart` (moov before mdat), full decode with zero errors, and audio and
video stream lengths within 0.1 s of each other.

| Profile | Files | Loudness (target) | True peak (ceiling) |
|---|---|---|---|
| YouTube | 5 | -14.6 to -14.7 (-14) | -2.0 to -2.5 (-1.5) |
| Podcast | 2 | -15.9 (-16) | -2.5 (-1.5) |
| Gaming | 2 | -14.0 to -14.3 (-14) | -4.8 to -9.1 (-1.0) |
| Reels / Shorts | 8 | -13.9 to -14.6 (-14) | -1.5 to -2.0 (-1.0) |

All within ±1.5 LU of target, and every true peak is under its strict ceiling (no file needed QC's +0.5 dB tolerance).

---

## Bugs found and fixed during this audit

| # | Bug | Evidence before | Fix | Evidence after |
|---|---|---|---|---|
| A | **Loudness 2–4 LU too quiet on speech** (known bug #3, worse than estimated) | YouTube -15.9, reels -15.6, long-form failed QC after auto-fix | Replaced single-pass loudnorm with measured gain: audio-only passes find the gain, then compressor + gain + fast limiter (`render.py: tune_loudness`). Gaming skips the compressor. | All 17 outputs within target |
| B | **A/V drift across cuts**: audio selected in ~21 ms packets | 30fps: 26 → 198 ms drift over 12 cuts, 1 beep lost | `asetnsamples=n=8` before `aselect` (sample-accurate cuts) | 0.8 ms; 3.4 ms over 50 cuts |
| C | **Video lost a frame per cut**: float error at frame-aligned cut points | 33 ms steps of drift | Video select window shifted half a frame | Included in B's result |
| D | **Engine and ClipForge shared `work\<name>\`** (known bug #6, worse than documented: both write `transcript.txt`) | Confirmed from file listings | Engine now uses `work\engine\<name>\`; docs and skills updated | `work\` holds only `engine\` plus ClipForge's folders |
| E | **GPU transcription unavailable** (`cublas64_12.dll` missing) | CPU fallback every run | Installed `nvidia-cublas-cu12` + `nvidia-cudnn-cu12`; engine adds their DLL folders automatically | 8/8 runs on GPU |
| F | Missing engine skills after the move | 15/19 skills | Recreated the 4 skill folders | 19/19 valid |

Also fixed during the audit: a variable-name clash introduced by fix C (the half-frame variable overwrote the output
height). It was caught by QC on the first re-test and fixed before the final suite.

---

## Known bugs from PROJECT_STATUS.md — checked

| # | Bug | Status | Evidence |
|---|---|---|---|
| 1 | PyAV 16+ breaks faster-whisper's `decode_audio` | **Still present upstream, worked around** | System `av` 19.0.2: `decode_audio` raises `TypeError: metadata_errors`. The engine bypasses it; 8 GPU transcriptions OK. `.venv` (`av` 15.1.0): `decode_audio` OK |
| 2 | AAC encoder hang at 192k | **UNCONFIRMED (could not reproduce)** | Default and fast coders both finished in 7 s on the exact engine filter. The engine keeps `-aac_coder fast` and the render timeout as protection |
| 3 | Loudness lands under target | **FIXED** (bug A) | 17/17 within target |
| 4 | Basic highlight auto-pick | **Still a limitation** | Auto-pick produced 3 valid clips at evenly spaced positions. Claude-picked clips work via `--clips-file` |
| 5 | Caption fonts | **OK** | `ariblk.ttf`, `arial.ttf`, `arialbd.ttf` present |
| 6 | Shared `work\` folder | **FIXED** (bug D) | |
| 7 | No pre-approved commands for Claude | **Still open, by design** | `.claude\settings.json` does not exist. Not created: changing Claude's permissions is your decision (see below) |
| 8 | Deep paths break ctranslate2 | **OK here** | Project path is 24 characters, `LongPathsEnabled=1` |

---

## FAIL

**None** in the final regression suite or measurements.

---

## UNCONFIRMED (not tested; required before calling it production-ready)

| Item | Why it matters | How to confirm |
|---|---|---|
| **Real camera / phone footage** | All tests used generated video + Windows TTS speech. Real audio (room noise, music, mic hiss, variable frame rate phones) can change cut and loudness behaviour | Run `python -m engine edit <real video> --type youtube`, check QC, watch the result |
| **Claude Code loading the 4 engine skills** | They are valid on disk, but this session's skill list was built before they were restored | Start a new Claude Code session in `C:\Users\Abhay\clipforge` and check that `edit-video`, `make-reels`, `quality-check`, `platform-styles` are listed |
| Hindi / Hinglish transcription quality | Only English speech tested | `--language hi`; consider `--model medium` |
| Videos 30 min+ | Longest test source was 4.4 min | One real long podcast |
| `scripts\install.ps1` on a fresh machine | Never executed; deps were installed by hand | Run on a clean PC/VM |
| Engine inside ClipForge's `.venv` | Only system Python tested; `.venv` has no CUDA libraries | Not needed if you run the engine with system Python |
| AAC hang (bug 2) | Seen once, not reproducible | Protection stays in place |

---

## Preservation and isolation

- **Not modified by this audit:** `README.md`, `requirements.txt`, `requirements.lock.txt`, `clipforge.config.json`,
  `clipforge.py`, `scenedetect_gradual.py`, `remotion\`, `tools\`, ClipForge's 15 skills.
  - Note: `README.md`, `clipforge.py` and `clipforge.config.json` show modification times of 12:20–12:43 today. That
    happened while a separate ClipForge run was active, not through this audit.
- **Original videos untouched:** `samples\test_input.mp4` (24,805,831 bytes), `samples\narration.wav`,
  `input\sample_test.mp4`. All tests ran on copies in `samples\audit\`.
- **Engine workspace isolated:** `work\engine\`, `output\<type>\`, `input\<type>\`. ClipForge's `work\test_input\` and
  `work\sample_test\` were not touched.
- **Files changed by this audit:**
  - `engine\render.py`, `engine\transcribe.py`, `engine\util.py`, `engine\__main__.py`
  - `config\presets.json` (gaming: `"compress": false`)
  - path updates in `CLAUDE.md`, `ENGINE_README.md`, `PROJECT_STATUS.md`
  - the 4 recreated skills
  - new: `samples\audit\` (test media + scripts) and `INTEGRATION_REPORT.md`
- **Test leftovers you can delete any time:**
  - `output\<type>\audit_*`
  - `work\engine\audit_*`
  - `input\_done\audit_watch.mp4` (a copy of the podcast sample)

---

## Your decision: pre-approving engine commands (bug 7)

Claude Code currently asks before each `python -m engine` command. To skip those prompts, add this yourself as
`C:\Users\Abhay\clipforge\.claude\settings.json` (it was not created automatically, because it changes what Claude may
run without asking):

```json
{
  "permissions": {
    "allow": ["PowerShell(python -m engine *)", "PowerShell(ffprobe *)"]
  }
}
```

---

## Re-running this audit

```powershell
powershell -ExecutionPolicy Bypass -File samples\audit\make_audit_media.ps1
powershell -ExecutionPolicy Bypass -File samples\audit\run_audit.ps1
python samples\audit\analyze.py avsync output\youtube\audit_sync30_youtube.mp4
python samples\audit\analyze.py avsync_rel samples\audit\audit_synclong.mp4 output\youtube\audit_synclong_youtube.mp4
python samples\audit\export_table.py
```
