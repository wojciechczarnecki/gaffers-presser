from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlmodel import Session

from app.alerts.config import AlertConfig
from app.alerts.settlement.cards import last_cards
from app.alerts.settlement.matches import PlayerMatch, load_season_results, settled_gameweeks
from app.alerts.settlement.misses import gameweek_misses, is_regular_starter
from app.fpl.models.reference import Player
from app.fpl.models.snapshots import DeadlineSnapshotPlayer
from tests.alerts.helpers import seed_league, set_ownership
from tests.alerts.settlement.helpers import add_alert, add_gameweek, add_match, add_result
from tests.corroboration.helpers import SEASON, add_claim, seed_reference
from tests.retrieval.helpers import add_tweet
from tests.tweets.membership_helpers import set_members

D6 = datetime(2026, 10, 3, 10, 0, tzinfo=UTC)
CONFIG = AlertConfig((120, 30), 3, Decimal("15"), None)
FIRST_WEEK = 3
MANAGER = {10: ("Jan Kowalski", "Kowalski FC")}


def at(hours_before_deadline: float) -> datetime:
    return D6 - timedelta(hours=hours_before_deadline)


def deadline_of(gameweek: int) -> datetime:
    return D6 - timedelta(days=7 * (6 - gameweek))


def add_players(db, players: dict[int, tuple[str, str, str]]) -> None:
    with Session(db) as session, session.begin():
        for fpl_id, (web_name, first, second) in players.items():
            session.add(
                Player(
                    season=SEASON,
                    fpl_id=fpl_id,
                    web_name=web_name,
                    first_name=first,
                    second_name=second,
                    team_fpl_id=1,
                    position=3,
                )
            )


def add_snapshot(db, gameweek: int, percents: dict[int, str]) -> None:
    with Session(db) as session, session.begin():
        for player, percent in percents.items():
            session.add(
                DeadlineSnapshotPlayer(
                    season=SEASON,
                    gameweek_fpl_id=gameweek,
                    player_fpl_id=player,
                    status="a",
                    news="",
                    selected_by_percent=Decimal(percent),
                    now_cost=50,
                    captured_at=deadline_of(gameweek),
                )
            )


def world(db, names=None):
    seed_reference(db)
    add_players(db, names or {})
    for gameweek in range(FIRST_WEEK, 7):
        add_gameweek(db, gameweek, deadline_of(gameweek))
        add_match(db, 10 * gameweek, gameweek, deadline_of(gameweek) + timedelta(hours=5))
    set_members(db, ["alpha", "beta"])


def history(db, player: int, starts: dict[int, bool]) -> None:
    for gameweek, started in starts.items():
        add_result(db, player, gameweek, int(started), {10 * gameweek: 90 if started else 0})


def regular(db, *players: int) -> None:
    for player in players:
        history(db, player, {3: True, 4: True, 5: True})


def benched_in_gw6(db, *players: int) -> None:
    for player in players:
        history(db, player, {6: False})


def own(db, *players: int, picks_in: int = 5) -> None:
    seed_league(db, 1, MANAGER, {10: {picks_in: list(players)}})


def run(db, league_ids=(1,)):
    with Session(db) as session:
        results = load_season_results(session, SEASON)
        gameweek = next(g for g in settled_gameweeks(session) if g.gameweek == 6)
        cards = last_cards(session, SEASON, [6])
        by_player = {c.player_fpl_id: c for c in [*cards.cards, *cards.not_stored]}
        return gameweek_misses(
            session, SEASON, list(league_ids), CONFIG, results, gameweek, by_player
        )


def m(started):
    return PlayerMatch(1, 1, D6, 90 if started else 0, started)


def test_regular_starter_needs_two_of_the_last_three_and_an_unknown_start_counts():
    assert is_regular_starter([m(True), m(True), m(True)])
    assert is_regular_starter([m(True), m(False), m(True)])
    assert is_regular_starter([m(False), m(True), m(True)])
    assert not is_regular_starter([m(False), m(True), m(False)])
    assert not is_regular_starter([m(False), m(False), m(True)])
    assert is_regular_starter([m(None), m(False), m(True)])
    assert is_regular_starter([m(True), m(True), m(False), m(False), m(False)])
    assert not is_regular_starter([m(True)])


def test_regular_starter(db):
    world(db, {n: (f"P{n}", "First", f"Second{n}") for n in range(21, 26)})
    for player, starts in {
        21: (True, True, True),
        22: (True, True, False),
        23: (False, True, False),
        24: (False, False, True),
        25: (True, False, False),
    }.items():
        history(db, player, dict(zip((3, 4, 5), starts, strict=True)))
    benched_in_gw6(db, *range(21, 26))
    own(db, *range(21, 26))
    add_alert(db, "a1", D6, 6, at(30), {1: ("out", "low", 1)})

    outcome = run(db)

    assert outcome.checked == [21, 22]
    assert outcome.owned == 5


def test_players_checked(db):
    world(db, {n: (f"P{n}", "First", f"Second{n}") for n in range(11, 18)})
    regular(db, *range(11, 18))
    benched_in_gw6(db, *range(11, 18))
    seed_league(db, 1, MANAGER, {10: {4: [17], 5: [11], 6: [12]}})
    seed_league(db, 2, {20: ("Ewa Nowak", "Nowak XI")}, {20: {5: [13]}})
    add_snapshot(db, 6, {14: "15.0", 15: "14.9", 16: "3.0"})
    set_ownership(db, {16: "90.0"})
    add_alert(db, "a1", D6, 6, at(30), {1: ("out", "low", 1)})

    outcome = run(db, league_ids=(1,))

    assert outcome.checked == [11, 14]
    assert outcome.snapshot is True


def test_without_a_snapshot_widely_owned_players_are_not_checked(db):
    world(db, {11: ("P11", "First", "Second11")})
    regular(db, 11)
    benched_in_gw6(db, 11)
    own(db, 11)
    add_alert(db, "a1", D6, 6, at(30), {1: ("out", "low", 1)})

    outcome = run(db)

    assert outcome.snapshot is False and outcome.checked == [11]


def test_warned_reassured_missed(db):
    world(db, {n: (f"P{n}", "First", f"Second{n}") for n in range(41, 52)})
    players = list(range(41, 52))
    regular(db, *players)
    benched_in_gw6(db, *(p for p in players if p != 50))
    history(db, 50, {6: True})
    own(db, *players)
    add_alert(
        db,
        "a1",
        D6,
        6,
        at(30),
        {
            41: ("out", "low", 1),
            42: ("doubt", "low", 2),
            43: ("benched", "low", 3),
            44: ("available", "low", 4),
            45: ("confirmed_starter", "low", 5),
            47: 7,
            51: ("benched", "low", 11),
        },
    )
    add_alert(db, "a2", D6, 6, at(20), {43: ("confirmed_starter", "high", 8)}, kind="news")
    add_alert(db, "a3", D6, 6, at(10), {48: ("out", "low", 9)}, status="failed")

    outcome = run(db)

    assert (outcome.warned, outcome.reassured) == (3, 3)
    assert outcome.card_not_stored == 1
    assert sorted(p.player_fpl_id for p in outcome.missed) == [46, 48, 49]
    assert outcome.did_not_start == 10
    assert outcome.unsettled == {}


def test_a_player_whose_match_cannot_be_settled_joins_no_group(db):
    world(db, {51: ("P51", "First", "Second51"), 52: ("P52", "First", "Second52")})
    regular(db, 51, 52)
    own(db, 51, 52)
    add_result(db, 51, 6, 0, {})
    add_alert(db, "a1", D6, 6, at(30), {1: ("out", "low", 1)})

    outcome = run(db)

    assert outcome.unsettled == {"no_match": 1, "no_result": 1}
    assert outcome.missed == [] and outcome.did_not_start == 0


def test_groups_of_a_missed_player(db):
    world(
        db,
        {
            31: ("Kolo", "Kolo", "Muani"),
            32: ("Dropper", "Drop", "Per"),
            33: ("Gone", "Go", "Ne"),
            34: ("Avail", "Av", "Ail"),
            35: ("Namer", "Nam", "Ermann"),
            36: ("B.Siskin", "Bob", "Siskin"),
            37: ("Ødegaard", "Martin", "Ødegaard"),
            38: ("Kane", "Harry", "Kane"),
            39: ("Rested", "Rest", "Ed"),
            40: ("Bencher", "Ben", "Cher"),
            41: ("Faraway", "Far", "Away"),
            42: ("Earlier", "Ear", "Lier"),
            43: ("Bruno G.", "Bruno", "Guimarães Rodriguez Moura"),
            44: ("Toni", "Antonio", "dos Reis"),
        },
    )
    players = list(range(31, 45))
    regular(db, *players)
    benched_in_gw6(db, *players)
    own(db, *players)
    add_alert(db, "a1", D6, 6, at(30), {1: ("out", "low", 1)})
    add_claim(db, 101, 31, "out", created_at=at(30), author="alpha", mention="Kolo")
    add_claim(
        db,
        102,
        32,
        "out",
        created_at=at(29),
        author="alpha",
        mention="Dropper",
        for_next_pl_match=False,
    )
    add_claim(db, 103, 33, "out", created_at=at(28), author="gone", mention="Gone")
    add_claim(db, 104, 34, "available", created_at=at(27), author="alpha", mention="Avail")
    add_tweet(db, 105, text="Namer looks sharp", created_at=at(26), author="alpha")
    add_tweet(db, 106, text="Siskin back in training", created_at=at(25), author="beta")
    add_tweet(db, 107, text="#Odegaard to start?", created_at=at(24), author="beta")
    add_tweet(db, 108, text="Kaneshiro scores again", created_at=at(23), author="beta")
    add_tweet(db, 109, text="Rested is away", created_at=at(22), author="stranger")
    add_claim(db, 110, 40, "benched", created_at=at(21), author="alpha", mention="Bencher")
    add_claim(db, 111, 41, "available", created_at=at(20), author="stranger", mention="Faraway")
    # the window starts two hours after the last GW5 kickoff, 161 hours before the deadline
    add_tweet(db, 112, text="Earlier looks sharp", created_at=at(162), author="alpha")
    add_tweet(db, 113, text="Guimarães not in the squad", created_at=at(19), author="alpha")
    add_tweet(db, 114, text="Los dos equipos", created_at=at(18), author="alpha")

    outcome = run(db)

    groups = {p.player_fpl_id: p.group for p in outcome.missed}
    assert groups == {
        31: "missed_leak",
        32: "missed_leak",
        33: "missed_leak",
        34: "to_check",
        35: "to_check",
        36: "to_check",
        37: "to_check",
        38: "rotation",
        39: "rotation",
        40: "missed_leak",
        41: "rotation",
        42: "rotation",
        43: "to_check",
        44: "rotation",
    }
    status = {
        p.player_fpl_id: p.posts[0].status for p in outcome.missed if p.group == "missed_leak"
    }
    assert status == {31: "kept", 32: "dropped", 33: "not_source", 40: "kept"}
    link = {p.player_fpl_id: p.posts[0].x_id for p in outcome.missed if p.posts}
    assert link[31] == 101 and link[35] == 105 and link[34] == 104


def test_a_gameweek_without_alerts_is_a_gap(db):
    world(db, {11: ("P11", "First", "Second11")})
    regular(db, 11)
    benched_in_gw6(db, 11)
    own(db, 11)

    outcome = run(db)

    assert outcome.gap is True
    assert (outcome.owned, outcome.checked, outcome.missed, outcome.did_not_start) == (0, [], [], 0)
