"""Editing rules for each of the 10 presets (selection rules live in app.intelligence.presets).

Kept deliberately restrained: few, purposeful punch-ins; captions that stay inside the platform safe zone;
titles only where the format expects them. Everything here becomes plain values in the EDL, so the manual
editor can change any of it per clip.
"""
from __future__ import annotations

OUTPUT_SIZES = {"9:16": (1080, 1920), "1:1": (1080, 1080), "16:9": (1920, 1080), "4:5": (1080, 1350)}
# caption/title vertical position (fraction of height) per aspect: keeps clear of platform UI
SAFE_CAPTION_Y = {"9:16": 0.68, "1:1": 0.80, "16:9": 0.86, "4:5": 0.76}
SAFE_TITLE_Y = {"9:16": 0.13, "1:1": 0.10, "16:9": 0.10, "4:5": 0.10}


def _s(template, wpc, punch_every, punch_scale, title, *, enhance=True, denoise=True, min_pause=0.35,
       remove_fillers=True, lufs=-14.0, music_gain=-20.0, title_s=2.2):
    return {"caption_template": template, "words_per_card": wpc, "punch_every_s": punch_every,
            "punch_scale": punch_scale, "title_card": title, "title_s": title_s, "enhance": enhance,
            "denoise": denoise, "min_pause": min_pause, "remove_fillers": remove_fillers, "target_lufs": lufs,
            "music_gain_db": music_gain}


STYLES: dict[str, dict] = {
    "podcast_viral":      _s("bold_pop", 3, 6.0, 1.12, True),
    "business_authority": _s("clean_subtitle", 6, 12.0, 1.06, True),
    "educational":        _s("clean_subtitle", 7, 10.0, 1.06, True, min_pause=0.45),
    "motivational":       _s("bold_pop", 2, 5.0, 1.15, True, music_gain=-16.0),
    "gaming_highlights":  _s("bold_pop", 3, 4.0, 1.18, False, enhance=False, denoise=False, min_pause=1.0,
                             remove_fillers=False),
    "interview":          _s("karaoke", 5, 9.0, 1.08, True),
    "storytelling":       _s("minimal", 5, 12.0, 1.05, True, min_pause=0.6),
    "documentary":        _s("clean_subtitle", 8, 0.0, 1.0, True, min_pause=0.7, title_s=3.0),
    "news_commentary":    _s("boxed", 4, 8.0, 1.08, True),
    "cinematic_reels":    _s("minimal", 3, 7.0, 1.10, False, music_gain=-18.0),
}


def get(preset: str) -> dict:
    if preset not in STYLES:
        raise KeyError(f"unknown preset {preset!r}")
    return dict(STYLES[preset])
