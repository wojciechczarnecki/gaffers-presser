from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import text
from sqlmodel import Session, select

from app.alerts.schedule import deadline_key
from app.alerts.schemas import AlertDeadline
from app.fpl.calendar import current_season
from app.fpl.models.reference import Gameweek


@dataclass(frozen=True)
class PlayerMatch:
    fixture_id: int
    gameweek: int
    kickoff_at: datetime
    minutes: int | None
    started: bool | None


@dataclass(frozen=True)
class Settlement:
    match: PlayerMatch | None
    reason: str | None = None  # no_result | no_match


@dataclass(frozen=True)
class SettledGameweek:
    gameweek: int
    deadline: AlertDeadline


def _fixture_minutes(explain: list, fixture_id: int) -> int:
    for entry in explain:
        if entry.get("fixture") == fixture_id:
            for stat in entry.get("stats", []):
                if stat.get("identifier") == "minutes":
                    return int(stat.get("value", 0))
    return 0


def _started(starts: int, count: int, minutes: dict[int, int], fixture_id: int) -> bool | None:
    """Whether the player started `fixture_id`, from the gameweek's total starts and the minutes
    of each of his matches in it; None when the numbers do not say."""
    if starts == 0:
        return False
    if starts == count:
        return True
    if minutes[fixture_id] == 0:
        return False
    if starts == 1 and all(value == 0 for key, value in minutes.items() if key != fixture_id):
        return True
    return None


@dataclass
class SeasonResults:
    by_player: dict[int, list[PlayerMatch]] = field(default_factory=dict)
    rows: set[tuple[int, int]] = field(default_factory=set)
    unknown: dict[int, list[PlayerMatch]] = field(default_factory=dict)
    teams: dict[int, int] = field(default_factory=dict)

    def settle_match(self, player: int, gameweek: int, deadline_at: datetime) -> Settlement:
        if (player, gameweek) not in self.rows:
            return Settlement(None, "no_result")
        candidates = [
            match
            for match in self.by_player.get(player, [])
            if match.gameweek == gameweek and match.kickoff_at > deadline_at
        ]
        if not candidates:
            return Settlement(None, "no_match")
        return Settlement(min(candidates, key=lambda m: m.kickoff_at))

    def matches_before(self, player: int, moment: datetime) -> list[PlayerMatch]:
        played = [m for m in self.by_player.get(player, []) if m.kickoff_at < moment]
        gaps = [
            m for m in self.unknown.get(self.teams.get(player, -1), []) if m.kickoff_at < moment
        ]
        return sorted([*played, *gaps], key=lambda m: m.kickoff_at, reverse=True)


def load_season_results(session: Session, season: str) -> SeasonResults:
    kickoffs = {
        row.fpl_id: row
        for row in session.execute(
            text(
                "SELECT fpl_id, gameweek_fpl_id, kickoff_at, team_h_fpl_id, team_a_fpl_id"
                " FROM fixture WHERE season = :season"
            ),
            {"season": season},
        )
    }
    results = SeasonResults()
    gameweeks_with_rows: set[int] = set()
    rows = session.execute(
        text(
            "SELECT player_fpl_id, gameweek_fpl_id, starts, minutes, explain"
            " FROM player_gameweek_result WHERE season = :season"
        ),
        {"season": season},
    )
    by_player: dict[int, list[PlayerMatch]] = defaultdict(list)
    for row in rows:
        results.rows.add((row.player_fpl_id, row.gameweek_fpl_id))
        gameweeks_with_rows.add(row.gameweek_fpl_id)
        explain = row.explain or []
        fixture_ids = [entry["fixture"] for entry in explain]
        minutes = {
            fixture_id: (
                row.minutes if len(fixture_ids) == 1 else _fixture_minutes(explain, fixture_id)
            )
            for fixture_id in fixture_ids
        }
        for fixture_id in fixture_ids:
            fixture = kickoffs.get(fixture_id)
            if fixture is None or fixture.kickoff_at is None:
                continue
            by_player[row.player_fpl_id].append(
                PlayerMatch(
                    fixture_id,
                    row.gameweek_fpl_id,
                    fixture.kickoff_at,
                    minutes[fixture_id],
                    _started(row.starts, len(fixture_ids), minutes, fixture_id),
                )
            )
    results.by_player = {
        player: sorted(m, key=lambda x: x.kickoff_at) for player, m in by_player.items()
    }
    unknown: dict[int, list[PlayerMatch]] = defaultdict(list)
    for fixture_id, fixture in kickoffs.items():
        if fixture.kickoff_at is None or fixture.gameweek_fpl_id in gameweeks_with_rows:
            continue
        if fixture.gameweek_fpl_id is None:
            continue
        match = PlayerMatch(fixture_id, fixture.gameweek_fpl_id, fixture.kickoff_at, None, None)
        unknown[fixture.team_h_fpl_id].append(match)
        unknown[fixture.team_a_fpl_id].append(match)
    results.unknown = dict(unknown)
    results.teams = {
        row.fpl_id: row.team_fpl_id
        for row in session.execute(
            text("SELECT fpl_id, team_fpl_id FROM player WHERE season = :season"),
            {"season": season},
        )
    }
    return results


def settled_gameweeks(session: Session) -> list[SettledGameweek]:
    season = current_season(session)
    if season is None:
        return []
    rows = session.exec(
        select(Gameweek)
        .where(
            Gameweek.season == season,
            Gameweek.finished.is_(True),  # type: ignore[attr-defined]
            Gameweek.data_checked.is_(True),  # type: ignore[attr-defined]
        )
        .order_by(Gameweek.fpl_id)
    ).all()
    with_rows = {
        row.gameweek_fpl_id
        for row in session.execute(
            text(
                "SELECT DISTINCT gameweek_fpl_id FROM player_gameweek_result WHERE season = :season"
            ),
            {"season": season},
        )
    }
    return [
        SettledGameweek(
            row.fpl_id,
            AlertDeadline(
                deadline_key(season, row.fpl_id), row.deadline_at, False, season, row.fpl_id
            ),
        )
        for row in rows
        if row.fpl_id in with_rows
    ]
