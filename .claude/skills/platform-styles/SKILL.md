---
name: platform-styles
description: Reference for the editing style of each platform (YouTube, podcast, gaming, Shorts/Reels/TikTok) and how to change it in config/presets.json. Use when the user asks to change the look, pacing, captions or loudness, or adds a new client style.
---

# Platform styles

All style lives in `config/presets.json`. Edit values there; no code changes needed.

| Type | Frame | Cuts (`silence_cut`) | Captions | Loudness |
|---|---|---|---|---|
| youtube | 1920x1080 @30 | -35 dB, cut pauses > 0.6s, 0.15s padding | off (use `--captions`) | -14 LUFS |
| podcast | 1920x1080 @30 | -38 dB, pauses > 1.2s, 0.3s padding (natural) | off | -16 LUFS |
| gaming | 1920x1080 @60 (30 if source is 30) | -45 dB, dead air > 3s only | off | -14 LUFS |
| reels | 1080x1920 @30, blurred background | -33 dB, pauses > 0.35s (fast pacing) | on, 3 words, yellow active word | -14 LUFS |

## Knobs
- **Pacing**: `silence_cut.min_silence` (lower = more cuts), `padding` (lower = snappier), `threshold_db` (higher, e.g. -30 = more counts as silence).
- **Fillers**: `remove_fillers` + the `_fillers` word list (add "matlab", "basically" etc. per client if wanted).
- **Captions**: `captions.enabled`, `style` (`reels` = big centred pop words, `bottom` = classic subtitles), `words_per_chunk`.
- **Reframe**: `fit` (bars), `crop` (fill, cuts edges), `blur` (fill with blurred copy — best for 16:9 → 9:16).
- **Quality**: `video.crf` (lower = better/larger; 18 = near-lossless), `video.preset`.
- **QC limits**: `qc.max_silence`, `max_black`, `max_freeze`.

## Adding a client-specific style
Copy a block, e.g. `"reels"` → `"reels_clientA"`, then add the name to `TYPES` in `engine/presets.py`
and to the `input/` folders. Tell the user which values you changed.
