"""Morning slip: event addresses and QR codes under the headlines."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from custom_components.tiny_press.const import PAPER_DOTS
from custom_components.tiny_press.generators import morning
from custom_components.tiny_press.generators.feeds import FeedItem
from custom_components.tiny_press.render import layout
from custom_components.tiny_press.render.qr import qr_image

DAY = date(2026, 11, 28)


@pytest.mark.parametrize(
    ("raw", "short"),
    [
        (None, ""),
        ("", ""),
        ("Library", "Library"),
        ("12 Oak St, Springfield, IL 62704, USA", "12 Oak St, Springfield"),
        ("Rec Center\n400 Elm Ave\nSpringfield", "Rec Center"),
        ("  Room   2B  ", "Room 2B"),
    ],
)
def test_short_location(raw: str | None, short: str) -> None:
    assert morning.short_location(raw) == short


def test_long_location_is_cut() -> None:
    short = morning.short_location("x" * 100)
    assert len(short) == morning.MAX_LOCATION and short.endswith("…")


def test_events_carry_their_location() -> None:
    raw = {
        "calendar.family": [
            {
                "summary": "Dentist",
                "start": "2026-11-28T09:30:00-06:00",
                "location": "Smile Dental, 9 Main St, Springfield, IL",
            },
            {"summary": "Trash day", "start": "2026-11-28"},
        ]
    }
    events, _more = morning.build_events(raw, DAY, lambda d: d)
    by_title = {e.title: e for e in events}
    assert by_title["Dentist"].location == "Smile Dental, 9 Main St"
    assert by_title["Trash day"].location == ""


def _slip(qr: bool, links: list[str | None]) -> morning.MorningSlip:
    items = tuple(
        FeedItem(f"Story number {i}", link, datetime(2026, 11, 28))
        for i, link in enumerate(links, 1)
    )
    events = (
        morning.Event(
            "9:30 AM", "Dentist", False, (2, "09:30"), "Smile Dental, 9 Main St"
        ),
        morning.Event("All day", "Trash day", True, (0, "trash day")),
    )
    return morning.MorningSlip(
        DAY, None, events, 0, headlines=("News", items), headline_qr=qr
    )


def test_qr_row_fits_three_across() -> None:
    links = [f"https://news.example.com/2026/11/28/story-{i}.html" for i in range(3)]
    row = layout.qr_row(576, links)
    assert row is not None and row.width == 576
    assert layout.qr_row(384, links).height > row.height  # two per row on 58 mm
    assert layout.qr_row(576, ["", ""]) is None
    assert qr_image("x" * 2000, 170) is None  # too dense to scan: left out


@pytest.mark.parametrize("width", PAPER_DOTS.values())
def test_slip_with_addresses_and_qr_codes(width: int) -> None:
    footer = layout.Footer("Morning slip", "MS12", DAY)
    links = [f"https://news.example.com/story-{i}" for i in range(3)]
    with_qr = layout.morning_page(width, _slip(True, links), footer).render()[0]
    without = layout.morning_page(width, _slip(False, links), footer).render()[0]
    assert with_qr.height > without.height
    # Headlines without links get no QR row.
    no_links = layout.morning_page(width, _slip(True, [None, None]), footer)
    assert (
        no_links.render()[0].height
        == layout.morning_page(width, _slip(False, [None, None]), footer)
        .render()[0]
        .height
    )


def test_photos_print_with_capped_ink() -> None:
    from PIL import Image

    from custom_components.tiny_press.render.canvas import PHOTO_INK, Canvas

    black = Image.new("L", (400, 300), 0)
    for max_ink, expect in ((1.0, 1.0), (PHOTO_INK, PHOTO_INK)):
        canvas = Canvas(576)
        canvas.image(black, max_ink=max_ink)
        block = canvas.blocks[-1]
        inner = block.crop(
            ((576 - canvas.inner) // 2, 0, (576 + canvas.inner) // 2, block.height)
        )
        dots = sum(1 for p in inner.get_flattened_data() if p == 0) / (
            inner.width * inner.height
        )
        assert abs(dots - expect) < 0.03
