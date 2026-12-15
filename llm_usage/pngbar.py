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
