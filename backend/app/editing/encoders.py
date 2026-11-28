"""Video encoder choice for renders: libx264 (CPU, default everywhere) or NVENC (NVIDIA GPU).

VIDEO_ENCODER = x264 | nvenc | auto. "auto" uses NVENC when this machine's ffmpeg can open an NVENC session, else
x264. Settings were chosen by measurement (benchmarks/encoder_quality.py): see TEST_REPORT.md, Phase 11.
A failed NVENC session (driver busy, too many sessions) falls back to x264 for that render; it never fails a job.
"""
from __future__ import annotations

import functools
import subprocess

X264 = ["-c:v", "libx264", "-preset", "medium", "-crf", "20"]
# Chosen by benchmarks/encoder_quality.py (4 real samples, VMAF vs a lossless reference): p4 + hq at cq 31 matches
# x264 medium crf 20 in size (2118 vs 2152 kbps) and quality (VMAF 97.84 vs 97.77, worst sample 97.5 vs 97.3) and
# encodes ~1.6x faster, without using the CPU. Slower presets/lookahead added time but no measurable quality.
NVENC = ["-c:v", "h264_nvenc", "-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "31", "-b:v", "0",
         "-profile:v", "high"]


@functools.cache
def nvenc_available() -> bool:
    """One tiny real encode: proves the encoder, the driver and a free session (cached per process)."""
    try:
        r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2",
                            "-c:v", "h264_nvenc", "-f", "null", "-"], capture_output=True, timeout=30)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def choose(setting: str | None = None) -> str:
    from app.core.config import get_settings
    s = (setting or get_settings().video_encoder).lower()
    if s == "nvenc":
        return "nvenc" if nvenc_available() else "x264"
    if s == "auto":
        return "nvenc" if nvenc_available() else "x264"
    return "x264"


def args(name: str) -> list[str]:
    return NVENC if name == "nvenc" else X264
