from datetime import UTC, datetime

import pytest

from app.alerts.settlement.matches import PlayerMatch
from app.alerts.settlement.scoring import (
    Descriptive,
    Score,
    naive_verdict,
    verdict,
    wilson,
)

KICKOFF = datetime(2026, 10, 3, 15, 0, tzinfo=UTC)


def match(minutes, started, fixture_id=1):
    return PlayerMatch(fixture_id, 6, KICKOFF, minutes, started)


@pytest.mark.parametrize(
    ("event_type", "played", "expected"),
    [
        ("out", match(0, False), True),
        ("out", match(0, None), True),
        ("out", match(25, False), False),
        ("out", match(90, True), False),
        ("out", match(60, None), False),
        ("benched", match(0, False), True),
        ("benched", match(30, False), True),
        ("benched", match(90, True), False),
        ("benched", match(60, None), None),
        ("confirmed_starter", match(90, True), True),
        ("confirmed_starter", match(0, False), False),
        ("confirmed_starter", match(25, False), False),
        ("confirmed_starter", match(60, None), None),
    ],
)
def test_verdict(event_type, played, expected):
    assert verdict(event_type, played) is expected


@pytest.mark.parametrize("event_type", ["doubt", "available"])
def test_descriptive_types_never_enter_a_score(event_type):
    with pytest.raises(ValueError):
        verdict(event_type, match(90, True))
    with pytest.raises(ValueError):
        Score().add(event_type, match(90, True), None, 1, 6)


def test_descriptive_counts_the_share_that_started_and_played():
    described = Descriptive()
    described.add(match(90, True))
    described.add(match(20, False))
    described.add(match(0, False))
    described.add(match(60, None))

    assert (described.settled, described.start_known) == (4, 3)
    assert (described.started, described.played) == (1, 3)


def test_wilson_interval():
    low, high = wilson(16, 20)
    assert (round(low * 100), round(high * 100)) == (58, 92)
    low, high = wilson(3, 3)
    assert (round(low * 100), round(high * 100)) == (44, 100)
    assert wilson(0, 5)[0] == pytest.approx(0, abs=1e-9)
    assert wilson(0, 0) == (0.0, 1.0)


@pytest.mark.parametrize(
    ("event_type", "previous", "current", "expected"),
    [
        ("out", match(0, False), match(0, False), True),
        ("out", match(0, False), match(30, False), False),
        ("out", match(90, True), match(10, False), True),
        ("out", match(None, None), match(0, False), None),
        ("benched", match(10, False), match(0, False), True),
        ("benched", match(90, True), match(10, False), False),
        ("confirmed_starter", match(90, True), match(90, True), True),
        ("confirmed_starter", match(10, False), match(90, True), False),
        ("confirmed_starter", match(None, None), match(90, True), None),
        ("confirmed_starter", None, match(90, True), None),
        ("out", None, match(0, False), None),
    ],
)
def test_naive_rule(event_type, previous, current, expected):
    assert naive_verdict(event_type, previous, current) is expected


def test_a_score_counts_right_wrong_posts_gameweeks_and_the_naive_rule():
    score = Score()
    score.add("out", match(0, False), match(0, False), 100, 6)
    score.add("benched", match(90, True), match(90, True), 101, 6)
    score.add("confirmed_starter", match(90, True), None, 102, 7)
    score.add("benched", match(60, None), match(90, True), 103, 7)

    assert (score.right, score.total) == (2, 3)
    assert (score.naive_right, score.naive_total, score.naive_missing) == (2, 2, 1)
    assert (score.posts, score.gameweeks) == (3, 2)
    assert score.unsettled == 1
