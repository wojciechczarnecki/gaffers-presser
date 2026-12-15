from datetime import UTC, datetime, timedelta

from sqlmodel import Session

from app.alerts.settlement.cards import last_cards
from tests.alerts.settlement.helpers import add_alert
from tests.corroboration.helpers import ISAK, SAKA, SEASON, seed_reference

D6 = datetime(2026, 10, 3, 10, 0, tzinfo=UTC)
D7 = D6 + timedelta(days=7)


def at(hours: float) -> datetime:
    return D6 - timedelta(hours=hours)


def result(db, gameweeks=(6,)):
    with Session(db) as session:
        return last_cards(session, SEASON, list(gameweeks))


def test_the_last_sent_card_counts(db):
    seed_reference(db)
    add_alert(db, "a1", D6, 6, at(30), {SAKA: ("out", "low", 1)})
    add_alert(db, "a2", D6, 6, at(20), {SAKA: ("doubt", "medium", 2)}, kind="news")
    add_alert(db, "a3", D6, 6, at(10), {SAKA: ("confirmed_starter", "high", 3)}, kind="breaking")
    add_alert(db, "a4", D6, 6, at(5), {SAKA: ("out", "high", 4)}, status="failed")
    add_alert(db, "a5", D6, 6, at(4), {SAKA: ("out", "high", 5)}, status="skipped")
    add_alert(db, "a6", D6, None, at(3), {SAKA: ("out", "high", 6)})
    add_alert(db, "a7", D6, 6, at(25), {ISAK: ("benched", "medium", 7)})

    found = result(db)

    by_player = {c.player_fpl_id: c for c in found.cards}
    assert (by_player[SAKA].event_type, by_player[SAKA].grade, by_player[SAKA].anchor_x_id) == (
        "confirmed_starter",
        "high",
        3,
    )
    assert by_player[ISAK].event_type == "benched" and by_player[ISAK].gameweek == 6
    assert found.not_stored == []


def test_a_card_that_is_not_stored(db):
    seed_reference(db)
    add_alert(db, "a1", D6, 6, at(30), {SAKA: ("out", "low", 1), ISAK: ("out", "low", 2)})
    add_alert(db, "a2", D6, 6, at(20), {SAKA: 3}, kind="news")

    found = result(db)

    assert [(c.player_fpl_id, c.event_type) for c in found.cards] == [(ISAK, "out")]
    assert [(n.player_fpl_id, n.gameweek) for n in found.not_stored] == [(SAKA, 6)]
    assert found.pairs_without_card == 1


def test_pairs_without_a_card_count_across_alerts_and_gameweeks_of_the_report(db):
    seed_reference(db)
    add_alert(db, "a1", D6, 6, at(30), {SAKA: 1, ISAK: 2})
    add_alert(db, "a2", D6, 6, at(20), {SAKA: 3}, kind="news")
    add_alert(db, "a3", D7, 7, D7 - timedelta(hours=3), {SAKA: 4})
    add_alert(db, "a4", D6, 6, at(10), {ISAK: 5}, status="failed")

    assert result(db, (6,)).pairs_without_card == 3
    assert result(db, (6, 7)).pairs_without_card == 4
    assert result(db, (7,)).pairs_without_card == 1
