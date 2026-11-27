"""Shared helpers: running ffmpeg/ffprobe, paths, logging."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "work"
OUTPUT = ROOT / "output"
INPUT = ROOT / "input"

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}


def log(msg: str) -> None:
    print(f"[engine] {msg}", flush=True)


def need(tool: str) -> str:
    path = shutil.which(tool)
    if not path:
        sys.exit(f"ERROR: '{tool}' not found on PATH. Run scripts/install.ps1 first.")
    return path


# Optional replacement for run(), installed by a host such as the ClipForge AI worker to report progress and to kill
# commands on cancel. Same signature and return type as run(). None (the default) = the CLI behaviour below.
RUN_HOOK = None


def run(cmd: list[str], cwd: Path | None = None, timeout: float | None = None) -> subprocess.CompletedProcess:
    """Run a command. Raises with stderr tail on failure."""
    if RUN_HOOK is not None:
        return RUN_HOOK([str(c) for c in cmd], cwd=cwd, timeout=timeout)
    proc = subprocess.run(
        [str(c) for c in cmd],
        cwd=str(cwd) if cwd else None,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-25:])
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(map(str, cmd[:6]))} ...\n{tail}")
    return proc


def ffmpeg(args: list, cwd: Path | None = None, timeout: float | None = None) -> subprocess.CompletedProcess:
    return run([need("ffmpeg"), "-hide_banner", "-nostdin", "-y", *args], cwd=cwd, timeout=timeout)


def probe(path: Path) -> dict:
    proc = run([need("ffprobe"), "-v", "error", "-print_format", "json",
                "-show_format", "-show_streams", str(path)])
    return json.loads(proc.stdout)


def media_info(path: Path) -> dict:
    """Compact summary: duration, width, height, fps, has_audio."""
    data = probe(path)
    info = {"duration": float(data["format"].get("duration", 0)), "has_audio": False,
            "has_video": False, "width": 0, "height": 0, "fps": 0.0}
    for s in data["streams"]:
        if s["codec_type"] == "video" and not info["has_video"]:
            info["has_video"] = True
            info["width"], info["height"] = int(s["width"]), int(s["height"])
            num, den = s.get("avg_frame_rate", "0/1").split("/")
            info["fps"] = round(float(num) / float(den), 3) if float(den) else 0.0
        elif s["codec_type"] == "audio":
            info["has_audio"] = True
    # Usable length = where both picture and sound exist (streams can end at different times)
    stream_durs = [float(s["duration"]) for s in data["streams"]
                   if s["codec_type"] in ("video", "audio") and s.get("duration")]
    if stream_durs:
        info["duration"] = min([info["duration"], *stream_durs])
    return info


def job_dir(src: Path) -> Path:
    # work/engine/<name>: kept apart from ClipForge's work/<name>/ (both write transcript.txt)
    d = WORK / "engine" / safe_name(src.stem)
    d.mkdir(parents=True, exist_ok=True)
    return d


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_") or "video"


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))
