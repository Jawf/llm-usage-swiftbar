"""Collect provider snapshots with a short TTL and stale-cache fallback."""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional

from . import local_stats as local_stats_mod
from .cache import Cache
from .local_stats import LocalStats
from .models import ProviderError, ProviderResult

TTL_SECONDS = 20

DebugLog = Optional[Callable[[str], None]]


def _result(provider, snapshot=None, error=None) -> ProviderResult:
    return ProviderResult(
        provider_id=provider.id,
        provider_name=provider.name,
        short_name=provider.short_name,
        icon=provider.icon,
        snapshot=snapshot,
        error=error,
        hint=getattr(provider, "error_hint", None),
        app_name=getattr(provider, "app_name", None),
        usage_url=getattr(provider, "usage_url", None),
    )


def collect_provider(provider, cache: Cache, now: datetime, ttl: int = TTL_SECONDS, debug: DebugLog = None) -> ProviderResult:
    # refreshOnOpen triggers a run on every click; a short TTL avoids hammering
    # the API (and the keychain prompt) for menu interactions within seconds.
    cached = cache.load(provider.id)
    if cached is not None and cached.source == "live":
        age = (now - cached.fetched_at).total_seconds()
        if -300 <= age <= ttl:
            return _result(provider, snapshot=cached)

    try:
        snapshot = provider.fetch(now)
        snapshot.source = "live"
        snapshot.warning = None
        cache.save(snapshot)
        return _result(provider, snapshot=snapshot)
    except ProviderError as exc:
        if debug:
            debug(f"{provider.id}: fetch failed: {exc}")
        message = str(exc)
    except Exception as exc:  # pragma: no cover - defensive guard
        if debug:
            debug(f"{provider.id}: unexpected {type(exc).__name__}: {exc}")
        message = "读取用量时发生未知错误"

    if cached is not None:
        cached.source = "cache"
        cached.warning = f"实时更新失败，显示 {cached.fetched_at.astimezone().strftime('%H:%M')} 的缓存数据"
        if debug:
            debug(f"{provider.id}: falling back to cached snapshot ({message})")
        return _result(provider, snapshot=cached)
    return _result(provider, error=message)


def collect_local_stats(
    cache: Cache,
    now: datetime,
    ttl: int = TTL_SECONDS,
    debug: DebugLog = None,
) -> LocalStats:
    cached = cache.load_local_stats()
    if cached is not None:
        age = (now - cached.generated_at).total_seconds()
        if -300 <= age <= ttl:
            return cached

    try:
        stats = local_stats_mod.collect_local_stats(now=now, debug=debug)
        cache.save_local_stats(stats)
        return stats
    except Exception as exc:  # pragma: no cover - defensive guard
        if debug:
            debug(f"local_stats: unexpected {type(exc).__name__}: {exc}")
    if cached is not None:
        cached.warnings.append(
            f"本地 Token 统计更新失败，显示 {cached.generated_at.astimezone().strftime('%H:%M')} 的缓存数据"
        )
        return cached
    return LocalStats(generated_at=now, warnings=["本地 Token 统计读取失败"])
