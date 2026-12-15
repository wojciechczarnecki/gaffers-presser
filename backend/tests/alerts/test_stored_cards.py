from datetime import timedelta

from sqlalchemy import Engine
from sqlmodel import Session, select

from app.alerts.backfill import backfill_cards
from app.alerts.breaking import run_breaking
from app.alerts.cards import load_category_labels, parse_cards
from app.alerts.models import Alert, AlertCard
from app.alerts.service import card_rows, run_slot
from app.delivery.channels.base import ChannelRejectedError
from tests.alerts.helpers import alerts_runtime, corroboration, listed, player_ref, report
from tests.alerts.test_slots import DIGEST_KEY, NEWS_KEY, REAL, seed, setup
from tests.corroboration.helpers import ISAK, NOW, SAKA, SEASON, add_claim
from tests.delivery.fakes import FakeChannel, FixedClock

LABELS = load_category_labels()
IDS = {"Saka": SAKA, "Isak": ISAK}
NEWS_AT = NOW + timedelta(minutes=90)


def stored(db, key):
    with Session(db) as session:
        alert = session.exec(select(Alert).where(Alert.key == key)).one()
        rows = session.exec(select(AlertCard).where(AlertCard.alert_id == alert.id)).all()
        return {(row.player_fpl_id, row.event_type, row.grade, row.anchor_x_id) for row in rows}


def shown(text):
    return {
        (IDS[card.name], LABELS[card.label], card.grade, card.sources[0].x_id)
        for card in parse_cards(text)
    }


def test_a_digest_stores_the_cards_it_shows(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    add_claim(
        db, 2, ISAK, "doubt", created_at=NOW - timedelta(hours=3), author="a2", mention="Isak"
    )
    runtime, channel, clock = setup(db)

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"

    cards = stored(db, DIGEST_KEY)
    assert len(cards) == 2
    assert cards == shown(channel.calls[0].text)
    assert {(fpl_id, event) for fpl_id, event, _, _ in cards} == {
        (SAKA, "out"),
        (ISAK, "doubt"),
    }


def test_a_news_alert_stores_the_cards_it_shows(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    runtime, channel, clock = setup(db)
    run_slot(db, runtime, REAL, 0, clock)
    add_claim(db, 3, SAKA, "benched", created_at=NOW + timedelta(minutes=20), author="a3")
    clock.advance(timedelta(minutes=90))

    assert run_slot(db, runtime, REAL, 1, clock) == "sent"

    cards = stored(db, NEWS_KEY)
    assert cards and cards == shown(channel.calls[1].text)


def test_a_breaking_alert_stores_the_card_it_shows(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(minutes=60), author="a1")
    clock = FixedClock(NOW)
    channel = FakeChannel(["msg-1"])
    runtime = alerts_runtime(db, channel, clock)
    run_slot(db, runtime, REAL, 0, clock)
    clock.advance(timedelta(minutes=90))
    run_slot(db, runtime, REAL, 1, clock)
    channel.calls.clear()
    add_claim(
        db,
        2,
        SAKA,
        "out",
        created_at=NOW + timedelta(minutes=95),
        author="late2",
        finished=int(timedelta(minutes=97).total_seconds()),
    )
    clock.advance(timedelta(minutes=8))

    assert run_breaking(db, runtime, REAL, NEWS_AT, clock) == 1

    cards = stored(db, "alert:2026/27:gw6:breaking:2")
    assert cards == shown(channel.calls[0].text)
    assert [anchor for _, _, _, anchor in cards] == [2]


def test_a_failed_delivery_stores_its_cards_too(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    runtime, _, clock = setup(db, channel=FakeChannel([ChannelRejectedError("rejected", 422)]))

    assert run_slot(db, runtime, REAL, 0, clock) == "failed"

    assert len(stored(db, DIGEST_KEY)) == 1


def test_a_skipped_slot_and_an_empty_digest_store_no_cards(db):
    seed(db)
    runtime, _, clock = setup(db)
    assert run_slot(db, runtime, REAL, 0, clock) == "sent"
    clock.advance(timedelta(minutes=90))
    assert run_slot(db, runtime, REAL, 1, clock) == "skipped"

    assert stored(db, DIGEST_KEY) == set()
    assert stored(db, NEWS_KEY) == set()


def test_a_report_with_no_anchor_or_no_group_stores_no_card():
    player = player_ref(1, "Saka")
    value = corroboration(player)
    no_anchor = report(listed(player), type(value)(**{**value.__dict__, "anchor": None}))
    no_group = report(listed(player), corroboration(player, event_type="mystery"))

    assert card_rows([no_anchor, no_group]) == []


def test_a_card_row_carries_the_anchor_and_the_grade():
    player = player_ref(1, "Saka")
    value = corroboration(player, anchor_x_id=77, event_type="benched", level="low")

    (row,) = card_rows([report(listed(player), value)])

    assert (row.player_season, row.player_fpl_id) == (SEASON, 1)
    assert (row.event_type, row.grade, row.anchor_x_id) == ("benched", "low", 77)


def forget_alert(db: Engine, key: str) -> None:
    with db.begin() as conn:
        alert = "(SELECT id FROM alert WHERE key = %(key)s)"
        for table in ("alert_card", "alert_post"):
            conn.exec_driver_sql(f"DELETE FROM {table} WHERE alert_id = {alert}", {"key": key})
        conn.exec_driver_sql("DELETE FROM alert WHERE key = %(key)s", {"key": key})


def test_a_retry_after_a_lost_record_leaves_the_cards_to_the_backfill(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    runtime, channel, clock = setup(db)
    run_slot(db, runtime, REAL, 0, clock)
    sent = stored(db, DIGEST_KEY)
    forget_alert(db, DIGEST_KEY)
    # the retry builds a draft with another category, which nobody was sent
    add_claim(db, 2, SAKA, "benched", created_at=NOW + timedelta(minutes=1), author="a1")
    clock.advance(timedelta(minutes=5))

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"

    assert len(channel.calls) == 1
    assert stored(db, DIGEST_KEY) == set()
    assert backfill_cards(db).added == 1
    assert stored(db, DIGEST_KEY) == sent == shown(channel.calls[0].text)


def test_a_breaking_retry_after_a_lost_record_stores_no_cards(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(minutes=60), author="a1")
    runtime, channel, clock = setup(db)
    run_slot(db, runtime, REAL, 0, clock)
    clock.advance(timedelta(minutes=90))
    run_slot(db, runtime, REAL, 1, clock)
    add_claim(
        db,
        2,
        SAKA,
        "out",
        created_at=NOW + timedelta(minutes=95),
        author="late2",
        finished=int(timedelta(minutes=97).total_seconds()),
    )
    clock.advance(timedelta(minutes=8))
    key = "alert:2026/27:gw6:breaking:2"
    assert run_breaking(db, runtime, REAL, NEWS_AT, clock) == 1
    sent = stored(db, key)
    calls = len(channel.calls)
    forget_alert(db, key)

    assert run_breaking(db, runtime, REAL, NEWS_AT, clock) == 1

    assert len(channel.calls) == calls
    assert stored(db, key) == set()
    assert backfill_cards(db).added == 1
    assert stored(db, key) == sent
