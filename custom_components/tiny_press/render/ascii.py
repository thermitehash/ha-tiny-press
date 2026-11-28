r"""Turn a picture into dense, full-width ASCII art.

Two styles:

* **line**: for line drawings such as emoji. Lines become heavy characters
  that follow their direction (``/ \\ | _``), the inside is shaded darker near
  the lines and lighter toward the middle, and the background is a light
  woven texture, so almost no paper is left blank.
* **photo**: for photos and camera snapshots. Brightness picks a character
  from a light-to-dark ramp; where a cell holds an edge, the character whose
  shape best matches it is used instead.

Characters are compared with how they look in the printer's own monospaced
font, so what prints is what was matched. Pure apart from reading the
bundled font; deterministic for a given picture.
"""

from __future__ import annotations

from functools import cache
from typing import Literal

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from .canvas import font

Style = Literal["line", "photo"]

GX, GY = 3, 6  # how finely each character cell is compared
SHAPES = list(".'`,:;-_~=+*!/\\|()<>[]{}^\"ilrtcvxzsoaeunJLTYVXZ17#%&@$8BMNWQ0OD")
RAMP = list(".'`^\",:;Il!i><~+?][}{1)(|tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$")
WEAVE = (".'", ":.")  # background texture: rows alternate, columns alternate
OUTSIDE, INSIDE_DARK, INSIDE_LIGHT = 205, 60, 218  # line style tones (0 = ink)
SMOOTH = 0.012  # cell variance below this (scaled) is shading, not an edge
MIN_LEVEL = 0.06  # photo style: the lightest areas still get a "." or "'"
DITHER = 0.12  # photo style: how much texture smooth areas get
BAYER = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))


@cache
def _glyphs() -> tuple[int, int, dict[str, list[float]], dict[str, float]]:
    """Each character's shape (GX x GY ink grid) and overall darkness."""
    face = font("mono", 24, True)
    adv = int(face.getlength("M"))
    ascent, descent = face.getmetrics()
    height = ascent + descent
    shapes: dict[str, list[float]] = {}
    darkness: dict[str, float] = {}
    for ch in set(SHAPES) | set(RAMP):
        img = Image.new("L", (adv, height), 0)
        ImageDraw.Draw(img).text(
            (0, 0), ch, font=face, fill=255, stroke_width=1, stroke_fill=255
        )
        darkness[ch] = sum(img.get_flattened_data()) / (adv * height * 255)
        small = img.resize((GX, GY), Image.Resampling.BOX)
        shapes[ch] = [p / 255 for p in small.get_flattened_data()]
    return adv, height, shapes, darkness


def cell_aspect() -> float:
    """Width over height of one printed character cell."""
    adv, height, _shapes, _dark = _glyphs()
    return adv / height


def _line_tones(img: Image.Image) -> tuple[Image.Image, Image.Image]:
    """Line art to ink tones, plus a mask of the background (255 = outside)."""
    gray = ImageOps.grayscale(img)
    lines = gray.point(lambda p: 0 if p < 128 else 255)
    gap = max(3, (img.width // 60) | 1)
    closed = lines.filter(ImageFilter.MinFilter(gap))  # close small gaps
    filled = ImageOps.expand(closed, 4, 255)
    ImageDraw.floodfill(filled, (0, 0), 128)
    filled = filled.crop((4, 4, filled.width - 4, filled.height - 4))
    outside = filled.point(lambda p: 255 if p == 128 else 0)
    outside = outside.filter(ImageFilter.MinFilter(gap))
    # Inside: darker close to the lines, lighter toward the middle.
    halo = lines.filter(ImageFilter.GaussianBlur(max(3, img.width // 30)))
    halo = ImageOps.autocontrast(halo)
    span = INSIDE_LIGHT - INSIDE_DARK
    inside = halo.point(lambda v: INSIDE_DARK + v * span // 255)
    tones = Image.composite(Image.new("L", gray.size, OUTSIDE), inside, outside)
    return ImageChops.darker(tones, lines), outside


def to_ascii(img: Image.Image, cols: int, style: Style = "line") -> tuple[str, ...]:
    """Convert ``img`` to ``cols`` characters per line (rows follow the shape)."""
    adv, height, shapes, darkness = _glyphs()
    if style == "line":
        tones, outside = _line_tones(img)
    else:
        gray = ImageOps.grayscale(img)
        # Spread the tones over the whole ramp, keeping some of the original
        # contrast so a bright sky doesn't turn grey.
        tones = ImageChops.blend(
            ImageOps.autocontrast(gray, cutoff=1), ImageOps.equalize(gray), 0.5
        )
        tones = tones.filter(ImageFilter.UnsharpMask(2, 80, 2))
        outside = None
    rows = max(1, round(cols * tones.height / tones.width * adv / height))
    big = tones.resize((cols * GX, rows * GY), Image.Resampling.LANCZOS)
    ink = [1 - p / 255 for p in big.get_flattened_data()]
    back = (
        list(outside.resize((cols, rows), Image.Resampling.BOX).get_flattened_data())
        if outside is not None
        else None
    )
    top = max(darkness.values())
    ramp = sorted(set(RAMP), key=darkness.__getitem__)
    width = cols * GX
    out: list[str] = []
    for r in range(rows):
        line: list[str] = []
        for c in range(cols):
            cell = [
                ink[(r * GY + y) * width + c * GX + x] * top
                for y in range(GY)
                for x in range(GX)
            ]
            mean = sum(cell) / len(cell)
            if back is not None and back[r * cols + c] > 128 and mean < 0.5 * top:
                line.append(WEAVE[r % 2][c % 2])  # plain background
                continue
            spread = sum((v - mean) ** 2 for v in cell) / len(cell)
            if spread < SMOOTH * top * top:  # shading: pick by darkness
                level = mean / top
                if style == "photo":
                    # A little ordered dither, so smooth areas get texture.
                    level += (BAYER[r % 4][c % 4] - 7.5) / 16 * DITHER
                    level = min(1.0, max(level, MIN_LEVEL))
                target = level * top
                line.append(min(ramp, key=lambda ch: abs(darkness[ch] - target)))
                continue
            best, score = ".", float("inf")
            for ch in SHAPES:  # an edge: the closest shape, at a fitting darkness
                shape = shapes[ch]
                diff = sum((a - b) ** 2 for a, b in zip(cell, shape, strict=True))
                diff += (mean - darkness[ch]) ** 2 * len(cell) * 2
                if diff < score:
                    best, score = ch, diff
            line.append(best)
        out.append("".join(line))
    return tuple(out)


def columns_for(width: int) -> int:
    """Characters across for full-width art: 64 on 80 mm paper, 40 on 58 mm."""
    return 64 if width >= 500 else 40
