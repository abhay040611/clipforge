"""Killable, progress-reporting replacement for engine.util.run (installed via engine.util.RUN_HOOK).

- ffmpeg commands get `-progress pipe:1 -nostats`; out_time is turned into a 0..1 fraction of `expected_s`.
- Every 0.5 s the cancel callback is polled; on cancel the whole process tree is killed (ffmpeg spawned by us).
- stderr (and stdout of non-ffmpeg tools such as ffprobe) go to temp files, not pipes, so a chatty process
  can never dead-lock on a full pipe buffer; their text is returned exactly like subprocess.run would.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

import psutil


class Cancelled(Exception):
    """The job was cancelled while a command was running."""


class CommandFailed(RuntimeError):
    pass


def _kill_tree(pid: int) -> None:
    try:
        parent = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return
    procs = parent.children(recursive=True) + [parent]
    for p in procs:
        try:
            p.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(procs, timeout=5)


class ProgressRunner:
    def __init__(self, is_cancelled: Callable[[], bool], on_progress: Callable[[float], None] | None = None,
                 poll_s: float = 0.5):
        self.is_cancelled = is_cancelled
        self.on_progress = on_progress
        self.poll_s = poll_s
        self.expected_s: float | None = None  # set per stage by the caller
        self.pids: list[int] = []  # every process started (tests check they are gone after cancel)

    def __call__(self, cmd: list[str], cwd: Path | None = None, timeout: float | None = None):
        cmd = [str(c) for c in cmd]
        is_ffmpeg = Path(cmd[0]).stem.lower() == "ffmpeg"
        if is_ffmpeg and "-progress" not in cmd:
            cmd = [cmd[0], "-progress", "pipe:1", "-nostats", *cmd[1:]]
        if self.is_cancelled():
            raise Cancelled()
        with (tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as err,
              tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as out):
            flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            proc = subprocess.Popen(cmd, cwd=str(cwd) if cwd else None, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE if is_ffmpeg else out, stderr=err,
                                    text=True, encoding="utf-8", errors="replace", creationflags=flags)
            self.pids.append(proc.pid)
            out_lines: list[str] = []
            if is_ffmpeg:
                threading.Thread(target=self._read_progress, args=(proc, out_lines), daemon=True).start()
            start = time.monotonic()
            while proc.poll() is None:
                if self.is_cancelled():
                    _kill_tree(proc.pid)
                    raise Cancelled()
                if timeout and time.monotonic() - start > timeout:
                    _kill_tree(proc.pid)
                    raise CommandFailed(f"Command timed out after {timeout:.0f}s: {' '.join(cmd[:4])} ...")
                time.sleep(self.poll_s)
            err.seek(0)
            stderr = err.read()
            if not is_ffmpeg:  # e.g. ffprobe JSON, which the engine parses
                out.seek(0)
                out_lines.append(out.read())
        if proc.returncode != 0:
            tail = "\n".join(stderr.strip().splitlines()[-25:])
            raise CommandFailed(f"Command failed ({proc.returncode}): {' '.join(cmd[:6])} ...\n{tail}")
        return subprocess.CompletedProcess(cmd, proc.returncode, "".join(out_lines), stderr)

    def _read_progress(self, proc: subprocess.Popen, sink: list[str]) -> None:
        for line in proc.stdout:  # type: ignore[union-attr]
            if line.startswith("out_time_us=") and self.on_progress and self.expected_s:
                try:
                    done = int(line.split("=", 1)[1]) / 1e6
                except ValueError:
                    continue
                self.on_progress(max(0.0, min(1.0, done / self.expected_s)))
            elif not line.startswith(("frame=", "fps=", "stream_", "bitrate=", "total_size=", "out_time",
                                      "dup_frames=", "drop_frames=", "speed=", "progress=")):
                sink.append(line)
