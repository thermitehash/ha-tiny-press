"""Paper, paper used and last print sensors."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfLength
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import PaperState
from .coordinator import TinyPressConfigEntry, TinyPressCoordinator
from .entity import TinyPressEntity
from .meal_plan import MealPlanWatcher, PlannedPrint
from .profiles import KID, profiles_of

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TinyPressConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            TinyPressPaper(coordinator, "paper"),
            TinyPressPaperUsed(coordinator, "paper_used"),
            TinyPressLastPrint(coordinator, "last_print"),
            TinyPressPrintsLeft(coordinator, "prints_left"),
        ]
    )
    if coordinator.meal_plan is not None:
        async_add_entities([NextRecipePrint(coordinator, coordinator.meal_plan)])


class TinyPressPaper(TinyPressEntity, SensorEntity):
    """ok, near_end, out, cover_open or offline."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [s.value for s in PaperState]

    @property
    def native_value(self) -> str:
        """Collapsed paper state."""
        data = self.coordinator.data
        return (data.paper if data else PaperState.OFFLINE).value


class TinyPressPaperUsed(TinyPressEntity, SensorEntity):
    """Running total of millimetres printed (estimated from print length)."""

    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfLength.MILLIMETERS
    _attr_suggested_display_precision = 0

    @property
    def native_value(self) -> float:
        """Total paper used, from the store."""
        return self.coordinator.store.paper_used_mm


class TinyPressLastPrint(TinyPressEntity, SensorEntity):
    """The type of the last print; details in attributes."""

    @property
    def native_value(self) -> str | None:
        """Last print type."""
        last = self.coordinator.store.last_print
        return last["type"] if last else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """ID, time, length, profile and difficulty."""
        last = self.coordinator.store.last_print
        return {k: v for k, v in last.items() if k != "type"} if last else None


class TinyPressPrintsLeft(TinyPressEntity, SensorEntity):
    """Kid prints left today (unknown when kid-mode limits are off).

    Attributes give the cooldown end (``next_print_at``), paper left and why
    the next print would be blocked, for dashboards.
    """

    _attr_native_unit_of_measurement = "prints"

    @property
    def native_value(self) -> int | None:
        """Prints left today for the active kid (the Kid profile select)."""
        kid = self.coordinator.kid_profile()
        return self.coordinator.limiter.status(kid.id).prints_left_today

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The active kid's limit details, plus every kid's under ``kids``."""
        limiter = self.coordinator.limiter
        active = self.coordinator.kid_profile()
        kids = {
            kid.id: {
                "name": kid.name,
                "prints_left": (status := limiter.status(kid.id)).prints_left_today,
                "per_day": limiter.per_day(kid.id),
                **status.as_attributes(),
            }
            for kid in profiles_of(dict(self.coordinator.config_entry.options), KID)
        }
        return {
            **limiter.status(active.id).as_attributes(),
            "profile": active.name,
            "per_day": limiter.per_day(active.id),
            "kids": kids,
        }


def _plan_attributes(plan: PlannedPrint | None) -> dict[str, Any] | None:
    if plan is None:
        return None
    entry = plan.entry
    return {
        "entry_id": entry.id,
        "recipe": entry.name,
        "recipe_id": entry.recipe_id,
        "meal_type": entry.meal_type.name,
        "meal_time": plan.meal_at.isoformat(),
        "servings": entry.servings,
        "note": entry.note or None,
    }


class NextRecipePrint(TinyPressEntity, SensorEntity):
    """When the next meal plan recipe prints, and which one.

    Unknown while auto-print is off; ``next_meal`` always shows the next
    planned meal (for the card's Print now).
    """

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(
        self, coordinator: TinyPressCoordinator, watcher: MealPlanWatcher
    ) -> None:
        """Remember the meal plan watcher."""
        super().__init__(coordinator, "next_recipe_print")
        self._watcher = watcher

    async def async_added_to_hass(self) -> None:
        """Update when the meal plan or a print changes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._watcher.async_add_listener(self.async_write_ha_state)
        )

    @property
    def native_value(self) -> datetime | None:
        """Return when the next auto-print is due."""
        plan = self._watcher.next_print()
        return plan.due if plan else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the recipe, meal and servings, plus the next meal and status."""
        upcoming = self._watcher.next_print()
        refreshed = self._watcher.refreshed
        return {
            **(_plan_attributes(upcoming) or {"recipe": None}),
            "auto_print": self._watcher.settings.auto,
            "next_meal": _plan_attributes(self._watcher.next_meal()),
            "last_refresh": refreshed.isoformat() if refreshed else None,
            "tandoor_error": self._watcher.last_error,
        }
