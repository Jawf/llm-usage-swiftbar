"""Command-line entry point used by the SwiftBar launcher."""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime
from typing import List

from .cache import Cache
from .config import DEFAULT_INTERVAL, INTERVALS, load_config, set_title_mode
from .providers import get_providers
from .render import render
from .service import collect_local_stats, collect_provider

INTERVAL_PATTERN = re.compile(r"\.(\d+[smhd])\.sh$")


def _debug(message: str) -> None:
    if os.environ.get("LLM_USAGE_DEBUG"):
        print(message, file=sys.stderr)


def detect_interval(plugin_path: str) -> str:
    if plugin_path:
        match = INTERVAL_PATTERN.search(os.path.basename(plugin_path))
        if match and match.group(1) in INTERVALS:
            return match.group(1)
    return DEFAULT_INTERVAL


def _config_command(argv: List[str]) -> int:
    if len(argv) < 2:
        _debug("usage: config <key> <value>")
        return 2
    key, value = argv[0], argv[1]
    if key == "title_mode":
        return 0 if set_title_mode(value) else 2
    return 2


def main(argv: List[str]) -> int:
    if argv and argv[0] == "config":
        return _config_command(argv[1:])
    if argv and argv[0] in ("-h", "--help"):
        print("usage: llm-usage-swiftbar [--json | config title_mode <mode>]")
        return 0

    now = datetime.now().astimezone()
    config = load_config()
    launcher = os.environ.get("LLM_USAGE_PLUGIN_PATH") or os.environ.get("SWIFTBAR_PLUGIN_PATH") or ""
    interval = detect_interval(launcher)
    cache = Cache()
    results = [collect_provider(provider, cache, now, debug=_debug) for provider in get_providers()]
    local_stats = collect_local_stats(cache, now, debug=_debug)

    if "--json" in argv:
        payload = []
        for result in results:
            payload.append(
                {
                    "provider_id": result.provider_id,
                    "error": result.error,
                    "hint": result.hint,
                    "snapshot": result.snapshot.to_dict() if result.snapshot else None,
                }
            )
        print(
            json.dumps(
                {"providers": payload, "local_stats": local_stats.to_dict()},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    try:
        output = render(
            results,
            config=config,
            launcher=launcher,
            interval=interval,
            now=now,
            local_stats=local_stats,
        )
    except Exception as exc:
        _debug(f"render failed: {type(exc).__name__}: {exc}")
        output = ":bolt.fill: LLM --\n---\n菜单渲染失败，请点击“立即刷新”重试\n立即刷新 | refresh=true\n"
    sys.stdout.write(output)
    return 0
