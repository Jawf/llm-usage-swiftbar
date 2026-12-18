"""Local model token usage collected from Qoder CN and Claude Code history.

Dimensions: source (Qoder CN / Claude Code), model, local-day windows
(today / 7d / 14d), token breakdown (input / output / cache write / cache read)
and deduplicated response or turn counts.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

WINDOWS = ("today", "7d", "14d")
WINDOW_DAYS = {"today": 1, "7d": 7, "14d": 14}

# Qoder CN obfuscated session model aliases -> product display names.
QODERCN_MODEL_LABELS = {
    "dfmodel": "DeepSeek-Flash",
    "jmodel": "Step-5",
    "mmodel_latest": "MiniMax-M4",
    "qmodel_latest_preview": "Qwen4-Max-Preview",
    "auto": "Auto",
}

DebugLog = Optional[Callable[[str], None]]


def default_qoder_db_path() -> Path:
    override = os.environ.get("LLM_USAGE_QODER_DB")
    if override:
        return Path(override).expanduser()
    return Path.home() / "Library" / "Application Support" / "com.qodercn.app.stable" / "main.sqlite"


def default_claude_projects_dir() -> Path:
    override = os.environ.get("LLM_USAGE_CLAUDE_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".claude" / "projects"


@dataclass
class TokenTotals:
    total: int = 0
    input: int = 0
    output: int = 0
    cache_write: int = 0
    cache_read: int = 0
    count: int = 0
    has_breakdown: bool = False

    @property
    def cache(self) -> int:
        return self.cache_write + self.cache_read

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total": self.total,
            "input": self.input,
            "output": self.output,
            "cache_write": self.cache_write,
            "cache_read": self.cache_read,
            "cache": self.cache,
            "count": self.count,
            "has_breakdown": self.has_breakdown,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TokenTotals":
        def _int(key: str) -> int:
            value = data.get(key, 0)
            try:
                return max(0, int(value))
            except (TypeError, ValueError):
                return 0

        return cls(
            total=_int("total"),
            input=_int("input"),
            output=_int("output"),
            cache_write=_int("cache_write"),
            cache_read=_int("cache_read"),
            count=_int("count"),
            has_breakdown=bool(data.get("has_breakdown", False)),
        )


@dataclass
class ModelTokenUsage:
    model_id: str
    model: str
    source_id: str
    source_name: str
    windows: Dict[str, TokenTotals] = field(
        default_factory=lambda: {key: TokenTotals() for key in WINDOWS}
    )
    last_used_at: Optional[datetime] = None

    def window(self, key: str) -> TokenTotals:
        return self.windows.get(key) or TokenTotals()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "model_id": self.model_id,
            "model": self.model,
            "source_id": self.source_id,
            "source_name": self.source_name,
            "last_used_at": self.last_used_at.isoformat() if self.last_used_at else None,
            "windows": {key: self.window(key).to_dict() for key in WINDOWS},
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ModelTokenUsage":
        last_used = _parse_datetime(data.get("last_used_at"))
        windows_raw = data.get("windows")
        windows: Dict[str, TokenTotals] = {key: TokenTotals() for key in WINDOWS}
        if isinstance(windows_raw, dict):
            for key in WINDOWS:
                item = windows_raw.get(key)
                if isinstance(item, dict):
                    windows[key] = TokenTotals.from_dict(item)
        return cls(
            model_id=str(data.get("model_id") or ""),
            model=str(data.get("model") or data.get("model_id") or ""),
            source_id=str(data.get("source_id") or ""),
            source_name=str(data.get("source_name") or data.get("source_id") or ""),
            windows=windows,
            last_used_at=last_used,
        )


@dataclass
class DailyUsage:
    date: str
    source_id: str
    source_name: str
    total: int = 0
    count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "date": self.date,
            "source_id": self.source_id,
            "source_name": self.source_name,
            "total": self.total,
            "count": self.count,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DailyUsage":
        return cls(
            date=str(data.get("date") or ""),
            source_id=str(data.get("source_id") or ""),
            source_name=str(data.get("source_name") or data.get("source_id") or ""),
            total=max(0, _safe_int(data.get("total"))),
            count=max(0, _safe_int(data.get("count"))),
        )


@dataclass
class LocalStats:
    generated_at: datetime
    models: List[ModelTokenUsage] = field(default_factory=list)
    daily: List[DailyUsage] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "generated_at": self.generated_at.isoformat(),
            "models": [model.to_dict() for model in self.models],
            "daily": [entry.to_dict() for entry in self.daily],
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LocalStats":
        generated_at = _parse_datetime(data.get("generated_at"))
        if generated_at is None:
            raise ValueError("missing generated_at")
        models_raw = data.get("models")
        models = [
            ModelTokenUsage.from_dict(item)
            for item in models_raw
            if isinstance(item, dict)
        ] if isinstance(models_raw, list) else []
        daily_raw = data.get("daily")
        daily = [
            DailyUsage.from_dict(item)
            for item in daily_raw
            if isinstance(item, dict)
        ] if isinstance(daily_raw, list) else []
        warnings_raw = data.get("warnings")
        warnings = [str(item) for item in warnings_raw] if isinstance(warnings_raw, list) else []
        return cls(generated_at=generated_at, models=models, daily=daily, warnings=warnings)


def _safe_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _parse_datetime(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone()


def _epoch_ms_to_local(value: Any) -> Optional[datetime]:
    try:
        timestamp = float(value)
    except (TypeError, ValueError):
        return None
    if timestamp > 1e11:
        timestamp /= 1000.0
    try:
        return datetime.fromtimestamp(timestamp).astimezone()
    except (OverflowError, OSError, ValueError):
        return None


def _as_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


class _Accumulator:
    def __init__(self, now: datetime) -> None:
        self.today = now.astimezone().date()
        self.models: Dict[Tuple[str, str], ModelTokenUsage] = {}
        self.daily: Dict[Tuple[str, str], DailyUsage] = {}

    def add(
        self,
        source_id: str,
        source_name: str,
        model_id: str,
        model_name: str,
        when: Optional[datetime],
        total: int,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_write: int = 0,
        cache_read: int = 0,
        count: int = 1,
        breakdown: bool = False,
    ) -> None:
        if when is None or total <= 0:
            return
        day = when.astimezone().date()
        oldest = self.today - timedelta(days=13)
        if day > self.today or day < oldest:
            return
        key = (source_id, model_id)
        usage = self.models.get(key)
        if usage is None:
            usage = ModelTokenUsage(
                model_id=model_id,
                model=model_name,
                source_id=source_id,
                source_name=source_name,
                windows={name: TokenTotals(has_breakdown=breakdown) for name in WINDOWS},
            )
            self.models[key] = usage
        elif breakdown:
            usage.window("14d").has_breakdown = True
            for name in WINDOWS:
                usage.windows[name].has_breakdown = True

        window_names = ["14d"]
        if day >= self.today - timedelta(days=6):
            window_names.append("7d")
        if day == self.today:
            window_names.append("today")
        for name in window_names:
            totals = usage.window(name)
            totals.total += total
            totals.input += input_tokens
            totals.output += output_tokens
            totals.cache_write += cache_write
            totals.cache_read += cache_read
            totals.count += count
        if usage.last_used_at is None or when > usage.last_used_at:
            usage.last_used_at = when

        day_key = day.isoformat()
        daily_entry = self.daily.get((day_key, source_id))
        if daily_entry is None:
            daily_entry = DailyUsage(
                date=day_key,
                source_id=source_id,
                source_name=source_name,
            )
            self.daily[(day_key, source_id)] = daily_entry
        daily_entry.total += total
        daily_entry.count += count

    def sorted_models(self) -> List[ModelTokenUsage]:
        return sorted(
            self.models.values(),
            key=lambda item: (item.window("14d").total, item.window("7d").total, item.model),
            reverse=True,
        )

    def sorted_daily(self) -> List[DailyUsage]:
        return sorted(self.daily.values(), key=lambda item: (item.date, item.source_id))


def _collect_qoder(acc: _Accumulator, db_path: Path, debug: DebugLog) -> None:
    if not db_path.is_file():
        return
    uri = db_path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=1.0)
    try:
        rows = connection.execute(
            """
            SELECT m.created_at, m.turn_total_tokens, s.model
            FROM chat_session_messages AS m
            LEFT JOIN chat_sessions AS s ON s.session_id = m.session_id
            WHERE m.turn_total_tokens IS NOT NULL AND m.turn_total_tokens > 0
            """
        ).fetchall()
    finally:
        connection.close()
    for created_at, raw_tokens, model_alias in rows:
        tokens = _as_int(raw_tokens)
        if tokens <= 0:
            continue
        when = _epoch_ms_to_local(created_at)
        if when is None:
            continue
        alias = str(model_alias or "").strip() or "unknown"
        label = QODERCN_MODEL_LABELS.get(alias, alias)
        acc.add(
            source_id="qodercn-local",
            source_name="Qoder CN",
            model_id=alias,
            model_name=label,
            when=when,
            total=tokens,
            count=1,
            breakdown=False,
        )
    if debug:
        debug(f"local_stats: qoder rows={len(rows)}")


def _collect_claude(acc: _Accumulator, projects_dir: Path, debug: DebugLog) -> None:
    if not projects_dir.is_dir():
        return
    seen_ids = set()
    files = sorted(projects_dir.rglob("*.jsonl"), key=str)
    kept = 0
    for file_path in files:
        try:
            handle = file_path.open("rb")
        except OSError as exc:
            if debug:
                debug(f"local_stats: skip {file_path.name}: {exc}")
            continue
        with handle:
            for line in handle:
                if b'"usage"' not in line or b'"assistant"' not in line:
                    continue
                try:
                    record = json.loads(line)
                except (ValueError, UnicodeDecodeError):
                    continue
                if not isinstance(record, dict) or record.get("type") != "assistant":
                    continue
                message = record.get("message")
                if not isinstance(message, dict):
                    continue
                usage = message.get("usage")
                if not isinstance(usage, dict):
                    continue
                message_id = message.get("id")
                if not message_id or message_id in seen_ids:
                    continue
                model = str(message.get("model") or "").strip() or "unknown"
                if model == "<synthetic>":
                    continue
                input_tokens = _as_int(usage.get("input_tokens"))
                output_tokens = _as_int(usage.get("output_tokens"))
                cache_write = _as_int(usage.get("cache_creation_input_tokens"))
                cache_read = _as_int(usage.get("cache_read_input_tokens"))
                total = input_tokens + output_tokens + cache_write + cache_read
                if total <= 0:
                    continue
                when = _parse_datetime(record.get("timestamp"))
                if when is None:
                    continue
                seen_ids.add(str(message_id))
                kept += 1
                acc.add(
                    source_id="claude-code",
                    source_name="Claude Code",
                    model_id=model,
                    model_name=model,
                    when=when,
                    total=total,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cache_write=cache_write,
                    cache_read=cache_read,
                    count=1,
                    breakdown=True,
                )
    if debug:
        debug(f"local_stats: claude files={len(files)} kept={kept}")


def collect_local_stats(
    now: Optional[datetime] = None,
    qoder_db: Optional[Path] = None,
    claude_dir: Optional[Path] = None,
    debug: DebugLog = None,
) -> LocalStats:
    current = (now or datetime.now()).astimezone()
    acc = _Accumulator(current)
    warnings: List[str] = []

    try:
        _collect_qoder(acc, Path(qoder_db) if qoder_db else default_qoder_db_path(), debug)
    except Exception as exc:
        if debug:
            debug(f"local_stats: qoder failed: {type(exc).__name__}: {exc}")
        warnings.append("Qoder CN 本地 Token 记录读取失败")

    try:
        _collect_claude(acc, Path(claude_dir) if claude_dir else default_claude_projects_dir(), debug)
    except Exception as exc:
        if debug:
            debug(f"local_stats: claude failed: {type(exc).__name__}: {exc}")
        warnings.append("Claude Code 本地 Token 记录读取失败")

    return LocalStats(
        generated_at=current,
        models=acc.sorted_models(),
        daily=acc.sorted_daily(),
        warnings=warnings,
    )
