"""Calendar of Tandoor's meal plan (only when Tandoor is set up).

Events sit at each meal's time (see ``meal_plan.meal_time``) and show the
recipe and servings, so the plan is visible and usable in automations.
"""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import TinyPressConfigEntry, TinyPressCoordinator
from .entity import TinyPressEntity
from .meal_plan import EVENT_LENGTH, MealPlanWatcher, PlannedPrint, servings_text

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TinyPressConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the meal plan calendar when Tandoor is set up."""
    watcher = entry.runtime_data.meal_plan
    if watcher is not None:
        async_add_entities([TandoorMealPlanCalendar(entry.runtime_data, watcher)])


def to_event(plan: PlannedPrint) -> CalendarEvent:
    """Return a meal plan entry as a calendar event."""
    entry = plan.entry
    lines = [
        " · ".join(
            p
            for p in (entry.meal_type.name, f"{servings_text(entry.servings)} servings")
            if p
        )
    ]
    if entry.recipe_name and entry.title and entry.title != entry.recipe_name:
        lines.append(entry.title)
    if entry.note:
        lines.append(entry.note)
    return CalendarEvent(
        start=plan.meal_at,
        end=plan.meal_at + EVENT_LENGTH,
        summary=entry.name,
        description="\n".join(lines),
        uid=f"tandoor-meal-plan-{entry.id}",
    )


class TandoorMealPlanCalendar(TinyPressEntity, CalendarEntity):
    """Tandoor meal plan: one event per entry, at the meal's time."""

    def __init__(
        self, coordinator: TinyPressCoordinator, watcher: MealPlanWatcher
    ) -> None:
        """Remember the meal plan watcher."""
        super().__init__(coordinator, "tandoor_meal_plan")
        self._watcher = watcher

    async def async_added_to_hass(self) -> None:
        """Update when the meal plan is read again."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._watcher.async_add_listener(self.async_write_ha_state)
        )

    @property
    def event(self) -> CalendarEvent | None:
        """Return the current or next meal."""
        now = dt_util.now()
        for plan in self._watcher.plans():
            if plan.meal_at + EVENT_LENGTH > now:
                return to_event(plan)
        return None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Return the meals between two times."""
        return [
            to_event(plan)
            for plan in self._watcher.plans()
            if plan.meal_at < end_date and plan.meal_at + EVENT_LENGTH > start_date
        ]
