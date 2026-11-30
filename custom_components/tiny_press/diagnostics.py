"""Diagnostics (the printer's address and household names are redacted)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .coordinator import TinyPressConfigEntry

TO_REDACT = {CONF_HOST}
# Profiles hold a child's name and interests.
TO_REDACT_PEOPLE = {"name", "interests", "profile", "tmdb_api_key", "tandoor_token"}
# Meal plan entries hold recipe names and notes: only counts are shown.
SUMMARIZED = {"meal_plan_cache", "meal_plan_prints"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: TinyPressConfigEntry
) -> dict[str, Any]:
    """Return entry settings, the last status and print counters."""
    coordinator = entry.runtime_data
    data = coordinator.data
    store = coordinator.store
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT_PEOPLE),
        },
        "width_dots": coordinator.width,
        "state": {
            "online": data.online if data else None,
            "paper": data.paper.value if data else None,
            "status": asdict(data.status) if data and data.status else None,
        },
        "queue_busy": coordinator.queue.busy,
        "paper_used_mm": store.paper_used_mm,
        "last_print": async_redact_data(store.last_print or {}, TO_REDACT_PEOPLE),
        "history": [
            {"print_id": h["print_id"], "type": h["type"]} for h in store.history
        ],
        "offline_since": store.offline_since,
        "settings": {
            key: value
            for key, value in store.data["settings"].items()
            if key not in SUMMARIZED
        },
        "meal_plan": _meal_plan(coordinator),
    }


def _meal_plan(coordinator: Any) -> dict[str, Any] | None:
    """Return counts only: entries, and what happened to their prints."""
    watcher = coordinator.meal_plan
    if watcher is None:
        return None
    prints = coordinator.store.get_setting("meal_plan_prints") or {}
    statuses: dict[str, int] = {}
    for state in prints.values():
        status = state.get("status") or "pending"
        statuses[status] = statuses.get(status, 0) + 1
    refreshed = watcher.refreshed
    return {
        "entries": len(watcher.entries),
        "meal_types": len(watcher.meal_types),
        "last_refresh": refreshed.isoformat() if refreshed else None,
        "last_error": watcher.last_error,
        "prints": statuses,
        "auto_print": watcher.settings.auto,
    }
