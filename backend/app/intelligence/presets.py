"""The 10 ClipForge AI presets: what each one looks for when selecting moments.

Editing rules for each preset (captions, pacing, zooms, music) are added to the same records in Phase 6.
Weights are relative importance of the 10 score dimensions; they are normalised when the total is computed.
"""
from __future__ import annotations

DIMENSIONS = ("hook_strength", "curiosity", "emotional_intensity", "information_value", "storytelling",
              "context_completeness", "retention", "shareability", "replay", "ending_strength")
CATEGORIES = ("surprising_statement", "strong_opinion", "controversial", "emotional_story", "unexpected_info",
              "educational_insight", "funny", "argument", "powerful_statement", "qa_payoff", "unexpected_conclusion",
              "gameplay_highlight")


def _w(**kw) -> dict:
    base = {d: 1.0 for d in DIMENSIONS}
    base.update(kw)
    return base


PRESETS: dict[str, dict] = {
    "podcast_viral": {"label": "Podcast Viral", "min_s": 20, "max_s": 60, "target_s": 40,
                      "weights": _w(hook_strength=2.0, curiosity=1.6, shareability=1.6, emotional_intensity=1.3,
                                    replay=1.2),
                      "prefer": ("strong_opinion", "surprising_statement", "controversial", "qa_payoff")},
    "business_authority": {"label": "Business Authority", "min_s": 25, "max_s": 75, "target_s": 45,
                           "weights": _w(information_value=2.0, context_completeness=1.6, ending_strength=1.4,
                                         hook_strength=1.4, emotional_intensity=0.6),
                           "prefer": ("educational_insight", "powerful_statement", "unexpected_info")},
    "educational": {"label": "Educational", "min_s": 30, "max_s": 90, "target_s": 55,
                    "weights": _w(information_value=2.2, context_completeness=2.0, curiosity=1.3, ending_strength=1.2,
                                  emotional_intensity=0.5, shareability=0.8),
                    "prefer": ("educational_insight", "unexpected_info", "qa_payoff")},
    "motivational": {"label": "Motivational", "min_s": 20, "max_s": 60, "target_s": 35,
                     "weights": _w(emotional_intensity=2.0, ending_strength=1.8, shareability=1.6, storytelling=1.3,
                                   information_value=0.6),
                     "prefer": ("powerful_statement", "emotional_story")},
    "gaming_highlights": {"label": "Gaming Highlights", "min_s": 10, "max_s": 45, "target_s": 25,
                          "weights": _w(emotional_intensity=2.2, replay=1.8, hook_strength=1.5,
                                        information_value=0.4, context_completeness=0.7),
                          "prefer": ("gameplay_highlight", "funny", "surprising_statement")},
    "interview": {"label": "Interview", "min_s": 25, "max_s": 75, "target_s": 45,
                  "weights": _w(context_completeness=1.8, curiosity=1.5, information_value=1.3, storytelling=1.2),
                  "prefer": ("qa_payoff", "strong_opinion", "emotional_story")},
    "storytelling": {"label": "Storytelling", "min_s": 30, "max_s": 90, "target_s": 60,
                     "weights": _w(storytelling=2.4, emotional_intensity=1.6, ending_strength=1.6,
                                   context_completeness=1.5, information_value=0.6),
                     "prefer": ("emotional_story", "unexpected_conclusion")},
    "documentary": {"label": "Documentary", "min_s": 40, "max_s": 120, "target_s": 75,
                    "weights": _w(information_value=1.8, storytelling=1.7, context_completeness=1.8,
                                  hook_strength=0.8, shareability=0.7),
                    "prefer": ("unexpected_info", "educational_insight", "emotional_story")},
    "news_commentary": {"label": "News Commentary", "min_s": 20, "max_s": 60, "target_s": 40,
                        "weights": _w(information_value=1.6, hook_strength=1.6, shareability=1.4,
                                      context_completeness=1.5),
                        "prefer": ("argument", "strong_opinion", "unexpected_info")},
    "cinematic_reels": {"label": "Cinematic Reels", "min_s": 15, "max_s": 45, "target_s": 25,
                        "weights": _w(emotional_intensity=1.8, ending_strength=1.6, replay=1.6, shareability=1.5,
                                      information_value=0.5),
                        "prefer": ("powerful_statement", "emotional_story", "unexpected_conclusion")},
}


def get(name: str) -> dict:
    if name not in PRESETS:
        raise KeyError(f"unknown preset {name!r}; choose from {', '.join(PRESETS)}")
    return {"name": name, **PRESETS[name]}


def total(scores: dict, preset: dict) -> float:
    """Weighted mean of the 10 dimension scores (0-10), rounded to one decimal."""
    w = preset["weights"]
    s = sum(w[d] * scores[d]["score"] for d in DIMENSIONS)
    return round(s / sum(w.values()), 1)
