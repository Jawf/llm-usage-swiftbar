"""Tiny dependency-free PNG progress bar (zlib + struct only).

SwiftBar menu items accept Base64 PNG images, so a rounded gradient bar can be
drawn entirely with the Python standard library.
"""

from __future__ import annotations

import base64
import struct
import zlib
from typing import Dict, List, Tuple

RGB = Tuple[int, int, int]

TRACK: Dict[str, RGB] = {
    "light": (231, 235, 241),
    "dark": (58, 63, 75),
}

PALETTES: Dict[str, Dict[str, Tuple[RGB, RGB]]] = {
    "ok": {
        "light": ((111, 175, 150), (143, 190, 203)),
        "dark": ((143, 199, 168), (169, 214, 210)),
    },
    "warn": {
        "light": ((224, 176, 128), (201, 138, 75)),
        "dark": ((230, 185, 138), (217, 160, 113)),
    },
    "critical": {
        "light": ((217, 143, 147), (185, 107, 120)),
        "dark": ((227, 154, 154), (212, 135, 152)),
    },
}


def severity_for(ratio: float) -> str:
    if ratio >= 0.8:
        return "critical"
    if ratio >= 0.6:
        return "warn"
    return "ok"


def _inside_pill(px: float, py: float, w: float, h: float) -> bool:
    if px < 0.0 or px > w or py < 0.0 or py > h:
        return False
    r = h / 2.0
    if px >= r and px <= w - r:
        return True
    if px < r:
        dx = px - r
    else:
        dx = px - (w - r)
    dy = py - r
    return dx * dx + dy * dy <= r * r


def _png(width: int, height: int, pixels: bytes) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    stride = width * 4
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw.extend(pixels[y * stride : (y + 1) * stride])
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )


def render_bar_png(
    ratio: float,
    variant: str = "light",
    severity: str = "ok",
    width: int = 600,
    height: int = 20,
    supersample: int = 2,
) -> bytes:
    ratio = max(0.0, min(1.0, ratio))
    variant = variant if variant in TRACK else "light"
    palette = PALETTES.get(severity, PALETTES["ok"])[variant]
    track = TRACK[variant]

    W = width * supersample
    H = height * supersample
    fill_w = ratio * W
    if ratio > 0.0:
        fill_w = max(fill_w, float(H))
    else:
        fill_w = 0.0

    start, end = palette
    samples = supersample * supersample
    acc_r = [0] * (width * height)
    acc_g = [0] * (width * height)
    acc_b = [0] * (width * height)
    acc_a = [0] * (width * height)

    radius = H / 2.0
    # Fill pill is left-aligned with the same height, so its right cap is a
    # rounded end at fill_w; its left cap coincides with the track's left cap.
    for y in range(H):
        py = y + 0.5
        dy = py - radius
        curve_dx2 = radius * radius - dy * dy
        row = (y // supersample) * width
        straight = curve_dx2 >= 0
        for x in range(W):
            px = x + 0.5
            in_track = False
            if straight:
                if px >= radius and px <= W - radius:
                    in_track = True
                elif px < radius:
                    dx = px - radius
                    in_track = dx * dx + dy * dy <= radius * radius
                else:
                    dx = px - (W - radius)
                    in_track = dx * dx + dy * dy <= radius * radius
            if not in_track:
                continue
            if fill_w > 0.0 and px <= fill_w:
                in_fill = False
                if px >= radius and px <= fill_w - radius:
                    in_fill = True
                elif px < radius:
                    dx = px - radius
                    in_fill = dx * dx + dy * dy <= radius * radius
                else:
                    dx = px - (fill_w - radius)
                    in_fill = dx * dx + dy * dy <= radius * radius
                if in_fill:
                    t = px / fill_w
                    r = start[0] + (end[0] - start[0]) * t
                    g = start[1] + (end[1] - start[1]) * t
                    b = start[2] + (end[2] - start[2]) * t
                else:
                    r, g, b = track
            else:
                r, g, b = track
            idx = row + (x // supersample)
            acc_r[idx] += r
            acc_g[idx] += g
            acc_b[idx] += b
            acc_a[idx] += 1

    pixels = bytearray(width * height * 4)
    for idx in range(width * height):
        count = acc_a[idx]
        base = idx * 4
        if count == 0:
            continue
        pixels[base] = min(255, int(round(acc_r[idx] / count)))
        pixels[base + 1] = min(255, int(round(acc_g[idx] / count)))
        pixels[base + 2] = min(255, int(round(acc_b[idx] / count)))
        pixels[base + 3] = min(255, int(round(255.0 * count / samples)))
    return _png(width, height, bytes(pixels))


def bar_images_b64(ratio: float, severity: str) -> Tuple[str, str]:
    light = base64.b64encode(render_bar_png(ratio, "light", severity)).decode("ascii")
    dark = base64.b64encode(render_bar_png(ratio, "dark", severity)).decode("ascii")
    return light, dark


CHART_SERIES_COLORS: Dict[str, Dict[str, RGB]] = {
    "qodercn-local": {"light": (111, 175, 150), "dark": (143, 199, 168)},
    "claude-code": {"light": (216, 158, 122), "dark": (233, 191, 156)},
}
CHART_FALLBACK_COLORS: Dict[str, List[RGB]] = {
    "light": [(145, 158, 196), (192, 154, 171), (151, 170, 132)],
    "dark": [(168, 184, 216), (211, 169, 186), (178, 198, 160)],
}
CHART_LABEL_COLORS: Dict[str, RGB] = {
    "light": (114, 124, 136),
    "dark": (155, 166, 181),
}
CHART_GRID_COLORS: Dict[str, Tuple[int, int, int, int]] = {
    "light": (140, 150, 165, 40),
    "dark": (190, 200, 215, 34),
}
DIGIT_FONT = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "001", "010", "010"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
}


def render_daily_chart_png(
    labels: List[str],
    series: List[Tuple[RGB, List[float]]],
    variant: str = "light",
    width: int = 600,
    height: int = 190,
) -> bytes:
    variant = variant if variant in CHART_LABEL_COLORS else "light"
    width = max(1, int(width))
    height = max(1, int(height))
    count = len(labels)
    if count == 0 or not series:
        return _png(1, 1, b"\x00\x00\x00\x00")

    pixels = bytearray(width * height * 4)

    def fill_rect(x0: int, y0: int, x1: int, y1: int, rgba: Tuple[int, ...]) -> None:
        x0 = max(0, min(width, x0))
        x1 = max(0, min(width, x1))
        y0 = max(0, min(height, y0))
        y1 = max(0, min(height, y1))
        if x1 <= x0 or y1 <= y0:
            return
        row = bytes(rgba) * (x1 - x0)
        for yy in range(y0, y1):
            offset = (yy * width + x0) * 4
            pixels[offset : offset + len(row)] = row

    normalized: List[Tuple[RGB, List[float]]] = []
    for color, values in series:
        vals: List[float] = []
        for index in range(count):
            raw = values[index] if index < len(values) else 0
            try:
                vals.append(max(0.0, float(raw)))
            except (TypeError, ValueError):
                vals.append(0.0)
        normalized.append((color, vals))

    max_total = 0.0
    for index in range(count):
        total = sum(vals[index] for _, vals in normalized)
        if total > max_total:
            max_total = total
    if max_total <= 0.0:
        max_total = 1.0

    font_scale = 3 if width >= 420 else 2
    label_height = 5 * font_scale
    top_margin = 8
    bottom_margin = label_height + 7
    plot_bottom = max(top_margin + 2, height - bottom_margin)
    plot_height = max(1, plot_bottom - top_margin)
    left = 6
    right = 6
    plot_width = max(1, width - left - right)
    slot_width = plot_width / float(count)
    bar_width = max(3, int(slot_width * 0.62))

    grid = CHART_GRID_COLORS[variant]
    for fraction in (0.0, 0.5, 1.0):
        gy = int(round(plot_bottom - fraction * plot_height))
        fill_rect(left, gy, width - right, min(height, gy + 1), grid)

    for index in range(count):
        x0 = int(round(left + index * slot_width + (slot_width - bar_width) / 2.0))
        x1 = x0 + bar_width
        if x1 > width - right:
            x1 = width - right
            x0 = max(left, x1 - bar_width)
        cumulative = 0.0
        segments: List[Tuple[int, int, RGB]] = []
        for color, vals in normalized:
            value = vals[index]
            if value <= 0.0:
                continue
            previous = cumulative
            cumulative += value
            y_top = int(round(plot_bottom - cumulative / max_total * plot_height))
            y_bottom = int(round(plot_bottom - previous / max_total * plot_height))
            y_top = max(top_margin, y_top)
            if y_bottom <= y_top:
                y_bottom = min(plot_bottom, y_top + 1)
                if y_top >= y_bottom:
                    y_top = max(top_margin, y_bottom - 1)
            segments.append((y_top, y_bottom, color))
        for y_top, y_bottom, color in segments:
            fill_rect(x0, y_top, x1, y_bottom, color + (255,))
        if segments:
            y_top, y_bottom, _ = segments[-1]
            if y_bottom - y_top >= 4 and x1 - x0 >= 6:
                for cx, cy in (
                    (x0, y_top),
                    (x0 + 1, y_top),
                    (x0, y_top + 1),
                    (x1 - 1, y_top),
                    (x1 - 2, y_top),
                    (x1 - 1, y_top + 1),
                ):
                    offset = (cy * width + cx) * 4
                    pixels[offset : offset + 4] = b"\x00\x00\x00\x00"

    label_color = CHART_LABEL_COLORS[variant] + (255,)
    label_y = min(max(0, height - label_height), plot_bottom + 6)
    for index, label in enumerate(labels):
        chars = [ch for ch in str(label) if ch in DIGIT_FONT]
        if not chars:
            continue
        columns = len(chars) * 3 + (len(chars) - 1)
        text_width = columns * font_scale
        x_start = int(round(left + index * slot_width + (slot_width - text_width) / 2.0))
        for char_index, char in enumerate(chars):
            glyph_x = x_start + char_index * 4 * font_scale
            for row_index, row_bits in enumerate(DIGIT_FONT[char]):
                for col_index, bit in enumerate(row_bits):
                    if bit != "1":
                        continue
                    gx = glyph_x + col_index * font_scale
                    gy = label_y + row_index * font_scale
                    fill_rect(gx, gy, gx + font_scale, gy + font_scale, label_color)

    return _png(width, height, bytes(pixels))


def chart_images_b64(
    labels: List[str],
    series_by_source: Dict[str, List[float]],
    width: int = 600,
    height: int = 190,
) -> Tuple[str, str]:
    rendered: List[str] = []
    for variant in ("light", "dark"):
        series: List[Tuple[RGB, List[float]]] = []
        fallback_index = 0
        for source_id, values in series_by_source.items():
            palette = CHART_SERIES_COLORS.get(source_id)
            if palette is not None:
                color = palette[variant]
            else:
                fallback = CHART_FALLBACK_COLORS[variant]
                color = fallback[fallback_index % len(fallback)]
                fallback_index += 1
            series.append((color, values))
        png = render_daily_chart_png(labels, series, variant, width, height)
        rendered.append(base64.b64encode(png).decode("ascii"))
    return rendered[0], rendered[1]
