#!/usr/bin/env python3
# ruff: noqa: S311 - seeded random numbers draw the pictures, nothing secret
"""Draws the bundled server card backgrounds into backend/card_backgrounds.

The motifs are generated, not photos, so there are no licence questions. Run it again
after changing a motif; each file is written as WebP at card size (960 x 480).

    python3 scripts/generate-card-backgrounds.py

Needs Pillow. Adding a motif by hand works too: put an image into
backend/card_backgrounds and add an entry to manifest.json.
"""

import random
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

W, H = 960, 480
OUT = Path(__file__).resolve().parents[1] / "backend" / "card_backgrounds"
Color = tuple[int, int, int]


def lerp(a: Color, b: Color, t: float) -> Color:
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


def vertical(top: Color, bottom: Color, mid: Color | None = None) -> Image.Image:
    img = Image.new("RGB", (W, H))
    draw = ImageDraw.Draw(img)
    for y in range(H):
        t = y / (H - 1)
        if mid is None:
            c = lerp(top, bottom, t)
        else:
            c = lerp(top, mid, t * 2) if t < 0.5 else lerp(mid, bottom, (t - 0.5) * 2)
        draw.line([(0, y), (W, y)], fill=c)
    return img


def glow(img: Image.Image, x: float, y: float, r: float, color: Color, strength: float) -> None:
    layer = Image.new("RGB", (W, H), (0, 0, 0))
    ImageDraw.Draw(layer).ellipse([x - r, y - r, x + r, y + r], fill=color)
    layer = layer.filter(ImageFilter.GaussianBlur(r * 0.6))
    blended = ImageChops.screen(img, Image.eval(layer, lambda v: int(v * strength)))
    img.paste(blended)


def grain(img: Image.Image, amount: int = 6, seed: int = 1) -> Image.Image:
    rnd = random.Random(seed)
    noise = Image.new("L", (W, H))
    noise.putdata([128 + rnd.randint(-amount, amount) for _ in range(W * H)])
    return ImageChops.add(img, Image.merge("RGB", [noise] * 3), 1, -128)


def epicwing() -> Image.Image:
    """Neutral default: dark graphite with a soft gold light and fine diagonal lines."""
    img = vertical((22, 21, 26), (12, 12, 15))
    glow(img, W * 0.82, H * 0.05, 260, (212, 160, 60), 0.55)
    glow(img, W * 0.1, H * 1.0, 220, (90, 70, 40), 0.35)
    lines = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(lines)
    for i in range(-H, W, 22):
        d.line([(i, H), (i + H, 0)], fill=14, width=1)
    img.paste(Image.new("RGB", (W, H), (220, 180, 100)), mask=lines)
    return grain(img, 5)


def circuit() -> Image.Image:
    """Bots and apps: a dark board with glowing traces and nodes."""
    img = vertical((14, 22, 30), (8, 12, 16))
    glow(img, W * 0.75, H * 0.3, 240, (40, 140, 170), 0.4)
    traces = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(traces)
    rnd = random.Random(51)
    grid = 24
    for _ in range(70):
        x, y = rnd.randrange(0, W, grid), rnd.randrange(0, H, grid)
        pts = [(x, y)]
        for _s in range(rnd.randint(2, 6)):
            if rnd.random() < 0.5:
                x += rnd.choice([-1, 1]) * grid * rnd.randint(1, 5)
            else:
                y += rnd.choice([-1, 1]) * grid * rnd.randint(1, 3)
            pts.append((x, y))
        d.line(pts, fill=rnd.randint(60, 150), width=2)
        d.ellipse([x - 4, y - 4, x + 4, y + 4], fill=200)
    soft = traces.filter(ImageFilter.GaussianBlur(4))
    img.paste(Image.new("RGB", (W, H), (60, 200, 220)), mask=Image.eval(soft, lambda v: v // 2))
    img.paste(Image.new("RGB", (W, H), (120, 220, 230)), mask=traces)
    return grain(img, 4, 51)


MOTIFS = {
    "epicwing": epicwing,
    "circuit": circuit,
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for key, draw in MOTIFS.items():
        path = OUT / f"{key}.webp"
        draw().save(path, "WEBP", quality=80, method=6)
        print(f"{path.name}: {path.stat().st_size // 1024} KiB")


if __name__ == "__main__":
    main()
