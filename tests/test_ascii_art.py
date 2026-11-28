"""Full-width ASCII art: the converter, bundled pictures, banner and print."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from PIL import Image, ImageDraw
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from custom_components.tiny_press import jobs
from custom_components.tiny_press.const import DOMAIN, PAPER_DOTS
from custom_components.tiny_press.generators import morning, observances
from custom_components.tiny_press.render import layout
from custom_components.tiny_press.render.ascii import columns_for, to_ascii

from .fake_printer import FakePrinter

PRINTABLE = {chr(c) for c in range(32, 127)}
SERVICES = "custom_components.tiny_press.services"


def _drawing() -> Image.Image:
    """A simple line drawing: a circle with a cross inside."""
    img = Image.new("L", (400, 400), 255)
    draw = ImageDraw.Draw(img)
    draw.ellipse((60, 60, 340, 340), outline=0, width=14)
    draw.line((200, 90, 200, 310), fill=0, width=12)
    draw.line((90, 200, 310, 200), fill=0, width=12)
    return img


def _photo() -> Image.Image:
    """A soft gradient with a dark disc, like a photo."""
    img = Image.linear_gradient("L").resize((480, 360)).convert("RGB")
    ImageDraw.Draw(img).ellipse((160, 100, 320, 260), fill=(20, 20, 20))
    return img


def test_line_style_fills_the_width_with_no_blanks() -> None:
    lines = to_ascii(_drawing(), 64, "line")
    assert all(len(line) == 64 for line in lines)
    assert 20 <= len(lines) <= 40  # rows follow the picture's shape
    text = "".join(lines)
    assert " " not in text  # background is textured, not blank
    assert set(text) <= PRINTABLE
    assert sum(ch in "@#$%&8BMWQ" for ch in text) > 40  # the lines are heavy
    assert to_ascii(_drawing(), 64, "line") == lines  # deterministic


def test_photo_style_shades_by_brightness() -> None:
    lines = to_ascii(_photo(), 40, "photo")
    assert all(len(line) == 40 for line in lines)
    assert " " not in "".join(lines)  # even the lightest areas get a mark
    middle = lines[len(lines) // 2]
    assert sum(ch in "@#$%&8BMWQ" for ch in middle[16:24]) >= 4  # the dark disc


def test_columns_follow_the_paper() -> None:
    assert columns_for(PAPER_DOTS["80"]) == 64
    assert columns_for(PAPER_DOTS["58"]) == 40


def test_bundled_pictures() -> None:
    names = observances.picture_names()
    assert len(names) >= 45 and "rocket" in names
    for name in names:
        wide, narrow = observances.picture(name), observances.picture(name, False)
        assert {len(line) for line in wide} == {64}, name
        assert {len(line) for line in narrow} == {40}, name
        assert 10 <= len(wide) <= 30 and len(narrow) <= 20, name
        assert set("".join(wide) + "".join(narrow)) <= PRINTABLE - {" "}, name
    assert observances.picture("dreidel") == ()  # keeps its small art
    # Every picture a banner uses is real art, wide enough for the paper.
    for width in PAPER_DOTS.values():
        img = layout.ascii_art(width, observances.picture("lantern", width >= 500))
        assert img.width == width


@pytest.mark.parametrize("width", PAPER_DOTS.values())
def test_banner_uses_the_full_width_picture(width: int) -> None:
    day = date(2026, 3, 14)
    found = observances.todays(
        date(2026, 5, 1), to_local=lambda d: d, latitude=40
    )  # Space Day
    assert found and found[0].art_name == "rocket"
    footer = layout.Footer("Morning slip", "MS12", day)
    full = morning.MorningSlip(day, None, (), 0, banner=found[0])
    small = morning.MorningSlip(
        day,
        None,
        (),
        0,
        banner=observances.Observance("x", "fun", "X", "X day", found[0].art),
    )
    tall = layout.morning_page(width, full, footer).render()[0].height
    short = layout.morning_page(width, small, footer).render()[0].height
    assert tall > short  # the full-width picture replaced the small piece


async def _call(hass: HomeAssistant, **data) -> dict:
    return await hass.services.async_call(
        DOMAIN, "print_ascii_art", data, blocking=True, return_response=True
    )


async def test_print_ascii_art(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, printer: FakePrinter
) -> None:
    response = await _call(hass, picture="Rocket", title="Space Day")
    assert response["type"] == "ascii_art"

    www = Path(hass.config.path("www"))
    www.mkdir(parents=True, exist_ok=True)
    _photo().save(www / "photo.jpg")
    hass.config.allowlist_external_dirs = {str(www)}
    assert (await _call(hass, path=str(www / "photo.jpg")))["type"] == "ascii_art"
    _drawing().save(www / "drawing.png")
    await _call(hass, path=str(www / "drawing.png"), style="line")

    snapshot = (www / "photo.jpg").read_bytes()
    with patch(f"{SERVICES}.async_camera_snapshot", return_value=snapshot):
        await _call(hass, camera="camera.porch")
    with (
        patch(
            f"{SERVICES}.async_camera_snapshot",
            side_effect=HomeAssistantError("offline"),
        ),
        pytest.raises(ServiceValidationError, match="snapshot"),
    ):
        await _call(hass, camera="camera.porch")

    with pytest.raises(ServiceValidationError, match="no bundled picture"):
        await _call(hass, picture="unicorn")
    with pytest.raises(vol.Invalid):
        await _call(hass)  # needs a picture, a file or a camera
    with pytest.raises(vol.Invalid):
        await _call(hass, picture="rocket", camera="camera.porch")


def test_tall_pictures_get_fewer_columns() -> None:
    tall = Image.new("L", (100, 1000), 255)
    ImageDraw.Draw(tall).rectangle((30, 50, 70, 950), fill=0)
    lines = jobs.picture_ascii(tall, PAPER_DOTS["80"], "photo")
    assert len(lines) <= jobs.ASCII_MAX_ROWS
    assert len(lines[0]) < 64
