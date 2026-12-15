from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlmodel import Session

from app.alerts.config import AlertConfig
from app.alerts.schemas import AlertDeadline
from app.alerts.service import alert_window_start
from app.corroboration.rules import counted_account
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
    newest: dict[tuple[str, int], AccountClaim] = {}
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
        account = counted_account(post, "supports")
        seen: set[int] = set()
        for event in row.events:
            if event.player_season != season or event.player_fpl_id is None:
                continue
            if event.player_fpl_id in seen:
                continue
            seen.add(event.player_fpl_id)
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
            if held is None or (claim.created_at, claim.x_id) > (held.created_at, held.x_id):
                newest[key] = claim
    return sorted(newest.values(), key=lambda c: (c.account, c.player_fpl_id))
