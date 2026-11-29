"""Kid-mode rate limiter: cooldown, prints per hour/day and a daily paper budget.

Enforced in the integration, so buttons, dashboard cards and voice phrases
all share the same limits. Only kid prints count, and each kid has their own
counts (a print counts against the kid it's for). Parents bypass the limits
with ``ignore_limits: true`` on an action; admin users and adults linked to a
profile never count. A kid's own Home Assistant user can't bypass them.
Counts reset at local midnight.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

from .const import PrintType
from .profiles import KID, load_profiles
from .store import TinyPressStore

CONF_LIMITS_ENABLED = "limits_enabled"
CONF_COOLDOWN_S = "limit_cooldown_s"
CONF_PER_HOUR = "limit_per_hour"
CONF_PER_DAY = "limit_per_day"
CONF_PAPER_MM_DAY = "limit_paper_mm_day"
CONF_ADMINS_SKIP = "limit_admins_skip"
CONF_ANSWER_WAIT = "answer_wait_min"  # minutes before a kid can check answers

DEFAULTS: dict[str, Any] = {
    CONF_LIMITS_ENABLED: False,
    CONF_COOLDOWN_S: 120,
    CONF_PER_HOUR: 4,
    CONF_PER_DAY: 10,
    CONF_PAPER_MM_DAY: 1500,
    CONF_ADMINS_SKIP: False,
    CONF_ANSWER_WAIT: 10,
}

KID_TYPES = frozenset(
    {
        PrintType.MAZE,
        PrintType.WORD_SEARCH,
        PrintType.MATH,
        PrintType.JOKE,
        PrintType.FACT,
        PrintType.KID_PACK,
        PrintType.KID_SUDOKU,
        PrintType.SPELLING,
        PrintType.SPELLING_SEARCH,
        PrintType.SPELLING_CROSSWORD,
        PrintType.SPELLING_PACK,
        PrintType.STORY,
    }
)

REASON_COOLDOWN = "cooldown"
REASON_HOUR = "hour"
REASON_DAY = "day"
REASON_PAPER = "paper"


@dataclass(frozen=True, slots=True)
class LimitStatus:
    """Where the limiter stands right now."""

    enabled: bool
    prints_today: int = 0
    prints_left_today: int | None = None
    paper_left_mm: float | None = None
    next_print_at: datetime | None = None  # None: a print is allowed now
    reason: str | None = None  # why the next print would be blocked
    blocked_since: datetime | None = None  # when the wait began (the last print)

    def as_attributes(self) -> dict[str, Any]:
        """State attributes for the sensor (and the dashboard card)."""
        return {
            "enabled": self.enabled,
            "prints_today": self.prints_today,
            "paper_left_mm": self.paper_left_mm,
            "next_print_at": self.next_print_at.isoformat()
            if self.next_print_at
            else None,
            "blocked_reason": self.reason,
            "blocked_since": self.blocked_since.isoformat()
            if self.blocked_since
            else None,
        }


class RateLimiter:
    """Reads its settings from the entry options and its counts from the store."""

    def __init__(self, store: TinyPressStore, options: dict[str, Any]) -> None:
        """Bind to the store and options."""
        self.store = store
        self.profiles = load_profiles(options)
        self.options = {
            **DEFAULTS,
            **{k: v for k, v in options.items() if k in DEFAULTS},
        }

    @property
    def enabled(self) -> bool:
        """True when kid-mode limits are on."""
        return bool(self.options[CONF_LIMITS_ENABLED])

    @property
    def admins_skip(self) -> bool:
        """True when admin users aren't limited."""
        return bool(self.options[CONF_ADMINS_SKIP])

    def per_day(self, kid: str | None) -> int:
        """Return a kid's prints a day: their profile's own limit, else the setting."""
        own = next(
            (p.daily_limit for p in self.profiles if p.id == kid and p.kind == KID),
            0,
        )
        return own or int(self.options[CONF_PER_DAY])

    def _today(self, now: datetime, kid: str | None) -> dict[str, Any]:
        """Today's counts for one kid (each kid has their own)."""
        day = dt_util.as_local(now).date().isoformat()
        data = self.store.data.setdefault("limits", {})
        if data.get("day") != day:
            data.clear()  # a new day starts fresh
            data.update({"day": day, "kids": {}})
        elif "kids" not in data:
            # Today's counts from before per-kid limits: keep them (shared).
            old = {
                "prints": data.pop("prints", []),
                "paper_mm": data.pop("paper_mm", 0.0),
            }
            data["kids"] = {"": old}
        return data["kids"].setdefault(kid or "", {"prints": [], "paper_mm": 0.0})

    def status(
        self, kid: str | None = None, now: datetime | None = None
    ) -> LimitStatus:
        """Compute what a kid (profile ID) may print at ``now``."""
        if not self.enabled:
            return LimitStatus(enabled=False)
        now = now or dt_util.utcnow()
        data = self._today(now, kid)
        prints = sorted(datetime.fromisoformat(p) for p in data["prints"])
        per_day = self.per_day(kid)
        per_hour = int(self.options[CONF_PER_HOUR])
        cooldown = timedelta(seconds=int(self.options[CONF_COOLDOWN_S]))
        paper_left = max(0.0, float(self.options[CONF_PAPER_MM_DAY]) - data["paper_mm"])
        left = max(0, per_day - len(prints))
        midnight = dt_util.start_of_local_day(dt_util.as_local(now)) + timedelta(days=1)
        waits: list[tuple[datetime, str]] = []
        if left == 0:
            waits.append((dt_util.as_utc(midnight), REASON_DAY))
        if paper_left <= 0:
            waits.append((dt_util.as_utc(midnight), REASON_PAPER))
        hour_ago = now - timedelta(hours=1)
        recent = [p for p in prints if p > hour_ago]
        if per_hour and len(recent) >= per_hour:
            waits.append((recent[-per_hour] + timedelta(hours=1), REASON_HOUR))
        if prints and prints[-1] + cooldown > now:
            waits.append((prints[-1] + cooldown, REASON_COOLDOWN))
        next_at, reason = max(waits) if waits else (None, None)
        since = prints[-1] if next_at and prints else None
        return LimitStatus(
            True, len(prints), left, round(paper_left), next_at, reason, since
        )

    def record(
        self, length_mm: float, kid: str | None = None, now: datetime | None = None
    ) -> None:
        """Count a finished print against a kid (profile ID)."""
        if not self.enabled:
            return
        now = now or dt_util.utcnow()
        data = self._today(now, kid)
        data["prints"].append(now.isoformat())
        data["paper_mm"] = round(data["paper_mm"] + length_mm, 1)
        self.store.save()
