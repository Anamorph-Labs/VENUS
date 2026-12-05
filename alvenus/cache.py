"""Shared LRU scene cache on disk (`VENUS_CACHE_MB`, default 2048 MiB).

Rendered scene clips live in one shared folder keyed by every setting and
source timestamp that shaped them, so editing one storyboard, swapping a style
or moving back to an earlier version reuses matching scenes across builds.
Stills and drafts never pollute the cache when callers pass `_no_cache` or
explicitly isolate scale.
"""

from __future__ import annotations

import os
import re
import shutil
import threading
import time
from pathlib import Path

DEFAULT_CACHE_MB = 2048
_STALE_PART_SECONDS = 3600.0
_SAFE_KEY = re.compile(r"[^A-Za-z0-9._-]+")


def cache_mb() -> float:
    raw = os.environ.get("VENUS_CACHE_MB")
    if raw is None or not raw.strip():
        return float(DEFAULT_CACHE_MB)
    try:
        return max(0.0, float(raw))
    except ValueError:
        return float(DEFAULT_CACHE_MB)


def cache_dir() -> Path:
    home = Path(os.environ.get("VENUS_HOME") or Path.home() / ".venus")
    return home / "cache" / "scenes"


class SceneCache:
    """Thread-safe LRU file cache bounded by total byte size."""

    def __init__(self, root: Path | None = None, max_mb: float | None = None):
        self.root = Path(root) if root is not None else cache_dir()
        mb = cache_mb() if max_mb is None else max(0.0, float(max_mb))
        self.max_bytes = int(mb * 1024 * 1024)
        self._lock = threading.RLock()

    @property
    def enabled(self) -> bool:
        return self.max_bytes > 0

    def _clean_key(self, key: str) -> str:
        cleaned = _SAFE_KEY.sub("_", str(key)).strip("._-")
        return cleaned or "item"

    def path_for(self, key: str, ext: str = ".mp4") -> Path:
        suffix = ext if ext.startswith(".") else f".{ext}"
        return self.root / f"{self._clean_key(key)}{suffix}"

    def part_path(self, key: str, ext: str = ".mp4") -> Path:
        suffix = ext if ext.startswith(".") else f".{ext}"
        tid = threading.get_ident()
        pid = os.getpid()
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
        return self.root / f"part-{self._clean_key(key)}-{pid}-{tid}{suffix}"

    def _touch(self, path: Path) -> None:
        try:
            os.utime(path, None)
        except OSError:
            pass

    def get(self, key: str, ext: str = ".mp4") -> Path | None:
        if not self.enabled:
            return None
        dst = self.path_for(key, ext)
        with self._lock:
            try:
                st = dst.stat()
            except OSError:
                return None
            if st.st_size <= 0:
                return None
            self._touch(dst)
            return dst

    def commit(self, key: str, part: Path, ext: str = ".mp4") -> Path:
        """Atomically promote a rendered `part` file into the cache and prune."""
        dst = self.path_for(key, ext)
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            if not self.enabled:
                part.replace(dst)
                return dst
            part.replace(dst)
            self._touch(dst)
            self.prune()
            return dst

    def put(self, key: str, src: Path, ext: str = ".mp4") -> Path:
        """Copy `src` into the cache atomically and enforce the LRU budget."""
        if not self.enabled:
            return src
        part = self.part_path(key, ext)
        try:
            shutil.copy2(src, part)
            return self.commit(key, part, ext)
        finally:
            if part.exists():
                part.unlink(missing_ok=True)

    def prune(self, max_bytes: int | None = None) -> list[Path]:
        """Remove stale temp files and evict least-recently-used entries over budget."""
        limit = self.max_bytes if max_bytes is None else max(0, int(max_bytes))
        removed: list[Path] = []
        with self._lock:
            if not self.root.exists():
                return removed
            now = time.time()
            entries: list[tuple[int, int, Path]] = []
            total = 0
            for p in list(self.root.iterdir()):
                if not p.is_file():
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if p.name.startswith("part-"):
                    if now - st.st_mtime > _STALE_PART_SECONDS:
                        p.unlink(missing_ok=True)
                        removed.append(p)
                    continue
                entries.append((st.st_mtime_ns, st.st_size, p))
                total += st.st_size
            if total <= limit:
                return removed
            entries.sort(key=lambda item: (item[0], item[2].name))
            for _, size, p in entries:
                if total <= limit:
                    break
                p.unlink(missing_ok=True)
                removed.append(p)
                total -= size
        return removed

    def stats(self) -> dict:
        with self._lock:
            if not self.root.exists():
                return {"root": str(self.root), "enabled": self.enabled, "max_bytes": self.max_bytes, "bytes": 0, "files": 0}
            files = [p for p in self.root.iterdir() if p.is_file() and not p.name.startswith("part-")]
            total = 0
            for p in files:
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
            return {
                "root": str(self.root),
                "enabled": self.enabled,
                "max_bytes": self.max_bytes,
                "bytes": total,
                "files": len(files),
            }

    def clear(self) -> int:
        count = 0
        with self._lock:
            if not self.root.exists():
                return 0
            for p in list(self.root.iterdir()):
                if p.is_file():
                    p.unlink(missing_ok=True)
                    count += 1
        return count


def default_cache(root: Path | None = None) -> SceneCache:
    return SceneCache(root=root)
