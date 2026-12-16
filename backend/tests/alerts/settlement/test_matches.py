from datetime import UTC, datetime, timedelta

import pytest
from sqlmodel import Session

from app.alerts.settlement.matches import load_season_results, settled_gameweeks
from tests.alerts.settlement.helpers import add_gameweek, add_match, add_result
from tests.corroboration.helpers import ISAK, SAKA, SEASON, seed_reference

DEADLINE = datetime(2026, 10, 3, 10, 0, tzinfo=UTC)
FIRST = DEADLINE + timedelta(hours=5)
SECOND = DEADLINE + timedelta(days=1)


def results(db):
    with Session(db) as session:
        return load_season_results(session, SEASON)


def test_the_first_match_after_the_deadline_is_settled(db):
    seed_reference(db)
    add_gameweek(db, 6, DEADLINE)
    add_match(db, 1, 6, DEADLINE - timedelta(hours=1))
    add_match(db, 2, 6, SECOND)
    add_match(db, 3, 6, FIRST)
    add_result(db, SAKA, 6, 1, {1: 0, 2: 0, 3: 90})

    settled = results(db).settle_match(SAKA, 6, DEADLINE)

    assert settled.reason is None
    assert (settled.match.fixture_id, settled.match.kickoff_at) == (3, FIRST)
    assert (settled.match.minutes, settled.match.started) == (90, True)


@pytest.mark.parametrize(
    ("starts", "minutes", "started"),
    [
        pytest.param(0, (0, 0), False, id="starts 0 and no minutes"),
        pytest.param(0, (30, 0), False, id="starts 0 and a substitute"),
        pytest.param(2, (90, 90), True, id="started both"),
        pytest.param(1, (0, 90), False, id="no minutes in the first match"),
        pytest.param(1, (90, 0), True, id="minutes only in the first match"),
        pytest.param(1, (45, 45), None, id="minutes in both and one start"),
        pytest.param(1, (20, 70), None, id="a substitute then a start, or a start then a sub"),
    ],
)
def test_double_gameweek_start(db, starts, minutes, started):
    seed_reference(db)
    add_gameweek(db, 6, DEADLINE)
    add_match(db, 1, 6, FIRST)
    add_match(db, 2, 6, SECOND)
    add_result(db, SAKA, 6, starts, {1: minutes[0], 2: minutes[1]})

    settled = results(db).settle_match(SAKA, 6, DEADLINE)

    assert settled.match.fixture_id == 1
    assert settled.match.minutes == minutes[0]
    assert settled.match.started is started


def test_unsettled_reasons(db):
    seed_reference(db)
    add_gameweek(db, 6, DEADLINE)
    add_match(db, 1, 6, FIRST)
    add_result(db, SAKA, 6, 1, {1: 90})
    add_result(db, ISAK, 6, 0, {})

    loaded = results(db)

    assert loaded.settle_match(ISAK, 6, DEADLINE).reason == "no_match"
    assert loaded.settle_match(3, 6, DEADLINE).reason == "no_result"
    assert loaded.settle_match(SAKA, 7, DEADLINE).reason == "no_result"
    assert loaded.settle_match(SAKA, 6, FIRST).reason == "no_match"


def test_a_match_with_no_kickoff_is_not_a_match(db):
    seed_reference(db)
    add_gameweek(db, 6, DEADLINE)
    add_match(db, 1, 6, None)
    add_result(db, SAKA, 6, 0, {1: 0})

    assert results(db).settle_match(SAKA, 6, DEADLINE).reason == "no_match"


def test_matches_before_a_moment_come_newest_first_and_a_transfer_keeps_the_past(db):
    seed_reference(db)
    for gameweek in (4, 5, 6):
        add_gameweek(db, gameweek, DEADLINE - timedelta(days=(6 - gameweek) * 7))
    add_match(db, 1, 4, DEADLINE - timedelta(days=14), home=2, away=3)
    add_match(db, 2, 5, DEADLINE - timedelta(days=7), home=2, away=3)
    add_match(db, 3, 6, FIRST, home=1, away=2)
    add_result(db, SAKA, 4, 1, {1: 90})
    add_result(db, SAKA, 5, 0, {2: 20})
    add_result(db, SAKA, 6, 1, {3: 90})

    before = results(db).matches_before(SAKA, DEADLINE)

    assert [(m.fixture_id, m.minutes, m.started) for m in before] == [
        (2, 20, False),
        (1, 90, True),
    ]


def test_a_match_is_not_before_its_own_kickoff(db):
    seed_reference(db)
    add_gameweek(db, 5, DEADLINE - timedelta(days=7))
    add_gameweek(db, 6, DEADLINE)
    add_match(db, 1, 5, DEADLINE - timedelta(days=6))
    add_match(db, 2, 6, FIRST)
    add_result(db, SAKA, 5, 0, {1: 0})
    add_result(db, SAKA, 6, 1, {2: 90})

    assert [m.fixture_id for m in results(db).matches_before(SAKA, FIRST)] == [1]


def test_a_gameweek_with_no_result_rows_gives_unknown_matches_of_the_current_club(db):
    seed_reference(db)
    for gameweek in (4, 5, 6):
        add_gameweek(db, gameweek, DEADLINE - timedelta(days=(6 - gameweek) * 7))
    add_match(db, 1, 4, DEADLINE - timedelta(days=14))
    add_match(db, 2, 5, DEADLINE - timedelta(days=7))
    add_match(db, 3, 5, DEADLINE - timedelta(days=7), home=3, away=4)
    add_result(db, SAKA, 4, 1, {1: 90})

    before = results(db).matches_before(SAKA, DEADLINE)

    assert [(m.fixture_id, m.gameweek, m.minutes, m.started) for m in before] == [
        (2, 5, None, None),
        (1, 4, 90, True),
    ]


def test_a_player_with_no_row_in_a_gameweek_that_has_rows_gets_no_match(db):
    seed_reference(db)
    add_gameweek(db, 5, DEADLINE - timedelta(days=7))
    add_match(db, 2, 5, DEADLINE - timedelta(days=7))
    add_result(db, ISAK, 5, 1, {2: 90})

    assert results(db).matches_before(SAKA, DEADLINE) == []


def test_settled_gameweeks(db):
    seed_reference(db)
    add_gameweek(db, 1, DEADLINE - timedelta(days=35))
    add_gameweek(db, 2, DEADLINE - timedelta(days=28), finished=False, data_checked=False)
    add_gameweek(db, 3, DEADLINE - timedelta(days=21), data_checked=False)
    add_gameweek(db, 4, DEADLINE - timedelta(days=14))
    add_gameweek(db, 5, DEADLINE - timedelta(days=7))
    add_gameweek(db, 1, DEADLINE - timedelta(days=400), season="2025/26")
    for gameweek in (1, 2, 3, 5):
        add_match(db, gameweek, gameweek, DEADLINE - timedelta(days=(6 - gameweek) * 7))
        add_result(db, SAKA, gameweek, 1, {gameweek: 90})

    with Session(db) as session:
        settled = settled_gameweeks(session)

    assert [(g.gameweek, g.deadline.key) for g in settled] == [
        (1, f"{SEASON}:gw1"),
        (5, f"{SEASON}:gw5"),
    ]
    assert settled[1].deadline.deadline_at == DEADLINE - timedelta(days=7)
