from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlmodel import Session

from app.alerts.config import AlertConfig
from app.alerts.schemas import AlertDeadline
from app.alerts.service import alert_window_start
from app.alerts.store import post_origin_sets
from app.corroboration.rules import counted_account, label_claim
from app.corroboration.schemas import PostRef
from app.extraction.store import current_extractions
from app.tweets.classes import quoted_authors


@dataclass(frozen=True)
class AccountClaim:
    account: str
    player_fpl_id: int
    gameweek: int
    event_type: str
    x_id: int
    created_at: datetime


def claim_window_start(session: Session, deadline: AlertDeadline, config: AlertConfig) -> datetime:
    # one microsecond back: the window of a deadline starts after the gameweek before it, and
    # the deadline itself would select its own gameweek
    return alert_window_start(
        session, deadline.deadline_at - timedelta(microseconds=1), deadline, config
    )


def _quoted_events(session: Session, season: str, x_ids: list[int]) -> dict[int, dict[int, str]]:
    """Per quoting post, what the post it quotes says about each player."""
    if not x_ids:
        return {}
    quoted_ids = {
        row.x_id: row.quoted_x_id
        for row in session.execute(
            text(
                "SELECT x_id, quoted_x_id FROM tweet"
                " WHERE x_id = ANY(:ids) AND quoted_x_id IS NOT NULL"
            ),
            {"ids": x_ids},
        )
    }
    said: dict[int, dict[int, str]] = {}
    for row in current_extractions(session, x_ids=sorted(set(quoted_ids.values()))):
        events = said.setdefault(row.tweet_x_id, {})
        for event in row.events:
            if event.player_season == season and event.player_fpl_id is not None:
                events.setdefault(event.player_fpl_id, event.event_type)
    return {x_id: said.get(quoted_id, {}) for x_id, quoted_id in quoted_ids.items()}


def last_claims(
    session: Session, season: str, deadline: AlertDeadline, config: AlertConfig
) -> list[AccountClaim]:
    """The newest claim of each account per player in the alert window of the deadline, of any
    type: what alerts read, with the account corroboration counts."""
    assert deadline.gameweek is not None
    start = claim_window_start(session, deadline, config)
    rows = current_extractions(
        session,
        created_from=start,
        created_until=deadline.deadline_at,
        sources_only=True,
        fresh_lineups_only=True,
    )
    quoted = quoted_authors(session, [row.tweet_x_id for row in rows])
    quoted_events = _quoted_events(session, season, list(quoted))
    origins = post_origin_sets(session, [row.tweet_x_id for row in rows if row.is_repost])
    newest: dict[tuple[str, int], tuple[int, AccountClaim]] = {}
    for row in rows:
        post = PostRef(
            row.tweet_x_id,
            row.author_handle,
            row.reposted_author_handle,
            row.is_repost,
            row.created_at,
            row.text,
            quoted.get(row.tweet_x_id),
        )
        # X IDs grow with time: a repost says what its author said when the original was written
        said_at = min(origins.get(row.tweet_x_id, {row.tweet_x_id}))
        seen: set[int] = set()
        for event in row.events:
            if event.player_season != season or event.player_fpl_id is None:
                continue
            if event.player_fpl_id in seen:
                continue
            seen.add(event.player_fpl_id)
            quoted_type = quoted_events.get(row.tweet_x_id, {}).get(event.player_fpl_id)
            label = label_claim(quoted_type, event.event_type) if quoted_type else "supports"
            account = counted_account(post, label)
            claim = AccountClaim(
                account,
                event.player_fpl_id,
                deadline.gameweek,
                event.event_type,
                row.tweet_x_id,
                row.created_at,
            )
            key = (account, event.player_fpl_id)
            held = newest.get(key)
            if held is None or said_at > held[0]:
                newest[key] = (said_at, claim)
    return sorted(
        (claim for _, claim in newest.values()), key=lambda c: (c.account, c.player_fpl_id)
    )
