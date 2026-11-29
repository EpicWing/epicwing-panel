#!/usr/bin/env python3
# ruff: noqa: S311 - seeded random numbers draw the pictures, nothing secret
"""Draws the bundled server card backgrounds into backend/card_backgrounds.

The motifs are generated, not photos, so there are no licence questions. Run it again
after changing a motif; each file is written as WebP at card size (960 x 480).

    python3 scripts/generate-card-backgrounds.py

Needs Pillow. Adding a motif by hand works too: put an image into
backend/card_backgrounds and add an entry to manifest.json.
"""

import math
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


def ridge(
    seed: int, base: float, amp: float, waves: int, rough: float
) -> list[tuple[float, float]]:
    rnd = random.Random(seed)
    phases = [rnd.uniform(0, math.tau) for _ in range(waves)]
    pts = []
    for x in range(0, W + 8, 8):
        y = base
        for i, ph in enumerate(phases):
            f = (i + 1) * 1.7
            y += math.sin(x / W * math.tau * f / 2 + ph) * amp / (i + 1)
        y += rnd.uniform(-rough, rough)
        pts.append((x, y))
    return pts


def fill_below(
    img: Image.Image, pts: list[tuple[float, float]], color: Color, blur: float = 0
) -> None:
    layer = Image.new("L", (W, H), 0)
    ImageDraw.Draw(layer).polygon([*pts, (W, H), (0, H)], fill=255)
    if blur:
        layer = layer.filter(ImageFilter.GaussianBlur(blur))
    img.paste(Image.new("RGB", (W, H), color), mask=layer)


def grain(img: Image.Image, amount: int = 6, seed: int = 1) -> Image.Image:
    rnd = random.Random(seed)
    noise = Image.new("L", (W, H))
    noise.putdata([128 + rnd.randint(-amount, amount) for _ in range(W * H)])
    return ImageChops.add(img, Image.merge("RGB", [noise] * 3), 1, -128)


def stars(
    img: Image.Image, count: int, seed: int, max_y: float, color: Color = (255, 244, 220)
) -> None:
    rnd = random.Random(seed)
    draw = ImageDraw.Draw(img)
    for _ in range(count):
        x, y = rnd.uniform(0, W), rnd.uniform(0, max_y) ** 1.2 / max_y**0.2
        a = rnd.uniform(0.2, 0.9)
        r = rnd.choice([0.6, 0.8, 1.0, 1.4])
        draw.ellipse([x - r, y - r, x + r, y + r], fill=lerp((0, 0, 0), color, a))


# --- motifs -------------------------------------------------------------------------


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


def blocks() -> Image.Image:
    """Voxel landscape: stepped hills of grass and earth blocks, a few block trees."""
    sky = (120, 140, 180)
    img = vertical((40, 70, 130), (170, 140, 130), sky)
    glow(img, W * 0.72, H * 0.3, 70, (255, 214, 150), 0.9)
    rnd = random.Random(7)
    # Back to front: each layer is lower, bigger and less hazy.
    for size, base, fog in [(20, 0.5, 0.55), (28, 0.64, 0.28), (40, 0.8, 0.0)]:
        draw = ImageDraw.Draw(img)
        level = round(base * H / size)
        cols = W // size + 2
        for i in range(cols):
            level += rnd.choice([-1, 0, 0, 0, 1])
            level = max(round(base * H / size) - 3, min(round(base * H / size) + 2, level))
            x0, top = i * size, level * size
            grass = lerp((76, 150, 64), sky, fog)
            draw.rectangle([x0, top, x0 + size - 1, top + size // 3], fill=grass)
            for y in range(top + size // 3, H, size):
                tone = rnd.uniform(0.82, 1.05)
                earth = lerp(tuple(int(c * tone) for c in (110, 76, 48)), sky, fog)
                draw.rectangle([x0, y, x0 + size - 1, y + size - 1], fill=earth)
            if fog == 0.0 and rnd.random() < 0.07:
                # A block tree: trunk and a square crown.
                tx = x0 + size // 3
                draw.rectangle([tx, top - size * 2, tx + size // 3, top], fill=(84, 58, 36))
                draw.rectangle(
                    [tx - size, top - size * 3.4, tx + size * 1.3, top - size * 1.6],
                    fill=(40, 110, 48),
                )
    return grain(img, 5, 7)


def city_night() -> Image.Image:
    """City at night: skyline with lit windows, neon haze and a wet street glow."""
    img = vertical((14, 12, 34), (60, 24, 70), (32, 18, 60))
    glow(img, W * 0.3, H * 0.75, 260, (230, 60, 140), 0.45)
    glow(img, W * 0.8, H * 0.7, 220, (40, 150, 230), 0.4)
    stars(img, 60, 3, H * 0.35)
    rnd = random.Random(11)
    for depth, (color, hmin, hmax) in enumerate(
        [((30, 22, 52), 120, 260), ((20, 16, 36), 160, 330), ((10, 9, 20), 200, 380)]
    ):
        draw = ImageDraw.Draw(img)
        x = -20
        while x < W:
            bw = rnd.randint(40, 90)
            bh = rnd.randint(hmin, hmax)
            top = H - bh
            draw.rectangle([x, top, x + bw, H], fill=color)
            if depth > 0:
                for wy in range(top + 10, H - 10, 12):
                    for wx in range(x + 6, x + bw - 6, 10):
                        if rnd.random() < 0.28:
                            lit = rnd.choice([(255, 210, 120), (255, 120, 200), (120, 210, 255)])
                            draw.rectangle([wx, wy, wx + 4, wy + 6], fill=lerp(color, lit, 0.55))
            x += bw + rnd.randint(2, 12)
    glow(img, W * 0.5, H * 1.05, 300, (255, 90, 170), 0.35)
    return grain(img, 6, 11)


def wasteland() -> Image.Image:
    """Rusty dusk: hazy sun over hills, scrap towers and a lonely radio mast."""
    img = vertical((70, 40, 32), (24, 18, 18), (140, 72, 40))
    glow(img, W * 0.35, H * 0.5, 90, (255, 170, 90), 0.9)
    fill_below(img, ridge(5, H * 0.62, 40, 4, 2), (78, 46, 34), 2)
    draw = ImageDraw.Draw(img)
    rnd = random.Random(5)
    for _ in range(7):
        x = rnd.uniform(0, W)
        w = rnd.uniform(14, 40)
        h = rnd.uniform(60, 150)
        draw.rectangle([x, H * 0.66 - h, x + w, H], fill=(46, 28, 24))
        draw.rectangle([x - 6, H * 0.66 - h, x + w + 6, H * 0.66 - h + 6], fill=(46, 28, 24))
    mx = W * 0.78
    draw.line([(mx, H * 0.2), (mx - 30, H * 0.7)], fill=(40, 24, 20), width=4)
    draw.line([(mx, H * 0.2), (mx + 30, H * 0.7)], fill=(40, 24, 20), width=4)
    for y in range(int(H * 0.28), int(H * 0.7), 26):
        t = (y - H * 0.2) / (H * 0.5)
        draw.line([(mx - 30 * t, y), (mx + 30 * t, y)], fill=(40, 24, 20), width=2)
    fill_below(img, ridge(9, H * 0.8, 26, 3, 3), (30, 20, 18))
    return grain(img.filter(ImageFilter.GaussianBlur(0.8)), 7, 5)


def jungle() -> Image.Image:
    """Primeval jungle: misty peaks, layered canopy and big fern leaves in front."""
    img = vertical((70, 110, 100), (12, 30, 22), (40, 80, 64))
    glow(img, W * 0.6, H * 0.25, 160, (230, 240, 200), 0.45)
    for i, (base, amp, color) in enumerate(
        [(0.45, 70, (60, 96, 88)), (0.58, 50, (38, 74, 58)), (0.7, 36, (24, 54, 38))]
    ):
        fill_below(img, ridge(20 + i, H * base, amp, 5, 1.5), color, 3 - i)
    rnd = random.Random(21)
    canopy = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(canopy)
    for _ in range(90):
        x, y, r = rnd.uniform(0, W), rnd.uniform(H * 0.72, H), rnd.uniform(18, 46)
        d.ellipse([x - r, y - r, x + r, y + r], fill=255)
    img.paste(
        Image.new("RGB", (W, H), (14, 40, 24)), mask=canopy.filter(ImageFilter.GaussianBlur(2))
    )
    leaves = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(leaves)
    for cx, cy, ang in [(40, H + 20, -60), (W - 30, H + 10, -120), (W * 0.15, H + 40, -80)]:
        for k in range(14):
            a = math.radians(ang + k * 4)
            length = 260 - abs(k - 7) * 12
            ex, ey = cx + math.cos(a) * length, cy + math.sin(a) * length
            d.line([(cx, cy), (ex, ey)], fill=255, width=10)
    img.paste(
        Image.new("RGB", (W, H), (8, 24, 14)), mask=leaves.filter(ImageFilter.GaussianBlur(1.5))
    )
    return grain(img, 5, 21)


def pixel_world() -> Image.Image:
    """Pixel art world: a dusky sky, floating islands and a moon, drawn on a coarse grid."""
    small_w, small_h = W // 8, H // 8
    img = Image.new("RGB", (small_w, small_h))
    draw = ImageDraw.Draw(img)
    for y in range(small_h):
        draw.line([(0, y), (small_w, y)], fill=lerp((30, 40, 90), (180, 110, 150), y / small_h))
    draw.ellipse([86, 6, 98, 18], fill=(250, 240, 210))
    rnd = random.Random(31)
    for _ in range(40):
        draw.point((rnd.randrange(small_w), rnd.randrange(small_h // 2)), fill=(240, 230, 255))
    for ix, iy, iw in [(14, 22, 22), (60, 30, 16), (92, 24, 14)]:
        draw.rectangle([ix, iy, ix + iw, iy + 2], fill=(70, 170, 80))
        for row in range(3, 8):
            inset = row - 2
            draw.line([(ix + inset, iy + row), (ix + iw - inset, iy + row)], fill=(110, 76, 52))
    h = small_h * 0.72
    for x in range(small_w):
        h += rnd.choice([-1, 0, 0, 1])
        h = max(small_h * 0.62, min(small_h * 0.82, h))
        draw.line([(x, h), (x, small_h)], fill=(80, 56, 44))
        draw.point((x, h), fill=(86, 180, 84))
        draw.point((x, h + 1), fill=(70, 150, 70))
    return img.resize((W, H), Image.Resampling.NEAREST)


def meadow() -> Image.Image:
    """Bright, friendly meadow: rolling hills, soft clouds and a warm morning sun."""
    img = vertical((110, 170, 220), (70, 120, 70), (190, 210, 220))
    glow(img, W * 0.2, H * 0.2, 120, (255, 240, 200), 0.8)
    rnd = random.Random(41)
    clouds = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(clouds)
    for _ in range(14):
        x, y = rnd.uniform(0, W), rnd.uniform(H * 0.08, H * 0.4)
        for _k in range(5):
            r = rnd.uniform(20, 46)
            ox, oy = rnd.uniform(-50, 50), rnd.uniform(-10, 10)
            d.ellipse([x + ox - r, y + oy - r * 0.6, x + ox + r, y + oy + r * 0.6], fill=200)
    img.paste(
        Image.new("RGB", (W, H), (250, 250, 255)), mask=clouds.filter(ImageFilter.GaussianBlur(10))
    )
    for i, (base, amp, color) in enumerate(
        [(0.55, 40, (120, 170, 110)), (0.66, 50, (84, 150, 80)), (0.8, 40, (56, 120, 56))]
    ):
        fill_below(img, ridge(40 + i, H * base, amp, 3, 0.5), color, 2)
    draw = ImageDraw.Draw(img)
    for _ in range(120):
        x, y = rnd.uniform(0, W), rnd.uniform(H * 0.82, H)
        c = rnd.choice([(250, 230, 120), (250, 250, 250), (240, 150, 170)])
        draw.ellipse([x - 2, y - 2, x + 2, y + 2], fill=c)
    return grain(img, 4, 41)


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
    "blocks": blocks,
    "city-night": city_night,
    "wasteland": wasteland,
    "jungle": jungle,
    "pixel-world": pixel_world,
    "meadow": meadow,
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
