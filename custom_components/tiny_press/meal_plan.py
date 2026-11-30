"""Auto-print recipes from Tandoor's meal plan (off by default).

The meal plan for the next 7 days is read when Home Assistant starts and
every 15 minutes. Each entry's meal time is its meal type's time in Tandoor,
else the fallback time set for that meal type here, else the entry's own
time, else noon. Its print is due a lead time before the meal (default 2 h).

- A print due inside quiet hours moves to the end of the quiet hours when
  that's still before the meal; otherwise it's skipped (and notified).
- Each entry prints once: its ID and meal time are remembered in the store,
  so a restart doesn't print it again. A moved entry is rescheduled; a
  deleted one is dropped.
- Printer offline or out of paper: retry every 5 minutes for up to 30, then
  notify. Nothing prints at or after the meal time.
- An entry without a recipe prints a short card with its title and note.

Recipe prints are not kid prints: kid-mode limits never apply.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta, tzinfo
import logging
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from . import jobs
from .const import (
    CONF_MEAL_AUTO,
    CONF_MEAL_FALLBACK,
    CONF_MEAL_LEAD_H,
    CONF_MEAL_QR,
    CONF_MEAL_QUIET_END,
    CONF_MEAL_QUIET_START,
    CONF_MEAL_STEPS,
    CONF_MEAL_TYPES,
    CONF_NOTIFY,
    DEFAULT_MEAL_LEAD_H,
    DEFAULT_MEAL_QUIET_END,
    DEFAULT_MEAL_QUIET_START,
    DOMAIN,
    PaperState,
)
from .coordinator import TinyPressCoordinator
from .recipes import async_recipe_job, client_for
from .tandoor import MealPlanEntry, MealType, TandoorError

_LOGGER = logging.getLogger(__name__)

REFRESH = timedelta(minutes=15)
TICK = timedelta(minutes=1)
DAYS_AHEAD = 7
RETRY_EVERY = timedelta(minutes=5)
RETRY_FOR = timedelta(minutes=30)
EVENT_LENGTH = timedelta(hours=1)
NOON = time(12, 0)
SETTING_CACHE = "meal_plan_cache"
SETTING_PRINTS = "meal_plan_prints"
READY = (PaperState.OK, PaperState.NEAR_END)
NOTIFICATION_ID = f"{DOMAIN}_meal_plan"

PRINTED = "printed"
SKIPPED = "skipped"
GAVE_UP = "gave_up"
DONE = (PRINTED, SKIPPED, GAVE_UP)

# Suggested fallback times by meal type name, when Tandoor has none.
FALLBACK_SUGGESTIONS = {
    "breakfast": "07:00",
    "brunch": "10:00",
    "lunch": "12:00",
    "snack": "15:00",
    "tea": "16:00",
    "dinner": "18:00",
    "supper": "18:00",
}


def suggested_fallback(name: str) -> str:
    """Return a sensible fallback time for a meal type's name."""
    lower = name.strip().lower()
    for key, value in FALLBACK_SUGGESTIONS.items():
        if key in lower:
            return value
    return "12:00"


def parse_hhmm(value: Any) -> time | None:
    """Return a time from "18:00" or "18:00:00" (None when unset or bad)."""
    if not value:
        return None
    try:
        return time.fromisoformat(str(value))
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class MealSettings:
    """The Meal plan printing options."""

    auto: bool = False
    lead: timedelta = timedelta(hours=DEFAULT_MEAL_LEAD_H)
    types: frozenset[int] = frozenset()  # empty: every meal type
    fallback: tuple[tuple[str, time], ...] = ()  # (meal type name, time)
    quiet_start: time | None = time(22, 0)  # DEFAULT_MEAL_QUIET_START
    quiet_end: time | None = time(6, 0)  # DEFAULT_MEAL_QUIET_END
    include_steps: bool = True
    qr: bool = True

    @classmethod
    def from_options(cls, options: Any) -> MealSettings:
        """Read from the printer's options."""
        fallback = []
        for name, value in (options.get(CONF_MEAL_FALLBACK) or {}).items():
            if (parsed := parse_hhmm(value)) is not None:
                fallback.append((str(name).strip().lower(), parsed))
        start = options.get(CONF_MEAL_QUIET_START, DEFAULT_MEAL_QUIET_START)
        end = options.get(CONF_MEAL_QUIET_END, DEFAULT_MEAL_QUIET_END)
        return cls(
            auto=bool(options.get(CONF_MEAL_AUTO, False)),
            lead=timedelta(
                hours=float(options.get(CONF_MEAL_LEAD_H, DEFAULT_MEAL_LEAD_H))
            ),
            types=frozenset(int(t) for t in options.get(CONF_MEAL_TYPES) or []),
            fallback=tuple(fallback),
            quiet_start=parse_hhmm(start),
            quiet_end=parse_hhmm(end),
            include_steps=bool(options.get(CONF_MEAL_STEPS, True)),
            qr=bool(options.get(CONF_MEAL_QR, True)),
        )

    def fallback_for(self, meal_type: MealType) -> time | None:
        """Return the fallback time set here for a meal type."""
        wanted = meal_type.name.strip().lower()
        return next((t for name, t in self.fallback if name == wanted), None)

    def wants(self, entry: MealPlanEntry) -> bool:
        """Say whether this entry's meal type is picked for auto-print."""
        return not self.types or entry.meal_type.id in self.types


def meal_time(entry: MealPlanEntry, settings: MealSettings, tz: tzinfo) -> datetime:
    """When the meal is: the meal type's time, else the fallback, else its own."""
    at = entry.meal_type.time or settings.fallback_for(entry.meal_type)
    if at is None and entry.from_date is not None:
        own = entry.from_date.timetz()
        if (own.hour, own.minute) != (0, 0):
            at = own.replace(tzinfo=None)
    return datetime.combine(entry.day, at or NOON, tzinfo=tz)


def in_quiet(settings: MealSettings, moment: datetime) -> bool:
    """Say whether ``moment`` (local) falls inside the meal quiet hours."""
    start, end = settings.quiet_start, settings.quiet_end
    if start is None or end is None or start == end:
        return False
    now = moment.time().replace(tzinfo=None)
    if start < end:
        return start <= now < end
    return now >= start or now < end  # spans midnight


def quiet_end_after(settings: MealSettings, moment: datetime) -> datetime:
    """Return the end of the quiet hours that ``moment`` is inside."""
    assert settings.quiet_end is not None
    end = datetime.combine(moment.date(), settings.quiet_end, tzinfo=moment.tzinfo)
    if end <= moment:
        end += timedelta(days=1)
    return end


@dataclass(frozen=True, slots=True)
class PlannedPrint:
    """One entry's print: when the meal is and when the print is due."""

    entry: MealPlanEntry
    meal_at: datetime
    planned: datetime  # meal time minus the lead time
    due: datetime | None  # None: skipped (quiet hours run into the meal)

    @property
    def key(self) -> str:
        """Return the store key (the entry's ID)."""
        return str(self.entry.id)


def plan_entry(
    entry: MealPlanEntry, settings: MealSettings, tz: tzinfo
) -> PlannedPrint:
    """Work out when an entry's recipe should print."""
    meal_at = meal_time(entry, settings, tz)
    planned = meal_at - settings.lead
    due: datetime | None = planned
    if in_quiet(settings, planned):
        moved = quiet_end_after(settings, planned)
        due = moved if moved < meal_at else None
    return PlannedPrint(entry, meal_at, planned, due)


def heading_for(entry: MealPlanEntry, meal_at: datetime) -> str:
    """Return e.g. "Dinner · Tue Dec 1 · 6:00 PM" for the top of the print."""
    when = meal_at.strftime("%a %b %-d · %-I:%M %p")
    return " · ".join(p for p in (entry.meal_type.name, when) if p)


def servings_text(servings: float) -> str:
    """Return 4, or 2.5, for a meal plan entry's servings."""
    return f"{servings:g}"


class MealPlanWatcher:
    """Reads the meal plan and prints each entry's recipe ahead of the meal."""

    def __init__(self, hass: HomeAssistant, coordinator: TinyPressCoordinator) -> None:
        """Set up (call ``async_start`` to begin)."""
        self.hass = hass
        self.coordinator = coordinator
        self._unsubs: list[CALLBACK_TYPE] = []
        self._listeners: list[Callable[[], None]] = []
        self._checking = False
        self.last_error: str | None = None

    # ---- lifecycle ----------------------------------------------------------

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Refresh now (or once Home Assistant has started), then every 15 min."""
        self._unsubs.append(
            async_track_time_interval(self.hass, self._refresh_tick, REFRESH)
        )
        self._unsubs.append(async_track_time_interval(self.hass, self._tick, TICK))
        if self.hass.is_running:
            self._start_refresh()
        else:

            @callback
            def started(_event: Event) -> None:
                self._start_refresh()

            self._unsubs.append(
                self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, started)
            )
        return self.async_stop

    @callback
    def _start_refresh(self) -> None:
        """Read the meal plan in the background (cancelled if the entry unloads)."""
        self.coordinator.config_entry.async_create_background_task(
            self.hass, self._refresh_tick(), f"{DOMAIN} meal plan refresh"
        )

    @callback
    def async_stop(self) -> None:
        """Stop refreshing and printing."""
        while self._unsubs:
            self._unsubs.pop()()

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> CALLBACK_TYPE:
        """Call ``update`` when the meal plan or a print's state changes."""
        self._listeners.append(update)

        @callback
        def remove() -> None:
            if update in self._listeners:
                self._listeners.remove(update)

        return remove

    @callback
    def _changed(self) -> None:
        for update in list(self._listeners):
            update()

    # ---- data ---------------------------------------------------------------

    @property
    def settings(self) -> MealSettings:
        """Return the current Meal plan printing options."""
        return MealSettings.from_options(self.coordinator.config_entry.options)

    def _cache(self) -> dict[str, Any]:
        return dict(self.coordinator.store.get_setting(SETTING_CACHE) or {})

    @property
    def entries(self) -> list[MealPlanEntry]:
        """Return the meal plan as last read (kept across restarts)."""
        out = []
        for raw in self._cache().get("entries") or []:
            try:
                out.append(MealPlanEntry.from_dict(raw))
            except KeyError, ValueError, TypeError:
                continue
        return out

    @property
    def meal_types(self) -> list[MealType]:
        """Return the meal types as last read."""
        return [
            MealType(int(t["id"]), t.get("name") or "", parse_hhmm(t.get("time")))
            for t in self._cache().get("meal_types") or []
        ]

    @property
    def refreshed(self) -> datetime | None:
        """Return when the meal plan was last read successfully."""
        value = self._cache().get("refreshed")
        return dt_util.parse_datetime(value) if value else None

    def _prints(self) -> dict[str, Any]:
        return dict(self.coordinator.store.get_setting(SETTING_PRINTS) or {})

    def _save_prints(self, prints: dict[str, Any]) -> None:
        self.coordinator.store.set_setting(SETTING_PRINTS, prints)

    def print_state(self, entry_id: int) -> dict[str, Any] | None:
        """Return what happened to an entry's print, if anything."""
        return self._prints().get(str(entry_id))

    def plans(self, *, only_wanted: bool = False) -> list[PlannedPrint]:
        """Return every entry's planned print, soonest meal first."""
        settings = self.settings
        tz = dt_util.get_default_time_zone()
        out = [
            plan_entry(e, settings, tz)
            for e in self.entries
            if not only_wanted or settings.wants(e)
        ]
        return sorted(out, key=lambda p: (p.meal_at, p.entry.id))

    def next_print(self, now: datetime | None = None) -> PlannedPrint | None:
        """Return the next print auto-print will make (None when off)."""
        if not self.settings.auto:
            return None
        now = now or dt_util.now()
        prints = self._prints()
        for plan in self.plans(only_wanted=True):
            if plan.due is None or plan.meal_at <= now:
                continue
            state = prints.get(plan.key)
            if (
                state
                and state.get("meal_at") == plan.meal_at.isoformat()
                and state.get("status") in DONE
            ):
                continue
            return plan
        return None

    def next_meal(self, now: datetime | None = None) -> PlannedPrint | None:
        """Return the next planned meal (any meal type)."""
        now = now or dt_util.now()
        return next((p for p in self.plans() if p.meal_at > now), None)

    # ---- refresh ------------------------------------------------------------

    async def _refresh_tick(self, _now: datetime | None = None) -> None:
        await self.async_refresh()
        await self.async_check(dt_util.now())

    async def async_refresh(self) -> bool:
        """Read the next 7 days of the meal plan and the meal types."""
        try:
            client = client_for(self.hass, self.coordinator)
        except HomeAssistantError:
            return False
        today = dt_util.now().date()
        try:
            types = await client.async_meal_types()
            # From yesterday, in case Tandoor's timezone is behind ours.
            entries = await client.async_meal_plan(
                today - timedelta(days=1), today + timedelta(days=DAYS_AHEAD)
            )
        except TandoorError as err:
            if self.last_error != str(err):
                _LOGGER.info("Couldn't read Tandoor's meal plan: %s", err)
            self.last_error = str(err)
            self._changed()
            return False
        self.last_error = None
        self.coordinator.store.set_setting(
            SETTING_CACHE,
            {
                "entries": [e.as_dict() for e in entries],
                "meal_types": [
                    {
                        "id": t.id,
                        "name": t.name,
                        "time": t.time.isoformat() if t.time else None,
                    }
                    for t in types
                ],
                "refreshed": dt_util.utcnow().isoformat(),
            },
        )
        # A deleted entry's print is cancelled (forgotten).
        ids = {str(e.id) for e in entries}
        prints = self._prints()
        if any(key not in ids for key in prints):
            self._save_prints({k: v for k, v in prints.items() if k in ids})
        self._changed()
        return True

    # ---- printing -----------------------------------------------------------

    async def _tick(self, _now: datetime | None = None) -> None:
        await self.async_check(dt_util.now())

    async def async_check(self, now: datetime) -> int:
        """Print whatever is due; returns how many printed."""
        settings = self.settings
        if not settings.auto or self._checking:
            return 0
        self._checking = True
        try:
            return await self._check(now, settings)
        finally:
            self._checking = False

    async def _check(self, now: datetime, settings: MealSettings) -> int:
        prints = self._prints()
        printed = 0
        changed = False
        for plan in self.plans(only_wanted=True):
            state = prints.get(plan.key)
            if state and state.get("meal_at") != plan.meal_at.isoformat():
                state = None  # the entry moved: start over at its new time
                prints.pop(plan.key, None)
                changed = True
            if state and state.get("status") in DONE:
                continue
            if plan.meal_at <= now:
                if state and state.get("first_failed"):
                    await self._give_up(plan, prints)
                    changed = True
                continue
            if plan.due is None:
                if now >= plan.planned:
                    prints[plan.key] = {
                        "meal_at": plan.meal_at.isoformat(),
                        "status": SKIPPED,
                    }
                    changed = True
                    await self._notify(
                        plan,
                        f"Skipped printing {plan.entry.name} for "
                        f"{plan.entry.meal_type.name or 'the meal'}: it was due "
                        "during quiet hours, which last until the meal.",
                    )
                continue
            if now < plan.due:
                continue
            retry_at = state.get("next_try") if state else None
            if retry_at and now < datetime.fromisoformat(retry_at):
                continue
            if await self._try_print(plan):
                prints[plan.key] = {
                    "meal_at": plan.meal_at.isoformat(),
                    "status": PRINTED,
                    "printed_at": dt_util.utcnow().isoformat(),
                }
                printed += 1
            else:
                first = (state or {}).get("first_failed") or now.isoformat()
                if now - datetime.fromisoformat(first) >= RETRY_FOR or (
                    now + RETRY_EVERY >= plan.meal_at
                ):
                    await self._give_up(plan, prints)
                else:
                    prints[plan.key] = {
                        "meal_at": plan.meal_at.isoformat(),
                        "status": "retrying",
                        "first_failed": first,
                        "next_try": (now + RETRY_EVERY).isoformat(),
                    }
            changed = True
        if changed:
            self._save_prints(prints)
            self._changed()
        return printed

    async def _give_up(self, plan: PlannedPrint, prints: dict[str, Any]) -> None:
        prints[plan.key] = {"meal_at": plan.meal_at.isoformat(), "status": GAVE_UP}
        await self._notify(
            plan,
            f"Couldn't print {plan.entry.name} for "
            f"{plan.entry.meal_type.name or 'the meal'}.",
        )

    async def _try_print(self, plan: PlannedPrint) -> bool:
        """Print one entry if the printer is ready; False on any failure."""
        data = self.coordinator.data
        if data is None or data.paper not in READY:
            _LOGGER.info(
                "Meal plan: printer not ready (%s) for %s",
                data.paper.value if data else "unknown",
                plan.entry.name,
            )
            return False
        try:
            await self.async_print_plan(plan)
        except HomeAssistantError as err:
            _LOGGER.info("Meal plan: %s didn't print: %s", plan.entry.name, err)
            return False
        return True

    async def async_print_plan(self, plan: PlannedPrint) -> dict[str, Any]:
        """Print an entry: its recipe at the entry's servings, or a note card."""
        settings = self.settings
        entry = plan.entry
        heading = heading_for(entry, plan.meal_at)
        if entry.recipe_id is None:
            title = entry.title or entry.meal_type.name or "Meal plan"
            job = jobs.meal_note_job(title, heading, entry.note)
        else:
            job = await async_recipe_job(
                self.hass,
                self.coordinator,
                entry.recipe_id,
                servings=entry.servings,
                include_steps=settings.include_steps,
                qr=settings.qr,
                heading=heading,
            )
        job.response["meal_plan_entry"] = entry.id
        return await self.coordinator.async_print(job)

    async def async_print_next(self) -> dict[str, Any]:
        """Print the next planned meal now ("Print now")."""
        plan = self.next_meal()
        if plan is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_planned_meal"
            )
        response = await self.async_print_plan(plan)
        # Printed by hand: auto-print won't print it again at the same time.
        prints = self._prints()
        prints[plan.key] = {
            "meal_at": plan.meal_at.isoformat(),
            "status": PRINTED,
            "printed_at": dt_util.utcnow().isoformat(),
        }
        self._save_prints(prints)
        self._changed()
        return response

    async def _notify(self, plan: PlannedPrint, message: str) -> None:
        """Tell the household (notify targets, else a persistent notification)."""
        await async_notify(
            self.hass,
            self.coordinator.config_entry.options,
            "Tiny Press meal plan",
            message,
            notification_id=f"{NOTIFICATION_ID}_{plan.key}",
        )


async def async_notify(
    hass: HomeAssistant,
    options: Any,
    title: str,
    message: str,
    notification_id: str = NOTIFICATION_ID,
) -> None:
    """Send to the Notify targets setting; with none, a persistent notification."""
    targets = [str(t).strip() for t in options.get(CONF_NOTIFY) or [] if str(t).strip()]
    sent = False
    for target in targets:
        try:
            if target.startswith("notify.") and hass.states.get(target) is not None:
                # A notify entity.
                await hass.services.async_call(
                    "notify",
                    "send_message",
                    {"entity_id": target, "title": title, "message": message},
                    blocking=True,
                )
            else:
                # A notify action, e.g. "mobile_app_heathers_phone".
                await hass.services.async_call(
                    "notify",
                    target.removeprefix("notify."),
                    {"title": title, "message": message},
                    blocking=True,
                )
            sent = True
        except HomeAssistantError as err:
            _LOGGER.warning("Notify target %s failed: %s", target, err)
    if not sent:
        persistent_notification.async_create(
            hass, message, title=title, notification_id=notification_id
        )
