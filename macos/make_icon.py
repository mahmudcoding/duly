"""Draws the Duly app icon as a macOS .iconset folder: the app's logo (a calendar with a check
mark) in white on an indigo rounded square.

    python make_icon.py build/AppIcon.iconset && iconutil -c icns build/AppIcon.iconset

Drawn 4 times larger and scaled down for smooth edges; the smallest sizes get thicker lines.
"""

import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

S, K, HALF = 1024, 4, 412  # macOS icon grid: an 824 px rounded square on a 1024 px canvas
TOP, BOTTOM = (104, 96, 248), (61, 52, 205)  # indigo gradient
WHITE = (255, 255, 255)
LINE = 50
CAL = (284, 318, 740, 760, 86)  # calendar: left, top, right, bottom, corner radius
RINGS = ((420, 250, 420, 372), (604, 250, 604, 372))
CHECK = ((404, 566), (482, 644), (632, 494))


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

    t = np.linspace(0, 1, s, dtype=np.float32)[:, None]
    column = np.array(TOP, np.float32) * (1 - t) + np.array(BOTTOM, np.float32) * t
    background = Image.fromarray(column.astype(np.uint8)[:, None, :]).resize((s, s)).convert("RGBA")
    glow = (np.clip(1 - t / 0.55, 0, 1) * 26).astype(np.uint8)  # a soft light from the top
    background.alpha_composite(Image.fromarray(np.dstack([np.full((s, 1), 255, np.uint8)] * 3 + [glow])).resize((s, s)))
    out.paste(background, (0, 0), shape)

    glyph = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(glyph)
    w = q(LINE * weight)
    left, top, right, bottom, radius = CAL
    d.rounded_rectangle((q(left) - w / 2, q(top) - w / 2, q(right) + w / 2, q(bottom) + w / 2), radius=q(radius) + w / 2, fill=WHITE)
    d.rounded_rectangle((q(left) + w / 2, q(top) + w / 2, q(right) - w / 2, q(bottom) - w / 2), radius=max(1, q(radius) - w / 2),
                        fill=(0, 0, 0, 0))
    for x1, y1, x2, y2 in RINGS:
        stroke(d, [(q(x1), q(y1)), (q(x2), q(y2))], w, WHITE)
    stroke(d, [(q(x), q(y)) for x, y in CHECK], w * 1.08, WHITE)

    lift = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    lift.paste((20, 16, 80, 110), (0, q(8)), glyph.getchannel("A"))
    out.alpha_composite(lift.filter(ImageFilter.GaussianBlur(q(10))))
    out.alpha_composite(glyph)
    return out.resize((S, S), Image.BOX)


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
    print(f"icon written to {out} ({time.time() - started:.1f} s)")


if __name__ == "__main__":
    main()
