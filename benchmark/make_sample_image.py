#!/usr/bin/env python3
"""Generate benchmark/test.jpg: a synthetic, license-free sample image.

The image is generated here from scratch (no external source), so it has no
license/credit obligations and can be committed to the branch. It mimics the
production event photos: 3091x2048 RGB JPEG of exactly 879546 bytes (the size
of the original sample), benchmark numbers stay comparable.

Usage:
    .venv/bin/python benchmark/make_sample_image.py
"""

import io
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

WIDTH, HEIGHT = 3091, 2048
TARGET_BYTES = 879_546  # same file size as the original sample
OUT = Path(__file__).resolve().parent / "test.jpg"


def build_image(sigma):
    rng = random.Random(42)
    img = Image.new("RGB", (WIDTH, HEIGHT))

    sky = Image.new("RGB", (1, HEIGHT))
    for y in range(HEIGHT):
        t = y / HEIGHT
        sky.putpixel((0, y), (int(255 - 40 * t), int(235 - 45 * t), int(210 - 60 * t)))
    img = Image.merge("RGB", [sky.resize((WIDTH, HEIGHT)).split()[i] for i in range(3)])

    glow = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((WIDTH * 0.62, HEIGHT * 0.10, WIDTH * 0.78, HEIGHT * 0.26), fill=(255, 244, 214))
    glow = glow.filter(ImageFilter.GaussianBlur(120))
    img = Image.blend(img, Image.composite(glow, img, glow.convert("L")), 0.8)

    md = ImageDraw.Draw(img)
    horizon = int(HEIGHT * 0.42)
    points = (
        [(0, horizon)]
        + [(int(WIDTH * i / 24), horizon - rng.randint(30, 220)) for i in range(1, 24)]
        + [(WIDTH, horizon)]
    )
    md.polygon(points, fill=(168, 158, 150))

    y = horizon
    while y < HEIGHT:
        bw = rng.randint(120, 420)
        bh = rng.randint(120, max(HEIGHT - y, 121))
        x = rng.randint(-50, WIDTH - 50)
        shade = rng.randint(90, 190)
        md.rectangle((x, y, x + bw, y + bh), fill=(shade, shade - 10, shade - 20))
        for _ in range(bw * bh // 9000):
            wx = rng.randint(x + 6, x + bw - 14)
            wy = rng.randint(y + 6, y + bh - 14)
            md.rectangle((wx, wy, wx + 8, wy + 12), fill=(255, 230, 160) if rng.random() < 0.5 else (60, 60, 70))
        y += bh - rng.randint(0, 40)

    fg = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
    fd = ImageDraw.Draw(fg)
    fy = int(HEIGHT * 0.72)
    while fy < HEIGHT + 200:
        for fx in range(-100, WIDTH + 100, 90):
            fd.polygon([(fx, fy + 60), (fx + 90, fy + 60), (fx + 45, fy)], fill=(150, 80, 60))
        fy += 60
    img = Image.blend(img, fg, 0.85)

    grain = Image.merge("RGB", [Image.effect_noise((WIDTH, HEIGHT), sigma)] * 3)
    return Image.blend(img, grain, 0.05)


def jpeg_bytes(img, quality):
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def pad_to_target(data, target):
    """Pad with trailing bytes AFTER the EOI marker to reach the target size.

    Trailing bytes are ignored by JPEG decoders, and unlike a COM marker they
    are not copied into im.info['comment'] (PIL would otherwise embed them in
    every generated thumbnail).
    """
    if not data.endswith(b"\xff\xd9") or len(data) > target:
        return None
    return data + b"\x00" * (target - len(data))


def main():
    for sigma in (28, 20, 14, 10, 7, 5):
        img = build_image(sigma)
        for quality in range(95, 4, -1):
            data = jpeg_bytes(img, quality)
            padded = pad_to_target(data, TARGET_BYTES)
            if padded is not None:
                OUT.write_bytes(padded)
                check = Image.open(OUT)
                print(f"wrote {OUT} ({len(padded)} bytes, quality={quality}, sigma={sigma})")
                print(f"verify: {check.format} {check.size} {check.mode}, {OUT.stat().st_size} bytes on disk")
                assert check.size == (WIDTH, HEIGHT) and OUT.stat().st_size == TARGET_BYTES
                return
    raise SystemExit("could not hit target size; lower the grain sigma")


if __name__ == "__main__":
    main()
