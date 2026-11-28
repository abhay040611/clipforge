"""Worker-local cache of downloaded source videos (Phase 11).

Every edit/export job of a clip needs the whole source, so a 30-minute 1080p upload (2.6 GB) was downloaded again for
each clip. With SOURCE_CACHE_GB > 0 the worker keeps recent sources on its own disk:

- key = the asset's storage key (server-generated, never reused), so a cached file can't be the wrong video;
- downloads go to a temp name and are renamed into place (two workers can't see a half-written file);
- least recently used files are removed above the size cap; files unused for SOURCE_CACHE_TTL_H hours are removed
  on every cache access (so a deleted account's media doesn't linger on workers);
- a file that is in use and can't be removed (Windows) is skipped and removed on a later pass.
"""
from __future__ import annotations

import hashlib
import os
import time
import uuid
from pathlib import Path

from app.core.config import get_settings


def cache_dir() -> Path:
    d = Path(get_settings().source_cache_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _name(storage_key: str) -> str:
    return hashlib.sha256(storage_key.encode()).hexdigest()[:32] + Path(storage_key).suffix.lower()


def _sweep(keep: Path | None = None) -> None:
    s = get_settings()
    cap = s.source_cache_gb * 1e9
    ttl = s.source_cache_ttl_h * 3600
    now = time.time()
    files = sorted((p for p in cache_dir().iterdir() if p.is_file() and not p.name.startswith(".tmp")),
                   key=lambda p: p.stat().st_mtime)
    total = sum(p.stat().st_size for p in files)
    for p in files:
        if p == keep:
            continue
        age = now - p.stat().st_mtime
        if age > ttl or total > cap:
            size = p.stat().st_size
            try:
                p.unlink()
                total -= size
            except OSError:
                pass  # in use (Windows) - try again next time
    for p in cache_dir().glob(".tmp-*"):  # downloads that crashed more than an hour ago
        if now - p.stat().st_mtime > 3600:
            try:
                p.unlink()
            except OSError:
                pass


def get(storage_key: str, download) -> tuple[Path, bool]:
    """Path to the cached source (downloading it with `download(dest)` on a miss) and whether it was a hit."""
    path = cache_dir() / _name(storage_key)
    if path.exists():
        os.utime(path)  # most recently used
        _sweep(keep=path)
        return path, True
    tmp = cache_dir() / f".tmp-{uuid.uuid4().hex}{path.suffix}"
    try:
        download(tmp)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    _sweep(keep=path)
    return path, False
