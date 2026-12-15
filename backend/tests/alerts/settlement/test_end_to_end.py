from datetime import timedelta

from sqlmodel import Session, select
from typer.testing import CliRunner

from app.alerts.cli import AlertsCliDeps, app
from app.alerts.models import AlertCard
from app.alerts.service import run_slot
from app.corroboration.runtime import sql_only_runtime
from tests.alerts.helpers import alerts_runtime, seed_league
from tests.alerts.settlement.helpers import add_gameweek, add_match, add_result
from tests.alerts.test_cli import CONFIG
from tests.alerts.test_slots import DEADLINE_AT, PREVIOUS, REAL
from tests.corroboration.helpers import ISAK, NOW, SAKA, add_claim, seed_reference
from tests.delivery.fakes import FakeChannel, FixedClock

JESUS = 3


def stored_cards(db):
    with Session(db) as session:
        rows = session.exec(select(AlertCard)).all()
    return {(r.player_fpl_id, r.event_type, r.grade, r.anchor_x_id) for r in rows}


def invoke(db, *args):
    deps = AlertsCliDeps(
        engine=db,
        config=CONFIG,
        clock=FixedClock(NOW),
        make_runtime=lambda: sql_only_runtime("test"),
        league_ids_raw="1",
    )
    return CliRunner().invoke(app, list(args), obj=deps)


def test_a_sent_digest_is_backfilled_and_settled(db):
    seed_reference(db, {5: PREVIOUS, 6: DEADLINE_AT})
    for gameweek in (3, 4):
        add_gameweek(db, gameweek, PREVIOUS - timedelta(days=7 * (5 - gameweek)))
    seed_league(db, 1, {10: ("Jan Kowalski", "Kowalski FC")}, {10: {5: [SAKA, ISAK, JESUS]}})
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="author1")
    add_claim(
        db, 2, ISAK, "out", created_at=NOW - timedelta(hours=3), author="author2", mention="Isak"
    )
    add_claim(
        db,
        3,
        JESUS,
        "doubt",
        created_at=NOW - timedelta(hours=2),
        author="author3",
        mention="Jesus",
        for_next_pl_match=False,
    )
    clock = FixedClock(NOW)
    channel = FakeChannel(["msg-1"])
    runtime = alerts_runtime(db, channel, clock)
    assert run_slot(db, runtime, REAL, 0, clock) == "sent"
    sent = stored_cards(db)
    assert {player for player, *_ in sent} == {SAKA, ISAK}

    with db.begin() as conn:
        conn.exec_driver_sql("DELETE FROM alert_card")
    backfill = invoke(db, "backfill-cards")
    assert backfill.exit_code == 0, backfill.output
    assert "Cards added: 2" in backfill.output
    assert stored_cards(db) == sent

    for gameweek, kickoff in (
        (3, PREVIOUS - timedelta(days=14)),
        (4, PREVIOUS - timedelta(days=7)),
    ):
        add_match(db, 10 * gameweek, gameweek, kickoff)
    add_match(db, 50, 5, PREVIOUS + timedelta(days=1))
    add_match(db, 60, 6, DEADLINE_AT + timedelta(hours=5))
    for player in (SAKA, ISAK, JESUS):
        for gameweek in (3, 4, 5):
            add_result(db, player, gameweek, 1, {10 * gameweek: 90})
    add_result(db, SAKA, 6, 1, {60: 90})
    add_result(db, ISAK, 6, 0, {60: 0})
    add_result(db, JESUS, 6, 0, {60: 0})

    report = invoke(db, "settle", "--gameweeks", "6", "--details")

    assert report.exit_code == 0, report.output
    output = report.output
    cards_row = next(line for line in output.splitlines() if line.startswith("all cards"))
    assert "1/2 50%" in cards_row
    wrong = next(line for line in output.splitlines() if "GW6 Saka: card out" in line)
    assert "status/1" in wrong
    missed = next(line for line in output.splitlines() if "GW6 Jesus: missed leak" in line)
    assert missed
    assert "doubt, dropped: https://x.com/author3/status/3" in output
