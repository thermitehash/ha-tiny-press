"""Build the full-width banner pictures in data/pictures.json.

Run by a developer (not at runtime) after changing the picture list below:

    # Noto Emoji, black-and-white (SIL Open Font License 1.1):
    # https://github.com/google/fonts/tree/main/ofl/notoemoji
    python script/build_ascii_art.py path/to/NotoEmoji[wght].ttf

Each picture is a Noto Emoji drawing turned into dense ASCII art by
``render/ascii.py``, at 64 characters across (80 mm paper) and 40 (58 mm).
Only the resulting text is bundled; the font isn't. Pictures are everyday,
non-devotional objects, in line with the holiday review (see
docs/roadmap.md).
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from custom_components.tiny_press.render.ascii import to_ascii  # noqa: E402

OUT = ROOT / "custom_components/tiny_press/data/pictures.json"

# Art name (as in observances.json) -> emoji. Dreidel and pi have no fitting
# emoji and keep their small hand-made art.
PICTURES = {
    "lantern": "\U0001f3ee",
    "mooncake": "\U0001f96e",
    "harvest_moon": "\U0001f315",
    "floating_lanterns": "\U0001f3ee",
    "apple_honey": "\U0001f36f",
    "candle": "\U0001f56f",
    "harvest_hut": "\U0001f6d6",
    "masks": "\U0001f3ad",
    "flatbread": "\U0001fad3",
    "night_lantern": "\U0001f303",
    "sweets": "\U0001f36c",
    "shared_meal": "\U0001f372",
    "sun_pot": "\U0001f35a",
    "color_splash": "\U0001f3a8",
    "fireworks": "\U0001f386",
    "diya": "\U0001fa94",
    "flower_carpet": "\U0001f33c",
    "wheat": "\U0001f33e",
    "lamps": "\U0001fa94",
    "mountain_sun": "\U0001f304",
    "lotus_lantern": "\U0001fab7",
    "tree_leaf": "\U0001f333",
    "egg": "\U0001f95a",
    "fir_tree": "\U0001f332",
    "fruit_basket": "\U0001f9fa",
    "sunrise": "\U0001f305",
    "land_river": "\U0001f3de",
    "marigold": "\U0001f33c",
    "heart": "❤",
    "pumpkin": "\U0001f383",
    "confetti": "\U0001f38a",
    "celebrate": "\U0001f389",
    "cake": "\U0001f382",
    "star": "⭐",
    "apple": "\U0001f34e",
    "globe": "\U0001f30d",
    "wave": "\U0001f30a",
    "rocket": "\U0001f680",
    "drop": "\U0001f4a7",
    "bee": "\U0001f41d",
    "moon": "\U0001f319",
    "paw": "\U0001f43e",
    "atom": "⚛",
    "asteroid": "☄",
    "flower": "\U0001f338",
    "sun": "☀",
    "leaf": "\U0001f342",
    "snowflake": "❄",
}
WIDE, NARROW = 64, 40
MAX_ROWS = {WIDE: 30, NARROW: 20}  # keeps the slip from getting too long


def emoji(face: ImageFont.FreeTypeFont, char: str) -> Image.Image:
    """Draw one emoji large, cropped with a small margin."""
    size = face.size
    img = Image.new("L", (int(size * 1.4), int(size * 1.4)), 255)
    ImageDraw.Draw(img).text(
        (img.width / 2, img.height / 2), char, font=face, fill=0, anchor="mm"
    )
    left, top, right, bottom = ImageOps.invert(img).getbbox()
    margin = size // 12
    return img.crop((left - margin, top - margin, right + margin, bottom + margin))


def fit(img: Image.Image, cols: int) -> tuple[str, ...]:
    """Full width, unless that would be too tall: then narrower, centered."""
    lines = to_ascii(img, cols)
    use = cols
    while len(lines) > MAX_ROWS[cols] and use > cols // 2:
        use -= 2
        lines = to_ascii(img, use)
    pad = cols - use  # fill the sides with the same background texture
    if pad:
        left = pad // 2
        weave = (".'", ":.")
        lines = tuple(
            "".join(weave[r % 2][c % 2] for c in range(left))
            + line
            + "".join(weave[r % 2][(left + use + c) % 2] for c in range(pad - left))
            for r, line in enumerate(lines)
        )
    return lines


def main() -> None:
    """Render every picture at both widths."""
    face = ImageFont.truetype(sys.argv[1], 700)
    pictures = {}
    for name, char in PICTURES.items():
        img = emoji(face, char)
        pictures[name] = {
            "wide": list(fit(img, WIDE)),
            "narrow": list(fit(img, NARROW)),
        }
        print(name, len(pictures[name]["wide"]), "rows")
    OUT.write_text(
        json.dumps(
            {
                "source": "Drawn from Noto Emoji (black and white), copyright 2013 "
                "Google LLC, SIL Open Font License 1.1, by script/build_ascii_art.py.",
                "pictures": pictures,
            },
            indent=1,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
