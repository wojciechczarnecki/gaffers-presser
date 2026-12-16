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


def ensure_tweet(engine: Engine, x_id: int, created_at: datetime, author: str = "reporter") -> None:
    from app.tweets.models import Tweet
    from tests.retrieval.helpers import add_tweet

    with Session(engine) as session:
        known = session.get(Tweet, x_id) is not None
    if not known:
        add_tweet(engine, x_id, text=f"post {x_id}", created_at=created_at, author=author)


def add_alert(
    engine: Engine,
    key: str,
    deadline_at: datetime,
    gameweek: int | None,
    as_of: datetime,
    cards: dict[int, tuple[str, str, int] | int],
    status: str = "sent",
    kind: str = "digest",
    season: str = SEASON,
) -> int | None:
    """An alert at `as_of`: a player maps to (event type, grade, anchor x_id) for a stored card
    with its post, or to an anchor x_id alone for a post with no stored card. A `gameweek` of
    None records a rehearsal alert."""
    from app.alerts.schedule import deadline_key, rehearsal_key
    from app.alerts.schemas import AlertDeadline
    from app.alerts.store import IncludedCard, IncludedPost, record_alert

    deadline = (
        AlertDeadline(deadline_key(season, gameweek), deadline_at, False, season, gameweek)
        if gameweek is not None
        else AlertDeadline(rehearsal_key(deadline_at), deadline_at, True, None, None)
    )
    posts, stored = [], []
    for player, value in cards.items():
        anchor = value[2] if isinstance(value, tuple) else value
        ensure_tweet(engine, anchor, as_of)
        posts.append(IncludedPost(season, player, anchor, "new"))
        if isinstance(value, tuple):
            stored.append(IncludedCard(season, player, value[0], value[1], anchor))
    return record_alert(
        engine,
        key=key,
        deadline=deadline,
        kind=kind,  # type: ignore[arg-type]
        slot_minutes=120 if kind == "digest" else None,
        trigger_x_id=None,
        as_of=as_of,
        status=status,
        delivery_log_id=None,
        posts=posts,
        recorded_at=as_of,
        cards=stored,
    )
