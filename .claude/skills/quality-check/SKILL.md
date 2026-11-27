---
name: quality-check
description: Final quality check of an edited video and how to fix each QC failure. Use after every render, when QC reports FAIL or WARN, or when the user asks to check a video before delivery.
---

# Quality check

Run on any file:
```
python -m engine qc "<file>" --type <type> [--platform shorts]
```
The report is also saved next to each output as `<name>.qc.json`.

## What each check means and how to fix it

| Check | Severity | Fix |
|---|---|---|
| `streams` | FAIL | Source has no audio/video. Check the input with ffprobe; re-export the source. |
| `resolution` / `fps` | FAIL | Wrong preset or the gaming 60fps rule. Re-run with the right `--type`. |
| `duration` / `max_duration` | FAIL | Clip too long for the platform: tighten the clip's start/end in clips.json, or use `--platform tiktok` (90s). |
| `loudness` | FAIL | The engine already auto-retries once. If it still fails, the audio is mostly silence or noise: listen, then try `--no-cuts` or change `loudness.target_lufs`. |
| `true_peak` | FAIL | Clipping. Lower `loudness.true_peak` by 0.5 in presets and re-run. |
| `black_frames` | FAIL | Black gap in the source. Find it with the timestamps given, add the range to the cut (trim the clip window) or re-export the source. |
| `frozen_video` | WARN | Static frame (screen share, paused game). OK for podcasts; for reels shorten that part. |
| `dead_air` | WARN | Pause longer than allowed. Make cuts stricter: raise `silence_cut.threshold_db` or lower `min_silence` for that type. |
| `captions` | WARN | No captions: faster-whisper missing (`pip install faster-whisper`) or no speech detected. |

## Rules
- Max 3 fix attempts per file. If still FAIL, stop and tell the user exactly which check and why.
- Never edit `input/` files to make QC pass.
- After QC passes, look at the thumbnail `.jpg` (Read it) for a quick visual sanity check: black, blurry, or wrongly cropped → mention it.
