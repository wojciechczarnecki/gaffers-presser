from datetime import datetime

from sqlalchemy import Engine
from sqlmodel import Session

from app.fpl.models import PlayerGameweekResult
from app.fpl.models.reference import Fixture, Gameweek, Season, Team
from tests.corroboration.helpers import SEASON


def add_gameweek(
    engine: Engine,
    fpl_id: int,
    deadline_at: datetime,
    finished: bool = True,
    data_checked: bool = True,
    season: str = SEASON,
) -> None:
    with Session(engine) as session, session.begin():
        if session.get(Season, season) is None:
            session.add(Season(label=season))
            session.flush()
        session.add(
            Gameweek(
                season=season,
                fpl_id=fpl_id,
                name=f"Gameweek {fpl_id}",
                deadline_at=deadline_at,
                finished=finished,
                data_checked=data_checked,
            )
        )


def add_match(
    engine: Engine,
    fixture_id: int,
    gameweek: int,
    kickoff: datetime | None,
    home: int = 1,
    away: int = 2,
    season: str = SEASON,
) -> None:
    with Session(engine) as session, session.begin():
        for team in (home, away):
            if session.get(Team, (season, team)) is None:
                session.add(Team(season=season, fpl_id=team, name=f"Team{team}", short_name="T"))
        session.flush()
        session.add(
            Fixture(
                season=season,
                fpl_id=fixture_id,
                gameweek_fpl_id=gameweek,
                kickoff_at=kickoff,
                team_h_fpl_id=home,
                team_a_fpl_id=away,
                finished=True,
            )
        )


def add_result(
    engine: Engine,
    player: int,
    gameweek: int,
    starts: int,
    minutes: dict[int, int],
    season: str = SEASON,
) -> None:
    """A result row; `minutes` maps each fixture of the gameweek to the player's minutes in it."""
    explain = [
        {"fixture": fixture, "stats": [{"identifier": "minutes", "points": 0, "value": value}]}
        for fixture, value in minutes.items()
    ]
    with Session(engine) as session, session.begin():
        session.add(
            PlayerGameweekResult(
                season=season,
                player_fpl_id=player,
                gameweek_fpl_id=gameweek,
                starts=starts,
                minutes=sum(minutes.values()),
                total_points=0,
                explain=explain,
            )
        )
