"""Recipe prints from Tandoor: find a recipe, scale it and print or preview it.

Recipe data is fetched from Tandoor only when a recipe is printed, previewed
or searched for (and, with meal plan auto-print on, the meal plan every 15
minutes). Nothing is written to Tandoor. Recipe prints are not kid prints, so
they never count toward kid-mode limits.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlsplit

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.network import NoURLAvailableError, get_url

from . import jobs
from .const import (
    CONF_TANDOOR_OPEN_URL,
    CONF_TANDOOR_TOKEN,
    CONF_TANDOOR_URL,
    DOMAIN,
    TANDOOR_WEB_PORT,
)
from .coordinator import PrintJob, TinyPressCoordinator
from .generators.recipe import best_match
from .tandoor import (
    Recipe,
    RecipeHit,
    TandoorAuthError,
    TandoorClient,
    TandoorError,
    TandoorNotFound,
    normalize_url,
)

_LOGGER = logging.getLogger(__name__)

MAX_SERVINGS = 100


def tandoor_configured(options: Any) -> bool:
    """Say whether Tandoor's address and token are both set."""
    return bool(options.get(CONF_TANDOOR_URL) and options.get(CONF_TANDOOR_TOKEN))


def client_for(hass: HomeAssistant, coordinator: TinyPressCoordinator) -> TandoorClient:
    """Return a Tandoor client from the printer's settings (raises if not set up)."""
    options = coordinator.config_entry.options
    if not tandoor_configured(options):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="tandoor_not_set"
        )
    return TandoorClient(hass, options[CONF_TANDOOR_URL], options[CONF_TANDOOR_TOKEN])


def default_open_url(hass: HomeAssistant) -> str:
    """Home Assistant's own host on the Tandoor app's web port."""
    try:
        base = get_url(hass, allow_external=False, allow_cloud=False)
    except NoURLAvailableError:
        base = ""
    host = urlsplit(base).hostname or "homeassistant.local"
    if ":" in host:  # IPv6
        host = f"[{host}]"
    return f"http://{host}:{TANDOOR_WEB_PORT}"


def open_url(hass: HomeAssistant, coordinator: TinyPressCoordinator) -> str:
    """Return the address the household opens Tandoor from (for QR codes)."""
    chosen = coordinator.config_entry.options.get(CONF_TANDOOR_OPEN_URL)
    return normalize_url(chosen) if chosen else default_open_url(hass)


def recipe_link(
    hass: HomeAssistant, coordinator: TinyPressCoordinator, recipe_id: int
) -> str:
    """Return the recipe's page in Tandoor's web app (``/recipe/<id>``)."""
    return f"{open_url(hass, coordinator)}/recipe/{recipe_id}"


def tandoor_failed(err: TandoorError) -> HomeAssistantError:
    """Return a clear error for an unreachable or refusing Tandoor."""
    if isinstance(err, TandoorAuthError):
        return HomeAssistantError(
            translation_domain=DOMAIN, translation_key="tandoor_auth"
        )
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="tandoor_unreachable",
        translation_placeholders={"error": str(err)},
    )


def recipe_id_of(value: Any) -> int | None:
    """Return the recipe ID when ``value`` is one (42, "42", "#42"), else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value or "").strip().lstrip("#")
    return int(text) if text.isdigit() and int(text) > 0 else None


async def async_search(
    hass: HomeAssistant, coordinator: TinyPressCoordinator, query: str, limit: int = 10
) -> list[RecipeHit]:
    """Search Tandoor's recipes by name."""
    client = client_for(hass, coordinator)
    try:
        return await client.async_search(query.strip(), limit)
    except TandoorError as err:
        raise tandoor_failed(err) from err


async def async_find_recipe(
    hass: HomeAssistant, coordinator: TinyPressCoordinator, wanted: Any
) -> tuple[Recipe, str | None]:
    """Fetch a recipe by ID, or by name (best search match).

    Returns the recipe and, for a name search, which recipe was picked.
    """
    client = client_for(hass, coordinator)
    recipe_id = recipe_id_of(wanted)
    picked: str | None = None
    try:
        if recipe_id is None:
            query = " ".join(str(wanted or "").split())
            if not query:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="recipe_required"
                )
            hits = await client.async_search(query)
            hit = best_match(query, hits)
            if hit is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="recipe_not_found",
                    translation_placeholders={"recipe": query},
                )
            recipe_id = hit.id
            picked = hit.name
        return await client.async_recipe(recipe_id), picked
    except TandoorNotFound as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="recipe_not_found",
            translation_placeholders={"recipe": str(wanted)},
        ) from err
    except TandoorError as err:
        raise tandoor_failed(err) from err


def _servings(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        servings = float(value)
    except TypeError, ValueError:
        return None
    return servings if 0 < servings <= MAX_SERVINGS else None


async def async_recipe_job(
    hass: HomeAssistant,
    coordinator: TinyPressCoordinator,
    recipe: Any,
    *,
    servings: Any = None,
    include_steps: bool = True,
    qr: bool = True,
    heading: str = "",
) -> PrintJob:
    """Find the recipe and build its print (shared by print and preview)."""
    found, picked = await async_find_recipe(hass, coordinator, recipe)
    wanted = _servings(servings)
    link = recipe_link(hass, coordinator, found.id) if qr else None
    job = jobs.recipe_job(
        found, wanted, include_steps=include_steps, qr=link, heading=heading
    )
    if picked is not None:
        job.response["matched"] = picked
        job.response["query"] = str(recipe)
    return job


async def async_print_recipe(
    hass: HomeAssistant, coordinator: TinyPressCoordinator, recipe: Any, **kwargs: Any
) -> dict[str, Any]:
    """Print a recipe. Never counts toward kid-mode limits."""
    job = await async_recipe_job(hass, coordinator, recipe, **kwargs)
    return await coordinator.async_print(job)


async def async_preview_recipe(
    hass: HomeAssistant, coordinator: TinyPressCoordinator, recipe: Any, **kwargs: Any
) -> dict[str, Any]:
    """Render a recipe without printing it."""
    job = await async_recipe_job(hass, coordinator, recipe, **kwargs)
    return await coordinator.async_preview(job)
