"""Movie outings on the morning slip: detection, matching, poster print."""

from __future__ import annotations

from datetime import date
import io
import logging
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from PIL import Image, ImageDraw
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.tiny_press.const import DOMAIN, PAPER_DOTS
from custom_components.tiny_press.fetch import TMDB_POSTER, TMDB_SEARCH
from custom_components.tiny_press.generators import morning, movies
from custom_components.tiny_press.render import layout

from .fake_printer import FakePrinter

DAY = date(2026, 11, 28)
KEY = "0123456789abcdef0123456789abcdef"
# A sample event, shaped as a calendar returns it.
SAMPLE = {
    "summary": "Movie - Disney's Starlight",
    "start": "2026-11-28T13:30:00-06:00",
    "location": "AMC CLASSIC Springfield 12\n100 Main St, Springfield, IL  62701, "
    "United States",
}


@pytest.mark.parametrize(
    ("summary", "location", "queries"),
    [
        (
            "Movie - Disney's Starlight",
            SAMPLE["location"],
            ("Disney's Starlight", "Starlight"),
        ),
        ("Movie: Wicked", "", ("Wicked",)),
        ("Wicked", "Regal Champaign Stadium 14", ("Wicked",)),
        ("Dune at AMC", "", ("Dune",)),
        ("Family movie night: Moana 2", "", ("Moana 2",)),
        ("\U0001f3ac Inside Out 2 (IMAX)", "", ("Inside Out 2",)),
        ("Movie night", "", None),  # names no film
        ("Hamilton", "Fox Theatre", None),  # a stage theater, not a cinema
        ("Drop off Sam", "Grandma's house", None),
        ("Lunch at Panera", "", None),
    ],
)
def test_detect(summary: str, location: str, queries: tuple | None) -> None:
    found = movies.detect({"summary": summary, "location": location})
    assert (found.queries if found else None) == queries


def _result(title: str, released: str, popularity: float = 10, poster: str = "/p.jpg"):
    return {
        "title": title,
        "original_title": title,
        "release_date": released,
        "popularity": popularity,
        "poster_path": poster,
    }


def test_pick_prefers_the_film_now_showing() -> None:
    results = [
        _result("Starlight", "1993-01-22", popularity=50),  # an old film, same name
        _result("Starlight", "2026-11-25", popularity=20),
        _result("Starlight Again", "2026-11-25"),
    ]
    assert movies.pick(results, "Disney's Starlight", DAY, True)["release_date"] == (
        "2026-11-25"
    )
    # At home any year goes, and the best-known film wins.
    assert movies.pick(results, "Starlight", DAY, False)["release_date"] == "1993-01-22"
    # Not a confident match: nothing.
    assert (
        movies.pick([_result("Star", "2026-11-25")], "Starlight Forever", DAY, True)
        is None
    )
    assert (
        movies.pick(
            [_result("Starlight", "2026-11-25", poster="")], "Starlight", DAY, True
        )
        is None
    )
    assert (
        movies.pick([_result("Starlight", "1993-01-22")], "Starlight", DAY, True)
        is None
    )


def test_movie_event_picks_todays_showing() -> None:
    raw = {
        "calendar.family": [
            {"summary": "Piano lesson", "start": "2026-11-28T12:30:00-06:00"},
            SAMPLE,
        ]
    }
    item, when = morning.movie_event(raw, DAY, lambda d: d)
    assert item is SAMPLE and when == "1:30 PM"
    assert morning.movie_event({"c": [{"summary": "Swim"}]}, DAY, lambda d: d) is None


def _poster() -> Image.Image:
    img = Image.new("RGB", (342, 513), (230, 220, 200))
    draw = ImageDraw.Draw(img)
    draw.ellipse((70, 120, 270, 320), fill=(40, 20, 60))
    draw.rectangle((40, 400, 300, 470), fill=(10, 10, 10))
    return img


@pytest.mark.parametrize("width", PAPER_DOTS.values())
def test_slip_with_movie(width: int) -> None:
    movie = morning.TodaysMovie(
        "Starlight",
        "2026",
        "1:30 PM",
        "AMC CLASSIC Springfield 12",
        _poster(),
        "Poster from TMDB",
    )
    footer = layout.Footer("Morning slip", "MS12", DAY)
    with_movie = morning.MorningSlip(DAY, None, (), 0, movie=movie)
    plain = morning.MorningSlip(DAY, None, (), 0)
    tall = layout.morning_page(width, with_movie, footer).render()[0].height
    short = layout.morning_page(width, plain, footer).render()[0].height
    assert tall - short > 500  # a full-width poster


def _png(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, "JPEG")
    return out.getvalue()


def _calendar(hass: HomeAssistant, events: list[dict[str, Any]]) -> None:
    async def get_events(call: ServiceCall) -> dict[str, Any]:
        return {"calendar.family": {"events": events}}

    hass.services.async_register(
        "calendar", "get_events", get_events, supports_response=SupportsResponse.ONLY
    )


async def _morning(
    hass: HomeAssistant, entry: MockConfigEntry, **options: Any
) -> dict[str, Any]:
    hass.config_entries.async_update_entry(
        entry, options={"calendar_entities": ["calendar.family"], **options}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set("calendar.family", "off")
    return await hass.services.async_call(
        DOMAIN, "print_morning_slip", {}, blocking=True, return_response=True
    )


async def test_morning_slip_prints_the_poster(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    freezer.move_to("2026-11-28 13:00:00+00:00")
    await hass.config.async_set_time_zone("America/Chicago")
    aioclient_mock.get(
        TMDB_SEARCH,
        json={"results": [_result("Starlight", "2026-11-25", poster="/starlight.jpg")]},
    )
    aioclient_mock.get(f"{TMDB_POSTER}/starlight.jpg", content=_png(_poster()))
    _calendar(hass, [SAMPLE])
    caplog.set_level(logging.DEBUG)
    with_poster = await _morning(hass, config_entry, tmdb_api_key=KEY)
    search = next(
        c for c in aioclient_mock.mock_calls if str(c[1]).startswith(TMDB_SEARCH)
    )
    assert search[1].query["api_key"] == KEY
    assert search[1].query["query"] == "Disney's Starlight"
    assert KEY not in caplog.text  # the key never reaches the log
    assert with_poster["length_mm"] > 100


async def test_read_access_token_and_failures(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    freezer.move_to("2026-11-28 13:00:00+00:00")
    await hass.config.async_set_time_zone("America/Chicago")
    token = "eyJhbGciOiJIUzI1NiJ9.secret-token.signature"
    aioclient_mock.get(TMDB_SEARCH, status=401)
    _calendar(hass, [SAMPLE])
    caplog.set_level(logging.DEBUG)
    response = await _morning(hass, config_entry, tmdb_api_key=token)
    assert response["print_id"]  # the slip still prints, just without a poster
    call = aioclient_mock.mock_calls[0]
    assert "api_key" not in call[1].query
    assert call[3]["Authorization"] == f"Bearer {token}"
    assert token not in caplog.text


async def test_no_key_no_lookup(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    _calendar(hass, [SAMPLE])
    await _morning(hass, config_entry)
    assert aioclient_mock.call_count == 0


async def test_key_is_redacted_in_diagnostics(
    hass: HomeAssistant, config_entry: MockConfigEntry, printer: FakePrinter
) -> None:
    from custom_components.tiny_press.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    hass.config_entries.async_update_entry(config_entry, options={"tmdb_api_key": KEY})
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    assert KEY not in str(diag)
