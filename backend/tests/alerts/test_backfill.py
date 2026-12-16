from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session
from typer.testing import CliRunner

from app.alerts.backfill import backfill_cards
from app.alerts.cli import AlertsCliDeps, app
from app.alerts.store import IncludedCard, IncludedPost, record_alert
from app.corroboration.runtime import sql_only_runtime
from app.fpl.models.reference import Player
from tests.alerts.helpers import SEASON, deadline
from tests.alerts.test_cards import (
    LAYOUT_2026_10_07,
    LAYOUT_2026_10_31,
    LAYOUT_2026_11_01,
    LAYOUT_2026_12_11,
)
from tests.alerts.test_cli import CONFIG
from tests.corroboration.helpers import ISAK, NOW, SAKA, seed_reference
from tests.delivery.fakes import FixedClock
from tests.retrieval.helpers import add_tweet

ISAK_ID, GAKPO, KANE, ISAK_TWIN = ISAK, 5, 6, 7
AT = datetime(2026, 10, 9, 18, 0, tzinfo=UTC)
X_IDS = (10, 11, 20, 30, 31, 40, 41, 42, 50, 60, 70, 71)


def seed(db):
    seed_reference(db)
    with Session(db) as session, session.begin():
        for fpl_id, name in ((GAKPO, "Gakpo"), (KANE, "Kane"), (ISAK_TWIN, "Isak")):
            session.add(
                Player(
                    season=SEASON,
                    fpl_id=fpl_id,
                    web_name=name,
                    first_name="First",
                    second_name=f"Second{fpl_id}",
                    team_fpl_id=1,
                    position=3,
                )
            )
    for x_id in X_IDS:
        add_tweet(db, x_id, text=f"post {x_id}", created_at=AT - timedelta(hours=3))


def sent_alert(db, key, body, rows, status="sent", with_email=True, gameweek=6, cards=()):
    log_id = None
    if with_email:
        with Session(db) as session, session.begin():
            log_id = session.execute(
                text(
                    "INSERT INTO delivery_log (idempotency_key, kind, channel, title, text_body,"
                    " status, attempts, requested_at) VALUES (:key, 'alert', 'test', 't', :body,"
                    " 'sent', 1, :at) RETURNING id"
                ),
                {"key": key, "body": body, "at": AT},
            ).scalar_one()
    return record_alert(
        db,
        key=key,
        deadline=deadline(gameweek=gameweek),
        kind="digest",
        slot_minutes=120,
        trigger_x_id=None,
        as_of=AT,
        status=status,
        delivery_log_id=log_id,
        posts=[IncludedPost(SEASON, p, x, "new") for p, x in rows],
        recorded_at=AT,
        cards=cards,
    )


def cards(db, alert_id=None):
    with Session(db) as session:
        rows = session.execute(
            text(
                "SELECT alert_id, player_fpl_id, event_type, grade, anchor_x_id FROM alert_card"
                " ORDER BY alert_id, player_fpl_id"
            )
        ).all()
    return [tuple(r)[1:] for r in rows if alert_id in (None, r.alert_id)]


LAYOUTS = [
    pytest.param(
        LAYOUT_2026_10_07,
        [(ISAK_ID, 10), (ISAK_ID, 11), (GAKPO, 20)],
        [(ISAK_ID, "out", "high", 10), (GAKPO, "benched", "low", 20)],
        id="2026-10-07",
    ),
    pytest.param(
        LAYOUT_2026_10_31,
        [(KANE, 30), (KANE, 31)],
        [(KANE, "available", "medium", 30)],
        id="2026-10-31",
    ),
    pytest.param(
        LAYOUT_2026_11_01,
        [(ISAK_ID, 40), (ISAK_ID, 41), (GAKPO, 50)],
        [(ISAK_ID, "out", "medium", 41), (GAKPO, "doubt", "low", 50)],
        id="2026-11-01",
    ),
    pytest.param(
        LAYOUT_2026_12_11,
        [(ISAK_ID, 60), (GAKPO, 70), (GAKPO, 71)],
        [(ISAK_ID, "doubt", "high", 60), (GAKPO, "benched", "medium", 70)],
        id="2026-12-11",
    ),
]


@pytest.mark.parametrize(("body", "rows", "expected"), LAYOUTS)
def test_an_alert_of_each_layout_gives_its_cards(db, body, rows, expected):
    seed(db)
    sent_alert(db, "k1", body, rows)

    result = backfill_cards(db)

    assert sorted(cards(db)) == sorted(expected)
    assert (result.added, result.existing, sum(result.skipped.values())) == (len(expected), 0, 0)


def test_a_second_run_adds_nothing_and_counts_the_stored_cards(db):
    seed(db)
    sent_alert(db, "k1", LAYOUT_2026_11_01, LAYOUTS[2].values[1])
    first = backfill_cards(db)

    second = backfill_cards(db)

    assert (first.added, second.added, second.existing) == (2, 0, 2)
    assert len(cards(db)) == 2


def test_a_card_stored_at_send_time_is_never_changed(db):
    seed(db)
    # the e-mail says "out", medium
    stored = [IncludedCard(SEASON, ISAK_ID, "benched", "low", 41)]
    sent_alert(db, "k1", LAYOUT_2026_11_01, [(ISAK_ID, 41)], cards=stored)

    result = backfill_cards(db)

    assert cards(db) == [(ISAK_ID, "benched", "low", 41)]
    assert (result.added, result.existing) == (0, 1)


def test_no_email_is_skipped_with_its_reason(db):
    seed(db)
    sent_alert(db, "k1", "", [(ISAK_ID, 10)], with_email=False)

    result = backfill_cards(db)

    assert dict(result.skipped) == {"no_email": 1} and cards(db) == []


def test_a_player_with_no_card_in_the_text_is_skipped(db):
    seed(db)
    sent_alert(db, "k1", LAYOUT_2026_10_31, [(KANE, 30), (SAKA, 20)])

    result = backfill_cards(db)

    assert dict(result.skipped) == {"no_card_in_text": 1}
    assert cards(db) == [(KANE, "available", "medium", 30)]


def test_a_card_whose_anchor_is_not_the_players_post_is_skipped(db):
    seed(db)
    sent_alert(db, "k1", LAYOUT_2026_10_31, [(KANE, 31)])

    result = backfill_cards(db)

    assert dict(result.skipped) == {"no_card_in_text": 1} and cards(db) == []


def test_two_namesakes_sharing_the_anchor_post_are_ambiguous(db):
    seed(db)
    sent_alert(db, "k1", LAYOUT_2026_11_01, [(ISAK_ID, 41), (ISAK_TWIN, 41), (GAKPO, 50)])

    result = backfill_cards(db)

    assert dict(result.skipped) == {"ambiguous": 2}
    assert cards(db) == [(GAKPO, "doubt", "low", 50)]


def test_two_namesakes_with_their_own_anchors_each_get_their_card(db):
    seed(db)
    body = f"{LAYOUT_2026_11_01}\n\n{LAYOUT_2026_12_11}"
    sent_alert(db, "k1", body, [(ISAK_ID, 41), (ISAK_TWIN, 60)])

    result = backfill_cards(db)

    assert (result.added, dict(result.skipped)) == (2, {})
    assert cards(db) == [(ISAK_ID, "out", "medium", 41), (ISAK_TWIN, "doubt", "high", 60)]


def test_a_namesake_with_no_card_of_his_own_does_not_take_the_others(db):
    seed(db)
    sent_alert(db, "k1", LAYOUT_2026_11_01, [(ISAK_ID, 41), (ISAK_TWIN, 60)])

    result = backfill_cards(db)

    assert result.added == 1 and dict(result.skipped) == {"no_card_in_text": 1}
    assert cards(db) == [(ISAK_ID, "out", "medium", 41)]


def test_two_cards_in_one_text_that_fit_one_player_are_ambiguous(db):
    seed(db)
    body = f"{LAYOUT_2026_11_01}\n\n{LAYOUT_2026_12_11}"
    sent_alert(db, "k1", body, [(ISAK_ID, 41), (ISAK_ID, 60)])

    result = backfill_cards(db)

    assert (result.added, dict(result.skipped)) == (0, {"ambiguous": 1})
    assert cards(db) == []


def test_an_unknown_label_is_skipped(db):
    seed(db)
    body = LAYOUT_2026_10_31.replace("Gotowy do gry", "Nieznana kategoria")
    sent_alert(db, "k1", body, [(KANE, 30)])

    result = backfill_cards(db)

    assert dict(result.skipped) == {"unknown_category": 1} and cards(db) == []


def test_failed_and_skipped_alerts_are_left_alone(db):
    seed(db)
    sent_alert(db, "k1", LAYOUT_2026_10_31, [(KANE, 30)], status="failed")
    sent_alert(db, "k2", LAYOUT_2026_10_31, [(KANE, 30)], status="skipped")

    result = backfill_cards(db)

    assert (result.added, result.existing, sum(result.skipped.values())) == (0, 0, 0)
    assert cards(db) == []


def invoke(db):
    deps = AlertsCliDeps(
        engine=db,
        config=CONFIG,
        clock=FixedClock(NOW),
        make_runtime=lambda: sql_only_runtime("test"),
    )
    return CliRunner().invoke(app, ["backfill-cards"], obj=deps)


def test_the_command_prints_added_stored_and_skipped_by_reason(db):
    seed(db)
    sent_alert(db, "k1", LAYOUT_2026_11_01, [(ISAK_ID, 41), (GAKPO, 50)])
    sent_alert(db, "k2", "", [(KANE, 30)], with_email=False)

    first = invoke(db)
    second = invoke(db)

    assert first.exit_code == 0
    assert "Cards added: 2" in first.stdout
    assert "Cards already stored: 0" in first.stdout
    assert "Cards skipped: 1" in first.stdout and "no_email: 1" in first.stdout
    assert "Cards added: 0" in second.stdout and "Cards already stored: 2" in second.stdout
