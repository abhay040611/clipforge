---
name: edit-video
description: Edit a raw video for YouTube, podcast, gaming or reels with the engine (silence/filler cuts, reframe, captions, loudness, QC). Use whenever the user asks to edit, clean up, or prepare a video for a platform.
---

# Edit a video

1. **Pick the type** (ask only if you truly can't tell):
   - `youtube` — talking-head / tutorial / vlog, 16:9, tight jump cuts
   - `podcast` — long conversation, gentle cuts, keeps natural pauses, -16 LUFS
   - `gaming` — keeps 60fps + game audio, only cuts long dead air
   - `reels` — vertical 9:16, max 60–90s, big word-by-word captions
2. **Check the source** quickly:
   ```
   ffprobe -v error -show_entries format=duration:stream=width,height,avg_frame_rate -of compact "<video>"
   ```
3. **Run the edit**:
   ```
   python -m engine edit "<video>" --type <type>
   ```
   Style tweaks the user might ask for:
   - wants subtitles on a long video → `--captions`
   - doesn't want cuts → `--no-cuts`
   - vertical source but YouTube output → `--reframe blur`; full-bleed crop → `--reframe crop`
   - Reels target app → `--platform shorts|tiktok|instagram` (sets max length)
   - Hindi audio misdetected → `--language hi`
4. **QC**: the command prints a QC table and exits non-zero on FAIL. If FAIL → use the `quality-check` skill.
5. **Check the cut ratio** in the log (`Cut plan: ... % removed`):
   - youtube > 45% or podcast > 30% removed → too aggressive; raise `min_silence` for that type in `config/presets.json` and re-run.
   - < 3% removed on a talking video → threshold too strict; raise `threshold_db` (e.g. -35 → -30).
6. **Report**: output path, thumbnail path (`.jpg` beside the video), duration, % removed, QC result.

If a long video should also become Shorts, follow up with the `make-reels` skill.
