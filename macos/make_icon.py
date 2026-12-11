"""Draws the Duly app icon as a macOS .iconset folder: one bold white check mark on a violet-to-indigo
rounded square, nothing else (the logo the app and the slides use too).

    python make_icon.py build/AppIcon.iconset && iconutil -c icns build/AppIcon.iconset

Drawn 4 times larger and scaled down for smooth edges; the smallest sizes get thicker lines.
"""

import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

S, K, HALF = 1024, 4, 412  # macOS icon grid: an 824 px rounded square on a 1024 px canvas
TOP, BOTTOM = (124, 108, 255), (67, 56, 202)  # violet at the top left to indigo at the bottom right
WHITE = (255, 255, 255)
LINE = 96
CHECK = ((330, 522), (450, 642), (694, 398))  # short arm, corner, long arm: optically centred


def squircle(size: int, half: float, n: float = 5.0) -> Image.Image:
    r = (np.abs(np.arange(size, dtype=np.float32) - (size - 1) / 2) / half) ** n
    return Image.fromarray(((r[None, :] + r[:, None]) <= 1.0).astype(np.uint8) * 255, "L")


def stroke(d: ImageDraw.ImageDraw, points, width: float, color) -> None:
    """A line through `points` with round ends and joins (a dense run of discs)."""
    r = width / 2
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        for t in np.linspace(0, 1, max(1, int(np.hypot(x2 - x1, y2 - y1))) + 1):
            x, y = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
            d.ellipse((x - r, y - r, x + r, y + r), fill=color)


def icon(weight: float = 1.0, shadow: bool = True) -> Image.Image:
    s, q = S * K, lambda v: v * K
    shape = squircle(s, q(HALF))
    out = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    if shadow:
        below = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        below.paste((20, 16, 80, 90), (0, q(12)), shape)
        out.alpha_composite(below.filter(ImageFilter.GaussianBlur(q(16))))

    out.paste(gradient(s), (0, 0), shape)

    out.alpha_composite(check(s, weight))
    return out.resize((S, S), Image.BOX)


def gradient(s: int) -> Image.Image:
    """Diagonal violet-to-indigo, with a faint light from the top."""
    x = np.linspace(0, 1, s, dtype=np.float32)
    t = (x[None, :] + x[:, None]) / 2
    rgb = np.array(TOP, np.float32) * (1 - t[..., None]) + np.array(BOTTOM, np.float32) * t[..., None]
    rgb += (np.clip(1 - x[:, None] / 0.5, 0, 1) * 14)[..., None]
    return Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8)).convert("RGBA")


def check(s: int, weight: float = 1.0, scale: float = 1.0) -> Image.Image:
    """The white check mark, with round ends, on a transparent canvas of s x s."""
    q = lambda v: (512 + (v - 512) * scale) * s / S
    glyph = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    stroke(ImageDraw.Draw(glyph), [(q(x), q(y)) for x, y in CHECK], LINE * weight * scale * s / S, WHITE)
    return glyph


def bot_picture(path: Path) -> None:
    """The Telegram bot's picture: the same mark, full bleed, small enough for Telegram's round crop."""
    s = S * K
    pic = gradient(s)
    pic.alpha_composite(check(s, 1.0, 0.95))
    pic.convert("RGB").resize((640, 640), Image.LANCZOS).save(path)


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "AppIcon.iconset")
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()
    masters = {}
    for weight in (1.0, 1.2, 1.5):
        masters[weight] = icon(weight, shadow=weight < 1.4)
        print(f"  drawn at line weight {weight} ({time.time() - started:.1f} s)", flush=True)
    for size in (16, 32, 128, 256, 512):
        for scale, suffix in ((1, ""), (2, "@2x")):
            px = size * scale
            weight = 1.5 if px <= 32 else 1.2 if px <= 64 else 1.0
            masters[weight].resize((px, px), Image.LANCZOS).save(out / f"icon_{size}x{size}{suffix}.png")
    masters[1.0].save(out.parent / "icon_preview.png")
    bot_picture(out.parent / "bot_picture.png")
    print(f"icon written to {out} ({time.time() - started:.1f} s)")


if __name__ == "__main__":
    main()
