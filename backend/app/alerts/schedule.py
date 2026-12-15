from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.alerts.config import AlertConfig, Slot, WallClockSlot
from app.alerts.schemas import AlertDeadline
from app.core.errors import ConfigError
from app.core.local_time import WARSAW
from app.fpl.calendar import GameweekState
from app.fpl.deadlines import next_deadline_after

POLLING_MARGIN = timedelta(minutes=10)
MIN_POLLING_WINDOW = timedelta(minutes=90)
BREAKING_WAKE_SECONDS = 5.0
MAX_WAKE_SECONDS = 60.0
MIN_WAKE_SECONDS = 1.0


def parse_gameweek_range(value: str) -> list[int]:
    """`8` or `6-10`; a ValueError when it is neither."""
    first, _, last = value.partition("-")
    start, end = int(first), int(last or first)
    if start < 1 or end < start:
        raise ValueError(value)
    return list(range(start, end + 1))


def deadline_key(season: str, gameweek: int) -> str:
    return f"{season}:gw{gameweek}"


def rehearsal_key(deadline_at: datetime) -> str:
    return f"rehearsal:{deadline_at.astimezone(UTC).strftime('%Y-%m-%dT%H:%MZ')}"


@dataclass(frozen=True)
class ResolvedSlots:
    minutes: tuple[int, ...]
    skipped: tuple[WallClockSlot, ...]


def _wall_clock_minutes(slot: WallClockSlot, deadline_at: datetime) -> int:
    day = deadline_at.astimezone(WARSAW).date() - timedelta(days=slot.days_before)
    moment = datetime.combine(day, slot.at, tzinfo=WARSAW).astimezone(UTC)
    return int((deadline_at - moment).total_seconds() // 60)


def resolve_slots(slots: tuple[Slot, ...], deadline_at: datetime) -> ResolvedSlots:
    kept: list[int] = []
    skipped: list[WallClockSlot] = []
    bound = 0
    for slot in reversed(slots):
        minutes = slot if isinstance(slot, int) else _wall_clock_minutes(slot, deadline_at)
        if isinstance(slot, WallClockSlot) and minutes <= bound:
            skipped.append(slot)
            continue
        kept.append(minutes)
        bound = minutes
    return ResolvedSlots(tuple(reversed(kept)), tuple(reversed(skipped)))


def slot_moments(slots: tuple[Slot, ...], deadline_at: datetime) -> list[datetime]:
    return [
        deadline_at - timedelta(minutes=minutes)
        for minutes in resolve_slots(slots, deadline_at).minutes
    ]


def alert_deadlines(
    season: str | None, gameweeks: list[GameweekState], rehearsal: datetime | None
) -> list[AlertDeadline]:
    deadlines = []
    if season is not None:
        deadlines = [
            AlertDeadline(deadline_key(season, g.fpl_id), g.deadline_at, False, season, g.fpl_id)
            for g in gameweeks
        ]
    if rehearsal is not None:
        deadlines.append(AlertDeadline(rehearsal_key(rehearsal), rehearsal, True, None, None))
    return sorted(deadlines, key=lambda d: d.deadline_at)


def next_alert_deadline(deadlines: list[AlertDeadline], now: datetime) -> AlertDeadline | None:
    return next_deadline_after(deadlines, now, key=lambda d: d.deadline_at)


def due_slots(
    deadline: AlertDeadline, slots: tuple[int, ...], done: set[int], now: datetime
) -> list[int]:
    if now >= deadline.deadline_at:
        return []
    return [
        slot
        for slot in slots
        if slot not in done and now >= deadline.deadline_at - timedelta(minutes=slot)
    ]


def breaking_open(deadline: AlertDeadline, last_slot_done: bool, now: datetime) -> bool:
    return last_slot_done and now < deadline.deadline_at


def next_wake(
    deadline: AlertDeadline | None, slots: tuple[int, ...], done: set[int], now: datetime
) -> float:
    if deadline is None or now >= deadline.deadline_at:
        return MAX_WAKE_SECONDS
    if breaking_open(deadline, slots[-1] in done, now):
        return BREAKING_WAKE_SECONDS
    upcoming = [
        deadline.deadline_at - timedelta(minutes=slot) for slot in slots if slot not in done
    ]
    wait = (min(upcoming) - now).total_seconds()
    return min(max(wait, MIN_WAKE_SECONDS), MAX_WAKE_SECONDS)


def polling_window(config: AlertConfig | None) -> timedelta:
    # a wall-clock last slot moves per deadline, so breaking runs from it on sparse polling
    # plus the pre-slot poll; following it would mean hours of fast polling (ban risk)
    if config is None or not isinstance(config.slots[-1], int):
        return MIN_POLLING_WINDOW
    return max(MIN_POLLING_WINDOW, timedelta(minutes=config.slots[-1]) + POLLING_MARGIN)


def alert_span_start(config: AlertConfig, deadline_at: datetime) -> datetime:
    start = deadline_at - polling_window(config)
    moments = slot_moments(config.slots, deadline_at)
    return min(start, moments[0]) if moments else start


def check_rehearsal(config: AlertConfig, real_deadlines: list[datetime], now: datetime) -> None:
    rehearsal = config.rehearsal_deadline
    if rehearsal is None or rehearsal <= now:
        return
    rehearsal_start = alert_span_start(config, rehearsal)
    for deadline in real_deadlines:
        if rehearsal_start < deadline and alert_span_start(config, deadline) < rehearsal:
            raise ConfigError("ALERT_REHEARSAL_DEADLINE overlaps the alert span of a real deadline")
