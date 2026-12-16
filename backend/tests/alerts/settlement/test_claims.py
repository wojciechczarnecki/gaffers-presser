from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlmodel import Session

from app.alerts.config import AlertConfig
from app.alerts.schemas import AlertDeadline
from app.alerts.settlement.claims import claim_window_start, last_claims
from tests.alerts.settlement.helpers import add_gameweek, add_match
from tests.corroboration.helpers import ISAK, SAKA, SEASON, add_claim, seed_reference
from tests.retrieval.helpers import add_tweet
from tests.tweets.membership_helpers import set_members

D5 = datetime(2026, 9, 26, 10, 0, tzinfo=UTC)
D6 = datetime(2026, 10, 3, 10, 0, tzinfo=UTC)
DEADLINE = AlertDeadline(f"{SEASON}:gw6", D6, False, SEASON, 6)
CONFIG = AlertConfig((120, 30), 3, Decimal("15"), None)
LAST_MATCH_OF_GW5 = D5 + timedelta(days=1)
WINDOW_START = LAST_MATCH_OF_GW5 + timedelta(hours=2)
MEMBERS = ["alpha", "beta", "gamma", "origin", "aggregator", "quoter"]


def world(db, members=MEMBERS):
    seed_reference(db)
    add_gameweek(db, 5, D5)
    add_gameweek(db, 6, D6)
    add_match(db, 50, 5, LAST_MATCH_OF_GW5)
    add_match(db, 60, 6, D6 + timedelta(hours=5))
    set_members(db, members)


def claims(db):
    with Session(db) as session:
        return last_claims(session, SEASON, DEADLINE, CONFIG)


def at(hours_before_deadline: float) -> datetime:
    return D6 - timedelta(hours=hours_before_deadline)


def test_the_window_of_a_past_deadline_starts_after_the_previous_gameweeks_last_match(db):
    world(db)

    with Session(db) as session:
        assert claim_window_start(session, DEADLINE, CONFIG) == WINDOW_START


def test_a_deadline_with_no_previous_match_reaches_back_at_most_the_lookback(db):
    world(db)
    first = AlertDeadline(f"{SEASON}:gw5", D5, False, SEASON, 5)

    with Session(db) as session:
        assert claim_window_start(session, first, CONFIG) == D5 - CONFIG.max_lookback


def test_claims_are_those_alerts_read(db):
    world(db)
    add_claim(db, 1, SAKA, "out", created_at=at(30), author="alpha")
    add_claim(db, 2, SAKA, "out", created_at=at(30), author="stranger")
    add_claim(db, 3, ISAK, "confirmed_starter", "confirmed", created_at=at(100), author="beta")
    add_claim(db, 4, ISAK, "benched", created_at=at(30), author="beta", for_next_pl_match=False)
    add_claim(db, 5, None, "out", created_at=at(30), author="gamma")
    add_claim(db, 6, SAKA, "out", created_at=WINDOW_START - timedelta(hours=1), author="gamma")
    add_claim(db, 7, SAKA, "out", created_at=D6, author="gamma")
    add_claim(
        db, 8, ISAK, "out", created_at=D6 - timedelta(minutes=1), author="gamma", mention="Isak"
    )

    found = claims(db)

    assert sorted((c.account, c.player_fpl_id, c.event_type, c.x_id) for c in found) == [
        ("alpha", SAKA, "out", 1),
        ("gamma", ISAK, "out", 8),
    ]
    assert {c.gameweek for c in found} == {6}


def test_a_repost_counts_for_its_author_and_a_quote_for_the_quoted_account(db):
    world(db)
    add_claim(
        db,
        1,
        SAKA,
        "out",
        created_at=at(30),
        author="aggregator",
        is_repost=True,
        reposted_author_handle="Origin",
    )
    add_tweet(db, 90, text="the quoted post", created_at=at(40), author="Quoted")
    add_claim(db, 2, ISAK, "benched", created_at=at(30), author="quoter", quoted_x_id=90)

    found = claims(db)

    assert sorted((c.account, c.player_fpl_id) for c in found) == [
        ("origin", SAKA),
        ("quoted", ISAK),
    ]


def test_the_last_word_counts(db):
    world(db)
    add_claim(db, 1, SAKA, "out", created_at=at(40), author="alpha")
    add_claim(db, 2, SAKA, "confirmed_starter", created_at=at(20), author="alpha")
    add_claim(db, 3, ISAK, "out", created_at=at(40), author="alpha", mention="Isak")
    add_claim(db, 4, ISAK, "doubt", created_at=at(20), author="alpha", mention="Isak")
    add_claim(db, 5, SAKA, "out", created_at=at(30), author="beta")

    found = {(c.account, c.player_fpl_id): c for c in claims(db)}

    assert found[("alpha", SAKA)].event_type == "confirmed_starter"
    assert found[("alpha", SAKA)].x_id == 2
    assert found[("alpha", ISAK)].event_type == "doubt"
    assert found[("beta", SAKA)].event_type == "out"
    assert len(found) == 3


def test_a_quote_that_contradicts_the_quoted_post_counts_for_the_quoter(db):
    world(db)
    add_claim(db, 1, SAKA, "confirmed_starter", created_at=at(40), author="alpha")
    add_claim(db, 2, SAKA, "out", created_at=at(30), author="quoter", quoted_x_id=1)

    found = claims(db)

    assert [(c.account, c.event_type, c.x_id) for c in found] == [
        ("alpha", "confirmed_starter", 1),
        ("quoter", "out", 2),
    ]


def test_a_quote_that_agrees_or_talks_about_another_player_counts_for_the_quoted_account(db):
    world(db)
    add_claim(db, 1, SAKA, "out", created_at=at(40), author="alpha")
    add_claim(db, 2, SAKA, "out", created_at=at(30), author="quoter", quoted_x_id=1)
    add_claim(
        db,
        3,
        ISAK,
        "confirmed_starter",
        created_at=at(29),
        author="quoter",
        mention="Isak",
        quoted_x_id=1,
    )

    assert {(c.account, c.player_fpl_id) for c in claims(db)} == {("alpha", SAKA), ("alpha", ISAK)}


def test_a_repost_of_a_withdrawn_claim_is_not_the_last_word(db):
    world(db)
    add_claim(db, 1, SAKA, "out", created_at=at(60), author="alpha")
    add_claim(db, 2, SAKA, "confirmed_starter", created_at=at(20), author="alpha")
    add_claim(
        db,
        3,
        SAKA,
        "out",
        created_at=at(10),
        author="beta",
        is_repost=True,
        reposted_author_handle="alpha",
        raw={"retweetedTweet": {"id": 1}},
    )

    (found,) = claims(db)

    assert (found.account, found.event_type, found.x_id) == ("alpha", "confirmed_starter", 2)
