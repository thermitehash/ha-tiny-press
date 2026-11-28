"""Spot a movie outing in today's calendar and match it to a film.

An event is a movie when its title says so ("Movie - Disney's Starlight",
"Film: Wicked", "movie night") or its location is a cinema ("AMC CLASSIC
Springfield 12", "Regal ...", "... Cinema"). The film title is what's left once
the movie words, separators and a trailing "at <place>" are removed. Pure:
the lookup itself is in ``fetch.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher
import re
from typing import Any

# Words that mark a movie in an event title.
_MOVIE_WORD = re.compile(r"\b(movies?|film|cinema)\b|\U0001f3ac|\U0001f37f", re.I)
# Cinema chains and words that mark a cinema in a location's first line.
_CINEMA = re.compile(
    r"\b(amc|regal|cinemark|marcus|harkins|showcase|landmark theatres?|"
    r"alamo drafthouse|studio movie grill|cineplex|cinemas?|cineworld|odeon|"
    r"vue|imax|drive[- ]in|movie theat(?:er|re)s?|movies \d+|cinemaworld|"
    r"megaplex|emagine|b&b theatres|goodrich|santikos|showplace|"
    r"picture ?house|multiplex)\b",
    re.I,
)
# A leading "Movie -", "Movie:", "Movies at ..." and similar.
_PREFIX = re.compile(
    r"^\s*(?:\U0001f3ac|\U0001f37f)?\s*(?:family\s+)?(?:movies?|film|cinema)"
    r"(?:\s+night)?\s*(?:[-–—:|/]+\s*|\s+)",
    re.I,
)
_AT_PLACE = re.compile(r"\s+(?:@|at)\s+.+$", re.I)
_STUDIO = re.compile(
    r"^(?:disney|pixar|disney\s*/\s*pixar|dreamworks|marvel|illumination|"
    r"universal|warner bros\.?|sony|lucasfilm|studio ghibli|netflix)(?:'s|’s|')?\s+",
    re.I,
)
_ANY_SUFFIX = re.compile(
    r"\s*[\(\[](?:imax|3d|4dx|dolby|xd|rpx|screenx|d-box|"
    r"in 3d|open caption)[\)\]]\s*$",
    re.I,
)
MIN_SIMILAR = 0.86


@dataclass(frozen=True, slots=True)
class MovieOuting:
    """A movie found in today's events."""

    queries: tuple[str, ...]  # titles to search, most likely first
    event_title: str
    location: str  # the raw location (may be empty)


def _first_line(text: Any) -> str:
    lines = str(text or "").strip().splitlines()
    return lines[0].strip() if lines else ""


def is_cinema(location: Any) -> bool:
    """Whether a location's first line looks like a cinema."""
    return bool(_CINEMA.search(_first_line(location)))


def cinema_in_title(summary: str) -> bool:
    """Whether a title names a cinema ("Dune at AMC")."""
    at_place = _AT_PLACE.search(summary or "")
    return bool(at_place and _CINEMA.search(at_place.group(0)))


def film_title(summary: str) -> str:
    """Strip movie words and the place from an event title."""
    title = " ".join(str(summary or "").split())
    title = re.sub(r"^[\U0001f3ac\U0001f37f\s]+", "", title)
    title = _PREFIX.sub("", title)
    title = _AT_PLACE.sub("", title)
    title = _ANY_SUFFIX.sub("", title)
    title = re.sub(r"\s+(?:movie|film)$", "", title, flags=re.I)
    return title.strip(" -–—:|\"'“”")


def detect(item: dict[str, Any]) -> MovieOuting | None:
    """Return a movie outing from one calendar event, or None."""
    summary = " ".join(str(item.get("summary") or "").split())
    location = str(item.get("location") or "")
    if not summary:
        return None
    if not (
        _MOVIE_WORD.search(summary) or is_cinema(location) or cinema_in_title(summary)
    ):
        return None
    title = film_title(summary)
    if not title or title.lower() in {"night", "date", "day", "time"}:
        return None  # "Movie night" alone names no film
    queries = [title]
    if (bare := _STUDIO.sub("", title)) and bare != title:
        queries.append(bare)  # "Disney's Starlight" is listed as "Starlight"
    return MovieOuting(tuple(queries), summary, location)


def _norm(text: str) -> str:
    text = _STUDIO.sub("", text.lower())
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _year_gap(release: str, day: date) -> int | None:
    try:
        released = date.fromisoformat(release)
    except TypeError, ValueError:
        return None
    return (day - released).days


def pick(
    results: list[dict[str, Any]], query: str, day: date, in_cinema: bool
) -> dict[str, Any] | None:
    """Return the search result that confidently matches ``query``, or None.

    The title has to match closely. At a cinema the film should be out (or
    out within a week) and not more than about a year old, so a re-make
    beats the original; at home (movie night) any year will do, and the
    best-known match wins.
    """
    want = _norm(query)
    if not want:
        return None
    candidates = []
    for item in results:
        if not item.get("poster_path"):
            continue
        names = {
            _norm(str(item.get("title") or "")),
            _norm(str(item.get("original_title") or "")),
        }
        score = max(SequenceMatcher(None, want, name).ratio() for name in names)
        if score < MIN_SIMILAR:
            continue
        gap = _year_gap(str(item.get("release_date") or ""), day)
        if in_cinema and (gap is None or gap < -7 or gap > 400):
            continue
        recency = 0 if gap is None else -abs(gap) / 365
        candidates.append((score, recency, float(item.get("popularity") or 0), item))
    if not candidates:
        return None
    candidates.sort(
        key=lambda c: (c[0] >= 0.99, c[1] if in_cinema else 0, c[2]), reverse=True
    )
    return candidates[0][3]
