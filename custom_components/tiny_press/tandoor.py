"""Read-only client for Tandoor Recipes (tested against Tandoor 2.7.8).

Field names follow Tandoor 2.7.8's API (its OpenAPI models: Recipe, Step,
Ingredient, Food, Unit, MealPlan, MealType). Only GET requests are made, so
a token with the ``read`` scope is enough. The token is sent in the
``Authorization`` header and never logged: errors carry the HTTP status and
path only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
import logging
from typing import Any
from urllib.parse import urlsplit

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=20)
SEARCH_LIMIT = 10
MAX_PAGES = 10  # meal plan pages read per refresh (100 entries each)


class TandoorError(Exception):
    """Tandoor didn't answer, or answered with something unusable."""


class TandoorAuthError(TandoorError):
    """The token was refused (wrong, revoked or missing the read scope)."""


class TandoorNotFound(TandoorError):
    """The recipe (or other object) doesn't exist."""


@dataclass(frozen=True, slots=True)
class Ingredient:
    """One ingredient line (or a header line inside an ingredient list)."""

    amount: float
    unit: str = ""
    unit_plural: str = ""
    food: str = ""
    food_plural: str = ""
    note: str = ""
    is_header: bool = False
    no_amount: bool = False
    original_text: str = ""


@dataclass(frozen=True, slots=True)
class Step:
    """One step: its name, instruction, time and own ingredients."""

    name: str
    instruction: str
    ingredients: tuple[Ingredient, ...] = ()
    time: int = 0  # minutes
    order: int = 0
    sub_recipe: str = ""  # a linked recipe's name (Tandoor's step recipe)


@dataclass(frozen=True, slots=True)
class Recipe:
    """A whole recipe, as read from ``/api/recipe/<id>/``."""

    id: int
    name: str
    servings: float = 1
    servings_text: str = ""
    working_time: int = 0  # minutes ("prep")
    waiting_time: int = 0  # minutes ("cook" / wait)
    description: str = ""
    steps: tuple[Step, ...] = ()


@dataclass(frozen=True, slots=True)
class RecipeHit:
    """A search result (``RecipeOverview``)."""

    id: int
    name: str
    servings: float = 1


@dataclass(frozen=True, slots=True)
class MealType:
    """A meal type and its time of day, if Tandoor has one."""

    id: int
    name: str
    time: time | None = None


@dataclass(frozen=True, slots=True)
class MealPlanEntry:
    """One meal plan entry."""

    id: int
    title: str
    recipe_id: int | None
    recipe_name: str
    servings: float
    note: str
    day: date  # the day in Tandoor's own timezone
    from_date: datetime | None
    meal_type: MealType

    @property
    def name(self) -> str:
        """What the meal is called: the recipe, else the entry's title."""
        return self.recipe_name or self.title or self.meal_type.name

    def as_dict(self) -> dict[str, Any]:
        """For the store (so the schedule survives a restart)."""
        return {
            "id": self.id,
            "title": self.title,
            "recipe_id": self.recipe_id,
            "recipe_name": self.recipe_name,
            "servings": self.servings,
            "note": self.note,
            "day": self.day.isoformat(),
            "from_date": self.from_date.isoformat() if self.from_date else None,
            "meal_type": {
                "id": self.meal_type.id,
                "name": self.meal_type.name,
                "time": self.meal_type.time.isoformat()
                if self.meal_type.time
                else None,
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MealPlanEntry:
        """Read back from the store."""
        mt = data.get("meal_type") or {}
        return cls(
            id=int(data["id"]),
            title=data.get("title") or "",
            recipe_id=data.get("recipe_id"),
            recipe_name=data.get("recipe_name") or "",
            servings=float(data.get("servings") or 1),
            note=data.get("note") or "",
            day=date.fromisoformat(data["day"]),
            from_date=dt_util.parse_datetime(data["from_date"])
            if data.get("from_date")
            else None,
            meal_type=MealType(
                int(mt.get("id") or 0), mt.get("name") or "", _time(mt.get("time"))
            ),
        )


def _num(value: Any, default: float = 0) -> float:
    try:
        return float(value)
    except TypeError, ValueError:
        return default


def _text(value: Any) -> str:
    return str(value or "").strip()


def _time(value: Any) -> time | None:
    """Parse a meal type time ("18:00:00" or "18:00")."""
    if not value:
        return None
    try:
        return time.fromisoformat(str(value))
    except ValueError:
        return None


def parse_ingredient(data: dict[str, Any]) -> Ingredient:
    """One ``Ingredient`` object."""
    food = data.get("food") or {}
    unit = data.get("unit") or {}
    return Ingredient(
        amount=_num(data.get("amount")),
        unit=_text(unit.get("name")),
        unit_plural=_text(unit.get("plural_name")),
        food=_text(food.get("name")),
        food_plural=_text(food.get("plural_name")),
        note=_text(data.get("note")),
        is_header=bool(data.get("is_header")),
        no_amount=bool(data.get("no_amount")),
        original_text=_text(data.get("original_text")),
    )


def parse_recipe(data: dict[str, Any]) -> Recipe:
    """Return a ``Recipe`` object from ``/api/recipe/<id>/``."""
    steps = []
    for raw in data.get("steps") or []:
        sub = raw.get("step_recipe_data") or {}
        ingredients = sorted(
            raw.get("ingredients") or [], key=lambda i: _num(i.get("order"))
        )
        steps.append(
            Step(
                name=_text(raw.get("name")),
                instruction=_text(raw.get("instruction")),
                ingredients=tuple(parse_ingredient(i) for i in ingredients),
                time=int(_num(raw.get("time"))),
                order=int(_num(raw.get("order"))),
                sub_recipe=_text(sub.get("name")) if isinstance(sub, dict) else "",
            )
        )
    steps.sort(key=lambda s: s.order)
    return Recipe(
        id=int(data["id"]),
        name=_text(data.get("name")) or f"Recipe {data['id']}",
        servings=_num(data.get("servings"), 1) or 1,
        servings_text=_text(data.get("servings_text")),
        working_time=int(_num(data.get("working_time"))),
        waiting_time=int(_num(data.get("waiting_time"))),
        description=_text(data.get("description")),
        steps=tuple(steps),
    )


def parse_meal_type(data: dict[str, Any]) -> MealType:
    """Return a ``MealType`` object."""
    return MealType(
        int(data.get("id") or 0), _text(data.get("name")), _time(data.get("time"))
    )


def parse_meal_plan(data: dict[str, Any]) -> MealPlanEntry:
    """Return a ``MealPlan`` object.

    ``from_date`` is a datetime in Tandoor 2.x; the meal's day is its date as
    Tandoor wrote it (in Tandoor's timezone).
    """
    raw_from = str(data.get("from_date") or "")
    from_date = dt_util.parse_datetime(raw_from) if raw_from else None
    if from_date is not None:
        day = from_date.date()
    else:
        day = date.fromisoformat(raw_from[:10])
    recipe = data.get("recipe") or {}
    return MealPlanEntry(
        id=int(data["id"]),
        title=_text(data.get("title")),
        recipe_id=int(recipe["id"]) if recipe.get("id") is not None else None,
        recipe_name=_text(recipe.get("name") or data.get("recipe_name")),
        servings=_num(data.get("servings"), 1) or 1,
        note=_text(data.get("note")),
        day=day,
        from_date=from_date,
        meal_type=parse_meal_type(data.get("meal_type") or {}),
    )


def normalize_url(url: str) -> str:
    """Trim a Tandoor URL to scheme://host[:port][/path], no trailing slash."""
    url = url.strip().rstrip("/")
    if url and "://" not in url:
        url = f"http://{url}"
    return url


def valid_url(url: str) -> bool:
    """Say whether ``url`` looks like an http(s) address."""
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and bool(parts.netloc)


class TandoorClient:
    """GET-only access to one Tandoor server."""

    def __init__(self, hass: HomeAssistant, url: str, token: str) -> None:
        """Remember where Tandoor is and the token to use."""
        self._hass = hass
        self.url = normalize_url(url)
        self._token = token

    def __repr__(self) -> str:
        """Never show the token."""
        return f"TandoorClient({self.url!r})"

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        session = async_get_clientsession(self._hass)
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
        }
        try:
            async with session.get(
                f"{self.url}{path}", params=params, headers=headers, timeout=TIMEOUT
            ) as resp:
                if resp.status in (401, 403):
                    raise TandoorAuthError(f"HTTP {resp.status} on {path}")
                if resp.status == 404:
                    raise TandoorNotFound(f"HTTP 404 on {path}")
                if resp.status >= 400:
                    raise TandoorError(f"HTTP {resp.status} on {path}")
                try:
                    return await resp.json(content_type=None)
                except ValueError as err:
                    raise TandoorError(f"not JSON on {path}") from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise TandoorError(f"can't reach Tandoor ({type(err).__name__})") from err

    async def async_validate(self) -> None:
        """Make one small read-only call (raises on failure)."""
        data = await self._get("/api/recipe/", {"page_size": 1})
        if not isinstance(data, dict) or "results" not in data:
            raise TandoorError("not a Tandoor API answer")

    async def async_search(
        self, query: str, limit: int = SEARCH_LIMIT
    ) -> list[RecipeHit]:
        """Recipes whose name matches ``query`` (Tandoor's own search)."""
        data = await self._get(
            "/api/recipe/", {"query": query, "page_size": limit, "page": 1}
        )
        return [
            RecipeHit(int(r["id"]), _text(r.get("name")), _num(r.get("servings"), 1))
            for r in (data or {}).get("results") or []
            if r.get("id") is not None
        ]

    async def async_recipe(self, recipe_id: int) -> Recipe:
        """One recipe with its steps and ingredients."""
        data = await self._get(f"/api/recipe/{int(recipe_id)}/")
        if not isinstance(data, dict) or "id" not in data:
            raise TandoorError("unexpected recipe data")
        return parse_recipe(data)

    async def async_meal_types(self) -> list[MealType]:
        """All meal types (with their times, when set)."""
        data = await self._get("/api/meal-type/", {"page_size": 100})
        rows = data.get("results") if isinstance(data, dict) else data
        return [parse_meal_type(r) for r in rows or []]

    async def async_meal_plan(self, start: date, end: date) -> list[MealPlanEntry]:
        """Meal plan entries from ``start`` to ``end`` (inclusive)."""
        entries: list[MealPlanEntry] = []
        params: dict[str, Any] = {
            "from_date": start.isoformat(),
            "to_date": end.isoformat(),
            "page_size": 100,
            "page": 1,
        }
        for _ in range(MAX_PAGES):
            data = await self._get("/api/meal-plan/", params)
            rows = data.get("results") if isinstance(data, dict) else data
            for row in rows or []:
                try:
                    entries.append(parse_meal_plan(row))
                except KeyError, ValueError, TypeError:
                    _LOGGER.debug("Skipped an unreadable meal plan entry")
            if not isinstance(data, dict) or not data.get("next"):
                break
            params["page"] += 1
        return entries
