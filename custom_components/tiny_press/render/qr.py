"""QR codes drawn as images, so several can sit side by side on a row.

The printer's own QR command prints one code per line; a drawn code can go
anywhere on the page. Uses segno (BSD licence, pure Python).
"""

from __future__ import annotations

from PIL import Image
import segno

MIN_MODULE = 3  # dots per module: smaller doesn't scan reliably on a receipt
QUIET = 2  # modules of white around the code


def qr_version(data: str) -> int | None:
    """Return the smallest QR version that holds ``data`` (None if none does)."""
    try:
        return segno.make_qr(data, error="l", boost_error=False).version
    except segno.DataOverflowError, ValueError:
        return None


def qr_image(data: str, box: int, version: int | None = None) -> Image.Image | None:
    """Draw a square QR code at most ``box`` dots wide (None if it can't fit).

    Uses the lowest error correction that still scans well on paper, so a
    long link stays as small as possible. ``version`` makes several codes
    the same size, so a row of them lines up.
    """
    if not data:
        return None
    try:
        code = segno.make_qr(data, error="l", boost_error=False, version=version)
    except segno.DataOverflowError, ValueError:
        return None
    modules = code.symbol_size(border=QUIET)[0]
    scale = box // modules
    if scale < MIN_MODULE:
        return None
    side = modules * scale
    img = Image.new("L", (side, side), 255)
    pixels = img.load()
    for y, row in enumerate(code.matrix_iter(scale=scale, border=QUIET)):
        for x, dark in enumerate(row):
            if dark:
                pixels[x, y] = 0
    return img
