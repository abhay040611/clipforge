"""Load platform presets from config/presets.json."""
from __future__ import annotations

import copy

from .util import ROOT, read_json

TYPES = ("youtube", "podcast", "gaming", "reels")


def _raw() -> dict:
    return read_json(ROOT / "config" / "presets.json")


def load(video_type: str, platform: str | None = None) -> dict:
    data = _raw()
    if video_type not in TYPES:
        raise SystemExit(f"Unknown type '{video_type}'. Choose from: {', '.join(TYPES)}")
    preset = copy.deepcopy(data[video_type])
    preset["type"] = video_type
    if platform:
        overrides = data.get("_platform_overrides", {}).get(platform)
        if overrides is None:
            raise SystemExit(f"Unknown platform '{platform}'.")
        preset.update(overrides)
        preset["platform"] = platform
    preset["fillers"] = data.get("_fillers", [])
    return preset
