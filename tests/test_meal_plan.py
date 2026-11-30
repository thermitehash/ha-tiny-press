"""Auto-print from Tandoor's meal plan, the calendar, sensor and Print now."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.tiny_press.coordinator import PrinterState
from custom_components.tiny_press.meal_plan import (
    GAVE_UP,
    PRINTED,
    SKIPPED,
    MealPlanWatcher,
    MealSettings,
    meal_time,
    plan_entry,
    suggested_fallback,
)
from custom_components.tiny_press.tandoor import MealPlanEntry, MealType

from .fake_printer import FakePrinter
from .test_recipes import OPTIONS, TANDOOR, recipe_json

DINNER = {"id": 3, "name": "Dinner", "time": None}
BREAKFAST = {"id": 1, "name": "Breakfast", "time": "07:00:00"}
LUNCH = {"id": 2, "name": "Lunch", "time": "12:00:00"}
EARLY = {"id": 5, "name": "Early bird", "time": "05:30:00"}
AUTO = {
    "meal_auto_print": True,
    "meal_lead_hours": 2,
    "meal_fallback_times": {"Dinner": "18:00"},
}


def _tomorrow() -> date:
    return dt_util.now().date() + timedelta(days=1)


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(
        day, time(hour, minute), tzinfo=dt_util.get_default_time_zone()
    )


def _entry_json(
    entry_id: int,
    meal_type: dict[str, Any],
    *,
    day: date | None = None,
    recipe: bool = True,
    title: str = "",
    note: str = "",
    servings: float = 4,
    clock: str = "00:00:00",
) -> dict[str, Any]:
    day = day or _tomorrow()
    offset = dt_util.now().strftime("%z")
    offset = f"{offset[:3]}:{offset[3:]}"
    return {
        "id": entry_id,
        "title": title,
        "recipe": {"id": 12, "name": "Chicken Tikka Masala"} if recipe else None,
        "servings": f"{servings:.4f}",
        "note": note,
        "from_date": f"{day.isoformat()}T{clock}{offset}",
        "to_date": f"{day.isoformat()}T{clock}{offset}",
        "meal_type": meal_type,
    }


def _mock(aioclient_mock: AiohttpClientMocker, entries: list[dict[str, Any]]) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{TANDOOR}/api/recipe/12/", json=recipe_json())
    aioclient_mock.get(
        f"{TANDOOR}/api/meal-type/",
        json={"count": 4, "next": None, "results": [BREAKFAST, LUNCH, DINNER, EARLY]},
    )
    aioclient_mock.get(
        f"{TANDOOR}/api/meal-plan/",
        json={"count": len(entries), "next": None, "results": entries},
    )


async def _setup(
    hass: HomeAssistant, entry: MockConfigEntry, **options: Any
) -> MealPlanWatcher:
    hass.config_entries.async_update_entry(
        entry, options={**OPTIONS, **AUTO, **options}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    watcher = entry.runtime_data.meal_plan
    assert watcher is not None
    return watcher


def _plan_entry(meal_type: MealType, **kw: Any) -> MealPlanEntry:
    return MealPlanEntry(
        id=kw.get("id", 1),
        title="",
        recipe_id=12,
        recipe_name="Soup",
        servings=2,
        note="",
        day=kw.get("day", date(2026, 12, 1)),
        from_date=kw.get("from_date"),
        meal_type=meal_type,
    )


# ---- schedule (pure) --------------------------------------------------------


def test_schedule_two_hours_before_and_fallback_time() -> None:
    tz = dt_util.get_default_time_zone()
    settings = MealSettings(
        auto=True, fallback=(("dinner", time(18, 0)),), quiet_start=None
    )
    # Tandoor's meal type time wins.
    lunch = plan_entry(_plan_entry(MealType(2, "Lunch", time(12, 30))), settings, tz)
    assert lunch.meal_at == _at(date(2026, 12, 1), 12, 30)
    assert lunch.due == _at(date(2026, 12, 1), 10, 30)
    # No time in Tandoor: the fallback set here.
    dinner = plan_entry(_plan_entry(MealType(3, "Dinner")), settings, tz)
    assert dinner.meal_at == _at(date(2026, 12, 1), 18)
    assert dinner.due == _at(date(2026, 12, 1), 16)
    # No fallback either: the entry's own (non-midnight) time, else noon.
    own = datetime(2026, 12, 1, 15, 45, tzinfo=tz)
    snack = _plan_entry(MealType(4, "Snack"), from_date=own)
    assert meal_time(snack, settings, tz) == _at(date(2026, 12, 1), 15, 45)
    plain = _plan_entry(MealType(4, "Snack"), from_date=_at(date(2026, 12, 1), 0))
    assert meal_time(plain, settings, tz) == _at(date(2026, 12, 1), 12)
    # A different lead time.
    later = MealSettings(lead=timedelta(minutes=45), quiet_start=None)
    assert plan_entry(
        _plan_entry(MealType(2, "Lunch", time(12))), later, tz
    ).due == _at(date(2026, 12, 1), 11, 15)
    assert suggested_fallback("Dinner") == "18:00"
    assert suggested_fallback("Weekend breakfast") == "07:00"
    assert suggested_fallback("Second lunch") == "12:00"
    assert suggested_fallback("Midnight feast") == "12:00"


def test_meal_type_filter() -> None:
    all_types = MealSettings()
    only_dinner = MealSettings(types=frozenset({3}))
    dinner = _plan_entry(MealType(3, "Dinner"))
    lunch = _plan_entry(MealType(2, "Lunch"))
    assert all_types.wants(dinner)
    assert all_types.wants(lunch)
    assert only_dinner.wants(dinner)
    assert not only_dinner.wants(lunch)


def test_quiet_hours_shift_and_skip() -> None:
    tz = dt_util.get_default_time_zone()
    settings = MealSettings()  # 22:00-06:00, 2 h lead
    day = date(2026, 12, 1)
    # Breakfast 07:00 is due 05:00, inside quiet hours: moved to 06:00.
    breakfast = plan_entry(_plan_entry(MealType(1, "Breakfast", time(7))), settings, tz)
    assert breakfast.due == _at(day, 6)
    # 05:30 is due 03:30; quiet hours end at 06:00, after the meal: skipped.
    early = plan_entry(_plan_entry(MealType(5, "Early", time(5, 30))), settings, tz)
    assert early.due is None
    # 23:30 snack is due 21:30 (not quiet).
    late = plan_entry(_plan_entry(MealType(6, "Late", time(23, 30))), settings, tz)
    assert late.due == _at(day, 21, 30)
    # Due 22:15 (inside quiet hours, before midnight) for a 00:15 meal: the
    # end (06:00 next day) is after the meal: skipped.
    midnight = plan_entry(
        _plan_entry(MealType(7, "Midnight", time(0, 15))), settings, tz
    )
    assert midnight.due is None
    # Quiet hours off (start == end).
    off = MealSettings(quiet_start=time(6), quiet_end=time(6))
    assert plan_entry(
        _plan_entry(MealType(1, "Breakfast", time(7))), off, tz
    ).due == _at(day, 5)


# ---- auto-print ---------------------------------------------------------------


async def test_prints_once_across_restart(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    _mock(aioclient_mock, [_entry_json(1, DINNER, servings=6)])
    watcher = await _setup(hass, config_entry)
    day = _tomorrow()
    assert [p.entry.id for p in watcher.plans()] == [1]
    assert watcher.next_print(_at(day, 8)).due == _at(day, 16)
    sensor = hass.states.get("sensor.tiny_press_next_recipe_print")
    assert sensor.attributes["recipe"] == "Chicken Tikka Masala"
    assert sensor.attributes["servings"] == 6
    # Not yet due.
    assert await watcher.async_check(_at(day, 15, 59)) == 0
    assert not printer.jobs
    assert await watcher.async_check(_at(day, 16, 0)) == 1
    assert len(printer.jobs) == 1
    last = config_entry.runtime_data.store.last_print
    assert last["type"] == "recipe"
    assert watcher.print_state(1)["status"] == PRINTED
    # Again: nothing.
    assert await watcher.async_check(_at(day, 16, 5)) == 0
    # Restart: the store remembers it printed.
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    watcher = config_entry.runtime_data.meal_plan
    assert await watcher.async_check(_at(day, 16, 10)) == 0
    assert len(printer.jobs) == 1
    assert watcher.next_print(_at(day, 16, 10)) is None


async def test_auto_print_off_by_default(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    _mock(aioclient_mock, [_entry_json(1, DINNER)])
    watcher = await _setup(hass, config_entry, meal_auto_print=False)
    assert await watcher.async_check(_at(_tomorrow(), 17)) == 0
    assert not printer.jobs
    assert hass.states.get("sensor.tiny_press_next_recipe_print").state == "unknown"


async def test_meal_type_filter_and_note_only_entry(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    _mock(
        aioclient_mock,
        [
            _entry_json(1, DINNER),
            _entry_json(
                2, LUNCH, recipe=False, title="Leftovers", note="Use up the **soup**"
            ),
        ],
    )
    watcher = await _setup(hass, config_entry, meal_types=[2])
    day = _tomorrow()
    # Only lunch is picked; it has no recipe: a note card prints.
    assert await watcher.async_check(_at(day, 10)) == 1
    assert config_entry.runtime_data.store.last_print["type"] == "meal_note"
    assert await watcher.async_check(_at(day, 16)) == 0
    assert len(printer.jobs) == 1
    assert watcher.print_state(1) is None


async def test_quiet_hours_move_and_skip_notified(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    _mock(aioclient_mock, [_entry_json(1, BREAKFAST), _entry_json(2, EARLY)])
    watcher = await _setup(hass, config_entry)
    day = _tomorrow()
    with patch(
        "custom_components.tiny_press.meal_plan.persistent_notification.async_create"
    ) as notify:
        # 05:00: breakfast's 2 h mark is inside quiet hours, so it waits.
        assert await watcher.async_check(_at(day, 5)) == 0
        assert not printer.jobs
        # The early meal is skipped, and that's notified.
        assert watcher.print_state(2)["status"] == SKIPPED
        assert "quiet hours" in notify.call_args.args[1]
        assert await watcher.async_check(_at(day, 6)) == 1
    assert watcher.print_state(1)["status"] == PRINTED


async def test_moved_and_deleted_entries(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    day = _tomorrow()
    _mock(aioclient_mock, [_entry_json(1, DINNER), _entry_json(2, LUNCH)])
    watcher = await _setup(hass, config_entry)
    # At 16:00 lunch (12:00) is over: it never prints after the meal.
    assert await watcher.async_check(_at(day, 16)) == 1
    assert watcher.print_state(2) is None
    assert await watcher.async_check(_at(day, 10)) == 1  # (as if at 10:00)
    # Dinner moves to the next day: it's rescheduled and prints again then.
    _mock(
        aioclient_mock,
        [_entry_json(1, DINNER, day=day + timedelta(days=1)), _entry_json(2, LUNCH)],
    )
    assert await watcher.async_refresh()
    assert watcher.next_print(_at(day, 17)).meal_at == _at(day + timedelta(days=1), 18)
    assert await watcher.async_check(_at(day, 17)) == 0
    assert await watcher.async_check(_at(day + timedelta(days=1), 16)) == 1
    # Lunch is deleted in Tandoor: forgotten, and a deleted entry never prints.
    _mock(aioclient_mock, [_entry_json(1, DINNER, day=day + timedelta(days=1))])
    assert await watcher.async_refresh()
    assert watcher.print_state(2) is None
    assert [p.entry.id for p in watcher.plans()] == [1]
    # A deleted entry that hadn't printed yet is cancelled.
    _mock(aioclient_mock, [_entry_json(3, DINNER, day=day + timedelta(days=2))])
    assert await watcher.async_refresh()
    _mock(aioclient_mock, [])
    assert await watcher.async_refresh()
    assert await watcher.async_check(_at(day + timedelta(days=2), 16)) == 0
    assert watcher.print_state(3) is None


async def test_offline_retries_then_notifies(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    calls: list[ServiceCall] = []

    async def phone(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register("notify", "mobile_app_phone", phone)
    _mock(aioclient_mock, [_entry_json(1, DINNER)])
    watcher = await _setup(hass, config_entry, notify_targets=["mobile_app_phone"])
    coordinator = config_entry.runtime_data
    day = _tomorrow()
    coordinator.async_set_updated_data(PrinterState(online=False))
    start = _at(day, 16)
    assert await watcher.async_check(start) == 0
    state = watcher.print_state(1)
    assert state["status"] == "retrying"
    assert state["next_try"] == (start + timedelta(minutes=5)).isoformat()
    # Between retries nothing is tried.
    assert await watcher.async_check(start + timedelta(minutes=3)) == 0
    for minutes in (5, 10, 15, 20, 25):
        assert await watcher.async_check(start + timedelta(minutes=minutes)) == 0
        assert watcher.print_state(1)["status"] == "retrying"
    assert not calls
    assert await watcher.async_check(start + timedelta(minutes=30)) == 0
    assert watcher.print_state(1)["status"] == GAVE_UP
    assert calls[0].data["message"] == "Couldn't print Chicken Tikka Masala for Dinner."
    # The printer comes back: it gave up, so nothing prints late.
    coordinator.async_set_updated_data(PrinterState(online=True))
    assert await watcher.async_check(start + timedelta(minutes=40)) == 0
    assert not printer.jobs


async def test_retry_never_prints_after_the_meal(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    _mock(aioclient_mock, [_entry_json(1, DINNER)])
    watcher = await _setup(hass, config_entry, meal_lead_hours=0.25)
    coordinator = config_entry.runtime_data
    day = _tomorrow()
    coordinator.async_set_updated_data(PrinterState(online=False))
    with patch(
        "custom_components.tiny_press.meal_plan.persistent_notification.async_create"
    ) as notify:
        assert await watcher.async_check(_at(day, 17, 45)) == 0
        assert await watcher.async_check(_at(day, 17, 50)) == 0
        # 17:55 + 5 min reaches the meal: give up now, not print at 18:00.
        assert await watcher.async_check(_at(day, 17, 55)) == 0
        assert watcher.print_state(1)["status"] == GAVE_UP
        assert notify.call_args.args[1].startswith("Couldn't print")
    coordinator.async_set_updated_data(PrinterState(online=True))
    assert await watcher.async_check(_at(day, 18, 1)) == 0
    assert not printer.jobs


async def test_tandoor_down_keeps_the_last_meal_plan(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    _mock(aioclient_mock, [_entry_json(1, DINNER)])
    watcher = await _setup(hass, config_entry)
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{TANDOOR}/api/meal-type/", exc=TimeoutError())
    assert not await watcher.async_refresh()
    assert watcher.last_error
    assert [p.entry.id for p in watcher.plans()] == [1]
    sensor = hass.states.get("sensor.tiny_press_next_recipe_print")
    assert sensor.attributes["tandoor_error"]


async def test_calendar_sensor_and_print_now(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    day = _tomorrow()
    _mock(
        aioclient_mock,
        [
            _entry_json(1, DINNER, servings=6, note="Double rice"),
            _entry_json(2, LUNCH, recipe=False, title="Leftovers"),
        ],
    )
    watcher = await _setup(hass, config_entry)
    calendar = "calendar.tiny_press_tandoor_meal_plan"
    assert hass.states.get(calendar) is not None
    events = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": calendar,
            "start_date_time": _at(day, 0).isoformat(),
            "end_date_time": _at(day, 23).isoformat(),
        },
        blocking=True,
        return_response=True,
    )
    found = events[calendar]["events"]
    assert [e["summary"] for e in found] == ["Leftovers", "Chicken Tikka Masala"]
    assert dt_util.parse_datetime(found[1]["start"]) == _at(day, 18)
    assert "6 servings" in found[1]["description"]
    assert "Double rice" in found[1]["description"]
    # Print now: the next planned meal (lunch), marked so it won't print again.
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": "button.tiny_press_print_next_meal"},
        blocking=True,
    )
    assert config_entry.runtime_data.store.last_print["type"] == "meal_note"
    assert watcher.print_state(2)["status"] == PRINTED
    assert await watcher.async_check(_at(day, 10)) == 0
    sensor = hass.states.get("sensor.tiny_press_next_recipe_print")
    assert sensor.attributes["next_meal"]["recipe"] == "Leftovers"
    assert dt_util.parse_datetime(sensor.state) == _at(day, 16)


@pytest.mark.parametrize("fallback", [None, "17:30"])
async def test_meal_plan_options_flow(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    printer: FakePrinter,
    aioclient_mock: AiohttpClientMocker,
    fallback: str | None,
) -> None:
    _mock(aioclient_mock, [])
    await _setup(hass, config_entry, meal_auto_print=False, meal_fallback_times={})
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert "meal_plan" in result["menu_options"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "meal_plan"}
    )
    assert result["step_id"] == "meal_plan"
    keys = [str(k) for k in result["data_schema"].schema]
    # Only meal types without a time in Tandoor get a fallback field.
    assert "Dinner time" in keys
    assert "Breakfast time" not in keys
    data: dict[str, Any] = {
        "meal_auto_print": True,
        "meal_lead_hours": 1.5,
        "meal_types": ["3", "1"],
        "meal_quiet_start": "21:00:00",
        "meal_quiet_end": "07:00:00",
        "meal_include_steps": False,
        "meal_qr": True,
        "notify_targets": ["mobile_app_phone"],
    }
    if fallback:
        data["Dinner time"] = f"{fallback}:00"
    result = await hass.config_entries.options.async_configure(result["flow_id"], data)
    await hass.async_block_till_done()
    options = config_entry.options
    assert options["meal_auto_print"] is True
    assert options["meal_lead_hours"] == 1.5
    assert options["meal_types"] == [3, 1]
    assert options["meal_quiet_start"] == "21:00"
    assert options["meal_fallback_times"] == ({"Dinner": fallback} if fallback else {})
    assert options["tandoor_token"] == OPTIONS["tandoor_token"]
