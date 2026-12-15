from dataclasses import dataclass, field
from math import sqrt
from statistics import NormalDist

from app.alerts.settlement.matches import PlayerMatch

SCORED_TYPES = ("out", "benched", "confirmed_starter")
DESCRIPTIVE_TYPES = ("doubt", "available")
Z = NormalDist().inv_cdf(0.975)


def verdict(event_type: str, match: PlayerMatch) -> bool | None:
    """Whether a claim or card of this type was right; None when it cannot be told because the
    start is unknown. `out` is judged by minutes alone."""
    if event_type == "out":
        return match.minutes == 0
    if event_type == "benched":
        return None if match.started is None else not match.started
    if event_type == "confirmed_starter":
        return match.started
    raise ValueError(f"{event_type} is not scored")


def naive_verdict(
    event_type: str, previous: PlayerMatch | None, current: PlayerMatch
) -> bool | None:
    """Whether "he does what he did in his previous match" was right; None when the previous
    match, or what it needs, is not known."""
    if previous is None:
        return None
    if event_type == "out":
        if previous.minutes is None or current.minutes is None:
            return None
        return (previous.minutes > 0) == (current.minutes > 0)
    if previous.started is None or current.started is None:
        return None
    return previous.started == current.started


def wilson(right: int, total: int) -> tuple[float, float]:
    if total == 0:
        return 0.0, 1.0
    p = right / total
    scale = 1 + Z * Z / total
    centre = (p + Z * Z / (2 * total)) / scale
    half = Z * sqrt(p * (1 - p) / total + Z * Z / (4 * total * total)) / scale
    return max(0.0, centre - half), min(1.0, centre + half)


@dataclass
class Score:
    right: int = 0
    total: int = 0
    unsettled: int = 0
    naive_right: int = 0
    naive_total: int = 0
    naive_missing: int = 0
    post_ids: set[int] = field(default_factory=set)
    gameweek_set: set[int] = field(default_factory=set)

    @property
    def posts(self) -> int:
        return len(self.post_ids)

    @property
    def gameweeks(self) -> int:
        return len(self.gameweek_set)

    @property
    def interval(self) -> tuple[float, float]:
        return wilson(self.right, self.total)

    def add(
        self,
        event_type: str,
        current: PlayerMatch,
        previous: PlayerMatch | None,
        x_id: int,
        gameweek: int,
    ) -> None:
        result = verdict(event_type, current)
        if result is None:
            self.unsettled += 1
            return
        self.total += 1
        self.right += result
        self.post_ids.add(x_id)
        self.gameweek_set.add(gameweek)
        naive = naive_verdict(event_type, previous, current)
        if naive is None:
            self.naive_missing += 1
        else:
            self.naive_total += 1
            self.naive_right += naive


@dataclass
class Descriptive:
    settled: int = 0
    start_known: int = 0
    started: int = 0
    played: int = 0

    def add(self, match: PlayerMatch) -> None:
        self.settled += 1
        if match.started is not None:
            self.start_known += 1
            self.started += match.started
        self.played += (match.minutes or 0) > 0
