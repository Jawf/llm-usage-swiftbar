"""Render provider results into SwiftBar plugin output."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from .config import DEFAULT_TITLE_MODE, INTERVALS, TITLE_MODES
from .local_stats import LocalStats
from .models import ProviderResult, QuotaWindow, UsageSnapshot
from .pngbar import bar_images_b64, chart_images_b64, severity_for

BAR_WIDTH = 600
BAR_HEIGHT = 20
CHART_WIDTH = 600
CHART_HEIGHT = 190

ACCENT = "#6C7FA8,#A8B8D8"
SECONDARY = "#727C88,#9BA6B5"
# Monet-inspired pastel palette (light,dark): sage green, apricot, dusty rose.
RED = "#B05E63,#E39A9A"
GREEN = "#4A8B6F,#8FC7A8"
WARN = "#B07A3E,#E6B98A"
SEVERITY_TEXT = {
    "ok": GREEN,
    "warn": WARN,
    "critical": RED,
}
INTERVAL_LABELS = {"30s": "30 秒", "1m": "1 分钟", "5m": "5 分钟", "15m": "15 分钟"}
# SwiftBar 2.1.1 only understands 16-color and 256-color ANSI for partial text
# coloring (no 24-bit RGB): 32/31 map to adaptive systemGreen/systemRed and
# 172 renders as a soft amber, the closest match to the Monet panel tones.
TITLE_ANSI_SEQUENCES = {
    "ok": "\x1b[32m",
    "warn": "\x1b[38;5;172m",
    "critical": "\x1b[31m",
}
ANSI_RESET_FG = "\x1b[39m"
TITLE_MODE_LABELS = {
    "used_percent": "已用百分比",
    "used_percent_quota": "已用百分比与额度",
    "remaining_percent": "剩余百分比",
    "remaining": "剩余额度",
    "icon": "仅显示图标",
}


# ---------------------------------------------------------------------------
# SwiftBar line formatting
# ---------------------------------------------------------------------------


def _clean_title(text: str) -> str:
    return " ".join(str(text).replace("|", "｜").splitlines())


def _param_value(value: Any) -> str:
    text = str(value).replace('"', "'").replace("\n", " ")
    if any(ch.isspace() for ch in text):
        return f'"{text}"'
    return text


def line(title: str, **params: Any) -> str:
    rendered = []
    for key, value in params.items():
        if value is None:
            continue
        if value is True:
            rendered.append(f"{key}=true")
        elif value is False:
            rendered.append(f"{key}=false")
        else:
            rendered.append(f"{key}={_param_value(value)}")
    title = _clean_title(title)
    if not rendered:
        return title
    return f"{title} | {' '.join(rendered)}"


# ---------------------------------------------------------------------------
# Number formatting
# ---------------------------------------------------------------------------


def _fmt_num(value: Optional[float]) -> str:
    if value is None:
        return "--"
    if abs(value - round(value)) < 1e-9:
        return f"{int(round(value)):,}"
    text = f"{value:,.2f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _fmt_compact(value: Optional[float]) -> str:
    if value is None:
        return "--"
    if abs(value) >= 1_000_000:
        text = f"{value / 1_000_000:.1f}".rstrip("0").rstrip(".")
        return text + "M"
    if abs(value) >= 1000:
        text = f"{value / 1000:.1f}".rstrip("0").rstrip(".")
        return text + "k"
    return _fmt_num(value)


def _pct_int(ratio: float) -> int:
    return int(max(0.0, min(1.0, ratio)) * 100 + 0.5)


def _fmt_pct(ratio: Optional[float]) -> str:
    if ratio is None:
        return "--"
    pct = max(0.0, min(1.0, ratio)) * 100
    if abs(pct - round(pct)) < 0.05:
        return f"{int(round(pct))}%"
    return f"{pct:.1f}%"


# ---------------------------------------------------------------------------
# Menu bar title
# ---------------------------------------------------------------------------


def _colored_title(prefix: str, value: str, suffix: str, severity: str, icon: str) -> str:
    sequence = TITLE_ANSI_SEQUENCES.get(severity, TITLE_ANSI_SEQUENCES["ok"])
    text = f"{prefix}{sequence}{value}{ANSI_RESET_FG}{suffix}"
    return line(text, sfimage=icon, ansi=True)


def _title_line(result: ProviderResult, config: Dict[str, Any]) -> str:
    mode = config.get("title_mode", DEFAULT_TITLE_MODE)
    icon = result.icon or "bolt.fill"
    if mode == "icon":
        return line("", sfimage=icon)

    prefix = f":{result.icon}: " if result.icon else ""
    short = result.short_name or result.provider_name
    snap = result.snapshot
    if snap is None:
        return _clean_title(f"{prefix}{short} --")

    window = snap.primary_window
    ratio = window.used_ratio if window is not None else None
    if ratio is None:
        return _clean_title(f"{prefix}{short} --")

    if mode == "remaining":
        remaining = window.remaining if window is not None else None
        if remaining is None and window is not None and window.total is not None:
            remaining = max(0.0, window.total * (1.0 - ratio))
        if remaining is None:
            return _clean_title(f"{prefix}{short} --")
        return _clean_title(f"{prefix}{short} 余{_fmt_compact(remaining)}")

    severity = "critical" if snap.exhausted else severity_for(ratio)
    title_prefix = f"{short} "
    if mode == "remaining_percent":
        value = f"余{_pct_int(1.0 - ratio)}%"
        suffix = ""
    elif mode == "used_percent_quota":
        value = f"{_pct_int(ratio)}%"
        if window is not None and window.used is not None and window.total is not None:
            suffix = f" · {_fmt_compact(window.used)}/{_fmt_compact(window.total)}"
        else:
            suffix = ""
    else:
        value = f"{_pct_int(ratio)}%"
        suffix = ""
    return _colored_title(title_prefix, value, suffix, severity, icon)


# ---------------------------------------------------------------------------
# Provider block
# ---------------------------------------------------------------------------


def _reset_text(reset_at: datetime, now: datetime) -> str:
    local_reset = reset_at.astimezone()
    local_now = now.astimezone()
    date_text = local_reset.strftime("%Y-%m-%d")
    days = (local_reset.date() - local_now.date()).days
    if days > 0:
        return f"额度重置 {date_text} · {days} 天后"
    if days == 0:
        return f"额度重置 {date_text} · 今天"
    return f"重置日 {date_text}"


def _provider_links(result: ProviderResult) -> List[str]:
    links: List[str] = []
    if result.app_name:
        links.append(
            line(
                f"打开 {result.app_name}",
                size=13,
                sfimage="macwindow",
                bash="/usr/bin/open",
                param1="-a",
                param2=result.app_name,
                terminal=False,
            )
        )
    if result.usage_url:
        links.append(line("在网页中查看用量", size=13, sfimage="safari", href=result.usage_url))
    return links


def _other_window_line(window: QuotaWindow) -> str:
    badge_parts: List[str] = []
    if window.used is not None and window.total is not None:
        badge_parts.append(f"{_fmt_num(window.used)} / {_fmt_num(window.total)}")
    elif window.remaining is not None:
        badge_parts.append(f"剩余 {_fmt_num(window.remaining)}")
    if window.used_ratio is not None:
        badge_parts.append(_fmt_pct(window.used_ratio))
    return line(window.label, size=13, badge=" · ".join(badge_parts) or None)


def _provider_block(result: ProviderResult, now: datetime) -> List[str]:
    out: List[str] = []
    snap = result.snapshot
    icon = result.icon or "bolt.fill"
    out.append(line(f"**{result.provider_name}**", md=True, size=15, sfimage=icon, sfcolor=ACCENT, sfsize=13))

    if snap is None:
        out.append(
            line(
                f"无法读取用量：{result.error or '未知错误'}",
                size=13,
                color=RED,
                sfimage="exclamationmark.triangle.fill",
                sfsize=11,
            )
        )
        if result.hint:
            out.append(line(result.hint, size=12, color=SECONDARY))
        out.append(line("调整后点击“立即刷新”重试", size=12, color=SECONDARY, sfimage="arrow.clockwise", sfsize=11))
        out.extend(_provider_links(result))
        return out

    primary = snap.primary_window
    subtitle_parts = [snap.plan or "未知套餐"]
    if primary is not None and primary.label:
        subtitle_parts.append(primary.label)
    out.append(line(" · ".join(subtitle_parts), size=12, color=SECONDARY))

    if snap.notice:
        out.append(
            line(
                snap.notice,
                size=12,
                color=RED if snap.exhausted else WARN,
                sfimage="exclamationmark.octagon.fill" if snap.exhausted else "info.circle.fill",
                sfsize=11,
            )
        )

    if primary is not None:
        ratio = primary.used_ratio
        if ratio is not None:
            sev = "critical" if snap.exhausted else severity_for(ratio)
            badge = None
            if primary.used is not None and primary.total is not None:
                badge = f"{_fmt_num(primary.used)} / {_fmt_num(primary.total)}"
            out.append(line(f"**{_fmt_pct(ratio)}** 已使用", md=True, size=22, color=SEVERITY_TEXT[sev], badge=badge))
            light_b64, dark_b64 = bar_images_b64(ratio, sev)
            out.append(line("", image=f"{light_b64},{dark_b64}", width=BAR_WIDTH // 2, height=BAR_HEIGHT // 2))
        elif primary.used is not None:
            out.append(line(f"**{_fmt_num(primary.used)}** 已用", md=True, size=20, color=SEVERITY_TEXT["ok"]))
        if primary.remaining is not None:
            out_of_quota = snap.exhausted or (ratio is not None and ratio >= 1.0)
            out.append(
                line(
                    f"剩余 {_fmt_num(primary.remaining)} 额度",
                    size=13,
                    color=RED if out_of_quota else GREEN,
                    sfimage="xmark.circle.fill" if out_of_quota else "arrow.down.circle.fill",
                    sfsize=11,
                )
            )

        if snap.reset_at is not None:
            out.append(
                line(
                    _reset_text(snap.reset_at, now),
                    size=12,
                    color=SECONDARY,
                    sfimage="calendar",
                    sfsize=11,
                )
            )

    others = snap.windows[1:] if primary is not None else snap.windows
    for window in others:
        out.append(_other_window_line(window))

    if snap.detail_url:
        out.append(
            line(
                "在管理后台查看用量",
                size=12,
                color=ACCENT,
                href=snap.detail_url,
                sfimage="arrow.up.right.square",
                sfsize=11,
            )
        )

    if snap.warning:
        out.append(
            line(
                snap.warning,
                size=12,
                color=WARN,
                sfimage="exclamationmark.triangle.fill",
                sfsize=11,
            )
        )

    out.append(
        line(
            f"更新于 {snap.fetched_at.astimezone().strftime('%H:%M')}",
            size=12,
            color=SECONDARY,
            sfimage="clock",
            sfsize=11,
            badge="缓存" if snap.source != "live" else "实时",
        )
    )
    out.extend(_provider_links(result))
    return out


# ---------------------------------------------------------------------------
# Local token usage block
# ---------------------------------------------------------------------------


def _daily_chart_data(
    stats: LocalStats,
) -> Optional[Tuple[str, List[str], Dict[str, List[float]]]]:
    if not stats.daily:
        return None
    end = stats.generated_at.astimezone().date()
    days = [end - timedelta(days=offset) for offset in range(13, -1, -1)]
    day_keys = {day.isoformat() for day in days}
    names: Dict[str, str] = {}
    totals: Dict[Tuple[str, str], int] = {}
    for entry in stats.daily:
        if entry.date not in day_keys:
            continue
        names.setdefault(entry.source_id, entry.source_name or entry.source_id)
        key = (entry.source_id, entry.date)
        totals[key] = totals.get(key, 0) + max(0, entry.total)
    if not names or not any(totals.values()):
        return None
    preferred = [source for source in ("qodercn-local", "claude-code") if source in names]
    ordered = preferred + sorted(source for source in names if source not in preferred)
    labels = [day.strftime("%d") for day in days]
    series: Dict[str, List[float]] = {}
    legend_parts: List[str] = []
    for source_id in ordered:
        series[source_id] = [
            float(totals.get((source_id, day.isoformat()), 0)) for day in days
        ]
        if source_id == "qodercn-local":
            color_name = "青绿"
        elif source_id == "claude-code":
            color_name = "杏橘"
        else:
            color_name = "彩色"
        legend_parts.append(f"{color_name} {names[source_id]}")
    caption = f"近14天每日 Token（{' · '.join(legend_parts)}，左旧右新）"
    return caption, labels, series


def _local_stats_block(stats: LocalStats) -> List[str]:
    if not stats.models and not stats.warnings:
        return []
    out: List[str] = [
        line("**本地 Token 用量**", md=True, size=15, sfimage="chart.bar.fill", sfcolor=ACCENT, sfsize=13)
    ]
    chart = _daily_chart_data(stats)
    if chart is not None:
        caption, labels, series = chart
        out.append(line(caption, size=12, color=SECONDARY))
        light_b64, dark_b64 = chart_images_b64(labels, series, CHART_WIDTH, CHART_HEIGHT)
        out.append(
            line(
                "",
                image=f"{light_b64},{dark_b64}",
                width=CHART_WIDTH // 2,
                height=CHART_HEIGHT // 2,
            )
        )
    for usage in stats.models:
        biweek = usage.window("14d")
        badge = f"近14天 {_fmt_compact(biweek.total)}" if biweek.total > 0 else None
        out.append(line(f"{usage.model} · {usage.source_name}", size=13, badge=badge))

        parts: List[str] = []
        unit = "轮" if usage.source_id == "qodercn-local" else "条响应"
        for key, label in (("today", "今日"), ("7d", "近7天"), ("14d", "近14天")):
            totals = usage.window(key)
            value = _fmt_compact(totals.total) if totals.total > 0 else "--"
            part = f"{label} {value}"
            if key == "14d" and totals.count > 0:
                part += f"（{totals.count:,} {unit}）"
            parts.append(part)
        out.append(line(" · ".join(parts), size=12, color=SECONDARY))

        if biweek.has_breakdown and biweek.total > 0:
            out.append(
                line(
                    f"近14天：输入 {_fmt_compact(biweek.input)} · 输出 {_fmt_compact(biweek.output)} · 缓存 {_fmt_compact(biweek.cache)}",
                    size=12,
                    color=SECONDARY,
                )
            )
    for warning in stats.warnings:
        out.append(
            line(
                warning,
                size=12,
                color=WARN,
                sfimage="exclamationmark.triangle.fill",
                sfsize=11,
            )
        )
    return out


# ---------------------------------------------------------------------------
# Controls footer
# ---------------------------------------------------------------------------


def _footer(launcher: str, interval: str, config: Dict[str, Any]) -> List[str]:
    out: List[str] = [line("立即刷新", size=13, sfimage="arrow.clockwise", refresh=True)]

    out.append(line(f"刷新间隔：{INTERVAL_LABELS.get(interval, '1 分钟')}", size=13, sfimage="timer"))
    for code in INTERVALS:
        label = INTERVAL_LABELS.get(code, code)
        if code == interval:
            out.append(line(f"--{label}", checked=True))
        elif launcher:
            out.append(line(f"--{label}", bash=launcher, param1="interval", param2=code, terminal=False))

    mode = config.get("title_mode", DEFAULT_TITLE_MODE)
    if mode not in TITLE_MODES:
        mode = DEFAULT_TITLE_MODE
    out.append(line(f"菜单栏显示：{TITLE_MODE_LABELS[mode]}", size=13, sfimage="menubar.rectangle"))
    for code in TITLE_MODES:
        label = TITLE_MODE_LABELS[code]
        if code == mode:
            out.append(line(f"--{label}", checked=True))
        elif launcher:
            out.append(
                line(
                    f"--{label}",
                    bash=launcher,
                    param1="config",
                    param2="title_mode",
                    param3=code,
                    terminal=False,
                    refresh=True,
                )
            )
    return out


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def render(
    results: List[ProviderResult],
    config: Optional[Dict[str, Any]] = None,
    launcher: str = "",
    interval: str = "1m",
    now: Optional[datetime] = None,
    local_stats: Optional[LocalStats] = None,
) -> str:
    config = config or {}
    now = (now or datetime.now()).astimezone()

    if results:
        header = _title_line(results[0], config)
    else:
        header = "LLM 用量 --"

    body: List[str] = []
    for index, result in enumerate(results):
        if index > 0:
            body.append("---")
        body.extend(_provider_block(result, now))
    local_block = _local_stats_block(local_stats) if local_stats is not None else []
    if local_block:
        if results:
            body.append("---")
        body.extend(local_block)
    if results or local_block:
        body.append("---")
    body.extend(_footer(launcher, interval, config))
    return "\n".join([header, "---"] + body) + "\n"
