#!/usr/bin/env python3
"""Generate Swiss-minimalist PWA icons for kunstArchiv (framed aperture + signal dot)."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw

ICONS_DIR = Path(__file__).resolve().parent.parent / "public" / "icons"

SVG_CONTENT = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512" role="img" aria-label="kunstArchiv">
  <rect width="512" height="512" fill="#111111"/>
  <rect x="148" y="148" width="216" height="216" fill="none" stroke="#FAFAFA" stroke-width="24"/>
  <line x1="148" y1="296" x2="364" y2="296" stroke="#FAFAFA" stroke-width="18"/>
  <circle cx="256" cy="222" r="24" fill="#2FA66A"/>
</svg>
"""


def draw_icon(size: int, maskable: bool = False) -> Image.Image:
    scale = 4
    canvas = size * scale
    img = Image.new("RGB", (canvas, canvas), "#111111")
    draw = ImageDraw.Draw(img)

    factor = canvas / 512.0
    inset = 0.88 if maskable else 1.0
    c = 256.0

    def p(x: float, y: float) -> tuple[float, float]:
        return ((c + (x - c) * inset) * factor, (c + (y - c) * inset) * factor)

    half = 12.0 * inset
    # Outer square frame
    draw.rectangle([p(148 - half, 148 - half), p(364 + half, 364 + half)], fill="#FAFAFA")
    draw.rectangle([p(148 + half, 148 + half), p(364 - half, 364 - half)], fill="#111111")

    # Inner horizon divider line
    bar = 9.0 * inset
    draw.rectangle([p(148, 296 - bar), p(364, 296 + bar)], fill="#FAFAFA")

    # Green sun/aperture dot
    cx, cy = p(256.0, 222.0)
    r = 24.0 * inset * factor
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill="#2FA66A")

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    (ICONS_DIR / "icon.svg").write_text(SVG_CONTENT, encoding="utf-8")
    draw_icon(192, maskable=False).save(ICONS_DIR / "icon-192.png", format="PNG", optimize=True)
    draw_icon(512, maskable=False).save(ICONS_DIR / "icon-512.png", format="PNG", optimize=True)
    draw_icon(512, maskable=True).save(ICONS_DIR / "icon-512-maskable.png", format="PNG", optimize=True)
    print(f"Generated kunstArchiv icons in {ICONS_DIR}")


if __name__ == "__main__":
    main()
