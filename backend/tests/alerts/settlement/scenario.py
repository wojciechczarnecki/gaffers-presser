from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.alerts.config import AlertConfig
from tests.alerts.helpers import seed_league
from tests.alerts.settlement.helpers import add_alert, add_gameweek, add_match, add_result
from tests.corroboration.helpers import add_claim, seed_reference
from tests.tweets.membership_helpers import set_members

D6 = datetime(2026, 10, 3, 10, 0, tzinfo=UTC)
CONFIG = AlertConfig((120, 30), 3, Decimal("15"), None)
SAKA, ISAK, JESUS, GABRIEL = 1, 2, 3, 4


def deadline_of(gameweek: int) -> datetime:
    return D6 - timedelta(days=7 * (6 - gameweek))


def at(hours_before_deadline: float) -> datetime:
    return D6 - timedelta(hours=hours_before_deadline)


def scenario(db, rested_in_gw5: tuple[int, ...] = ()) -> None:
    """Gameweeks 5 and 6 are settled; an alert was sent for GW6 only.

    GW6: Saka was claimed out (post 1) and carded out, but played; Isak was claimed and carded
    as a starter (post 2) and started; Jesus, a regular starter who did not start, was only
    called doubtful (post 5) and had no card; Gabriel has no result row. Everyone started GW3-GW5,
    except the players `rested_in_gw5`."""
    seed_reference(db)
    for gameweek in (3, 4, 5, 6):
        add_gameweek(db, gameweek, deadline_of(gameweek))
        add_match(db, 10 * gameweek, gameweek, deadline_of(gameweek) + timedelta(hours=5))
    set_members(db, ["alpha", "beta", "gamma"])
    for player in (SAKA, ISAK, JESUS, GABRIEL):
        for gameweek in (3, 4, 5):
            rested = gameweek == 5 and player in rested_in_gw5
            add_result(
                db, player, gameweek, 0 if rested else 1, {10 * gameweek: 0 if rested else 90}
            )
    add_result(db, SAKA, 6, 1, {60: 90})
    add_result(db, ISAK, 6, 1, {60: 90})
    add_result(db, JESUS, 6, 0, {60: 0})
    seed_league(db, 1, {10: ("Jan Kowalski", "Kowalski FC")}, {10: {5: [SAKA, ISAK, JESUS]}})
    add_claim(db, 1, SAKA, "out", created_at=at(30), author="alpha", mention="Saka")
    add_claim(db, 2, ISAK, "confirmed_starter", created_at=at(29), author="beta", mention="Isak")
    add_claim(db, 5, JESUS, "doubt", created_at=at(28), author="alpha", mention="Jesus")
    add_claim(db, 6, GABRIEL, "doubt", created_at=at(27), author="gamma", mention="Gabriel")
    add_alert(
        db,
        "a1",
        D6,
        6,
        at(5),
        {SAKA: ("out", "medium", 1), ISAK: ("confirmed_starter", "high", 2)},
    )
