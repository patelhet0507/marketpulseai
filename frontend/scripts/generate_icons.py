"""Generate deterministic PWA PNG icons (no external dependencies).

Draws the MarketPulse mark: dark rounded square, blue pulse polyline, green dot.
Run: python scripts/generate_icons.py
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parents[1] / "public" / "icons"

BG = (15, 24, 42, 255)
BLUE = (79, 140, 255, 255)
GREEN = (47, 214, 160, 255)
TRANSPARENT = (0, 0, 0, 0)


def blend(base, over, alpha):
    return tuple(int(base[i] * (1 - alpha) + over[i] * alpha) for i in range(3)) + (255,)


def draw(size: int) -> list[list[tuple[int, int, int, int]]]:
    pixels = [[TRANSPARENT for _ in range(size)] for _ in range(size)]
    radius = size * 0.22
    for y in range(size):
        for x in range(size):
            # rounded square mask
            dx = max(radius - x, 0, x - (size - radius))
            dy = max(radius - y, 0, y - (size - radius))
            if dx * dx + dy * dy <= radius * radius:
                pixels[y][x] = BG

    def plot(x: float, y: float, color, thickness: float):
        for yy in range(max(0, int(y - thickness)), min(size, int(y + thickness) + 1)):
            for xx in range(max(0, int(x - thickness)), min(size, int(x + thickness) + 1)):
                if (xx - x) ** 2 + (yy - y) ** 2 <= thickness**2 and pixels[yy][xx][3] == 255:
                    pixels[yy][xx] = color

    # Pulse polyline in normalized coordinates.
    points = [(0.16, 0.62), (0.30, 0.62), (0.38, 0.36), (0.49, 0.78), (0.58, 0.24), (0.67, 0.62), (0.84, 0.62)]
    thickness = max(1.2, size * 0.022)
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        steps = int(max(abs(x2 - x1), abs(y2 - y1)) * size * 2) + 2
        for step in range(steps + 1):
            t = step / steps
            plot((x1 + (x2 - x1) * t) * size, (y1 + (y2 - y1) * t) * size, BLUE, thickness)
    # Green endpoint dot.
    cx, cy, r = 0.84 * size, 0.62 * size, size * 0.045
    for y in range(int(cy - r) - 1, int(cy + r) + 2):
        for x in range(int(cx - r) - 1, int(cx + r) + 2):
            if 0 <= x < size and 0 <= y < size and (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                pixels[y][x] = GREEN
    return pixels


def write_png(path: Path, size: int) -> None:
    pixels = draw(size)
    raw = b"".join(b"\x00" + bytes(channel for px in row for channel in px) for row in pixels)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # 8-bit RGBA
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    path.write_bytes(png)
    print(f"wrote {path} ({size}x{size}, {len(png)} bytes)")


if __name__ == "__main__":
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for size in (192, 512):
        write_png(OUT_DIR / f"icon-{size}.png", size)
