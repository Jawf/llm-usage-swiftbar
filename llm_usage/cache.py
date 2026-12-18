"""Snapshot cache: lets a transient API/keychain failure fall back to last data."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Optional

from .local_stats import LocalStats
from .models import UsageSnapshot


def default_cache_dir() -> Path:
    override = os.environ.get("LLM_USAGE_CACHE_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / "Library" / "Caches" / "llm-usage-swiftbar"


def _write_json(path: Path, payload) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    except OSError:
        # Cache is best-effort; a read-only cache dir must not break the menu.
        return


class Cache:
    def __init__(self, directory: Optional[Path] = None) -> None:
        self.directory = Path(directory) if directory is not None else default_cache_dir()

    def _path(self, provider_id: str) -> Path:
        safe = "".join(ch for ch in provider_id if ch.isalnum() or ch in "-_")
        return self.directory / f"{safe or 'provider'}.json"

    def load(self, provider_id: str) -> Optional[UsageSnapshot]:
        path = self._path(provider_id)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            snapshot = UsageSnapshot.from_dict(data)
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if snapshot.provider_id != provider_id:
            return None
        return snapshot

    def save(self, snapshot: UsageSnapshot) -> None:
        _write_json(self._path(snapshot.provider_id), snapshot.to_dict())

    def load_local_stats(self) -> Optional[LocalStats]:
        path = self._path("local_stats")
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return LocalStats.from_dict(data)
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def save_local_stats(self, stats: LocalStats) -> None:
        _write_json(self._path("local_stats"), stats.to_dict())
