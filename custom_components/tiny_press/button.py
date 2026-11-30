"""One button per print type."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import Any

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SETTING_MORNING_LAST, PrintType
from .coordinator import TinyPressConfigEntry, TinyPressCoordinator
from .entity import TinyPressEntity
from .jobs import answer_job
from .profiles import KID, profiles_of
from .services import async_print_type, async_story

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class TinyPressButtonDescription(ButtonEntityDescription):
    """Describes a print button."""

    print_type: PrintType | None  # None: answers or next chapter (by key)


BUTTONS: tuple[TinyPressButtonDescription, ...] = (
    TinyPressButtonDescription(key="maze", print_type=PrintType.MAZE),
    TinyPressButtonDescription(key="word_search", print_type=PrintType.WORD_SEARCH),
    TinyPressButtonDescription(key="math", print_type=PrintType.MATH),
    TinyPressButtonDescription(key="joke", print_type=PrintType.JOKE),
    TinyPressButtonDescription(key="kid_pack", print_type=PrintType.KID_PACK),
    TinyPressButtonDescription(key="kid_sudoku", print_type=PrintType.KID_SUDOKU),
    # One Spelling button prints all four practices (the spelling pack).
    TinyPressButtonDescription(key="spelling", print_type=PrintType.SPELLING_PACK),
    TinyPressButtonDescription(key="sudoku", print_type=PrintType.SUDOKU),
    TinyPressButtonDescription(key="crossword", print_type=PrintType.CROSSWORD),
    TinyPressButtonDescription(key="cryptogram", print_type=PrintType.CRYPTOGRAM),
    TinyPressButtonDescription(key="puzzle_pack", print_type=PrintType.PUZZLE_PACK),
    TinyPressButtonDescription(key="bedtime_story", print_type=PrintType.STORY),
    TinyPressButtonDescription(key="next_chapter", print_type=None),
    TinyPressButtonDescription(key="morning_slip", print_type=PrintType.MORNING_SLIP),
    TinyPressButtonDescription(key="weather", print_type=PrintType.WEATHER),
    TinyPressButtonDescription(key="answers", print_type=None),
    TinyPressButtonDescription(
        key="test_page",
        print_type=PrintType.TEST_PAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


RETIRED = ("spelling_search", "spelling_crossword")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TinyPressConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the buttons."""
    # The single spelling-search and spelling-crossword buttons became part
    # of the Spelling button: remove their old entities.
    registry = er.async_get(hass)
    for key in RETIRED:
        if entity_id := registry.async_get_entity_id(
            "button", DOMAIN, f"{entry.entry_id}_{key}"
        ):
            registry.async_remove(entity_id)
    async_add_entities(
        TinyPressButton(entry.runtime_data, description) for description in BUTTONS
    )
    if entry.runtime_data.meal_plan is not None:
        async_add_entities([PrintNextMealButton(entry.runtime_data, "print_next_meal")])


class TinyPressButton(TinyPressEntity, ButtonEntity):
    """Prints when pressed, for the profile chosen in the selects."""

    entity_description: TinyPressButtonDescription

    def __init__(
        self, coordinator: TinyPressCoordinator, description: TinyPressButtonDescription
    ) -> None:
        """Store the description."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Card details: the morning slip's last print, or the kids' stories."""
        if self.entity_description.key == "morning_slip":
            last = self.coordinator.store.get_setting(SETTING_MORNING_LAST)
            when = dt_util.parse_datetime(last) if last else None
            today = dt_util.now().date()
            return {
                "last_printed": last,
                "printed_today": bool(when and dt_util.as_local(when).date() == today),
            }
        if self.entity_description.key != "next_chapter":
            return None
        store = self.coordinator.store
        kid = self.coordinator.kid_profile()
        series = store.series(kid.id) or {}
        stories = {}
        for each in profiles_of(dict(self.coordinator.config_entry.options), KID):
            if found := store.series(each.id):
                stories[each.id] = {
                    "story": found.get("title"),
                    "chapter": found.get("chapter"),
                }
        return {
            "profile": kid.name,
            "story": series.get("title"),
            "chapter": series.get("chapter"),
            "choices": series.get("choices"),
            "stories": stories,  # every kid's story in progress, by profile ID
        }

    async def async_press(self) -> None:
        """Print."""
        kind = self.entity_description.print_type
        if self.entity_description.key == "next_chapter":
            await async_story(self.hass, self.coordinator, continuing=True)
            return
        if kind is None:
            entry = self.coordinator.store.find_answer(None)
            if entry is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="no_answers",
                    translation_placeholders={"print_id": "-"},
                )
            await self.coordinator.async_print(partial(answer_job, entry))
            return
        await async_print_type(self.hass, self.coordinator, kind)


class PrintNextMealButton(TinyPressEntity, ButtonEntity):
    """Print the next meal on Tandoor's meal plan now."""

    async def async_press(self) -> None:
        """Print (auto-print then won't print that meal again)."""
        assert self.coordinator.meal_plan is not None
        await self.coordinator.meal_plan.async_print_next()
