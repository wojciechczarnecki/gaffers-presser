from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event
from sqlalchemy import text as sa_text
from sqlmodel import Session

from app.alerts.cards import load_category_labels, parse_cards
from app.alerts.evaluation.building import build_set, select_cases
from app.alerts.evaluation.cases import (
    SummaryCase,
    composition_problems,
    load_cases,
    parse_cases,
    write_cases,
)
from app.alerts.render import render_alert
from app.alerts.store import IncludedPost, record_alert
from app.fpl.models.reference import Player, Season, Team
from tests.alerts.helpers import AS_OF, SEASON, deadline, full_report
from tests.corroboration.helpers import seed_reference
from tests.retrieval.helpers import add_tweet

LABELS = load_category_labels()
WHEN = datetime(2026, 10, 9, 18, 0, tzinfo=UTC)
GRADE = "●●○ prawdopodobne · 2 konta · 🆕 1 godz. temu"
OLD_REVERSAL = "⚠️ Wcześniej pisano co innego — doniesienia się odwracają"


def url(account: str, x_id: int) -> str:
    return f"https://x.com/{account}/status/{x_id}"


def card_text(
    name,
    club,
    label,
    anchor,
    supporting=(),
    contradicting=(),
    reversal=None,
    sources_label="Źródła",
):
    lines = [f"{name} ({club}) — {label}", GRADE]
    if reversal:
        lines.append(reversal)
    lines.append(f"{sources_label}:")
    lines.append(f"  @anchoracct, 09.10 14:00: {url('anchoracct', anchor)}")
    lines += [f"  @s{x}, 09.10 14:0{x % 10}: {url(f's{x}', x)}" for x in supporting]
    if contradicting:
        lines.append("Zaprzecza:")
        lines += [f"  @c{x}, 09.10 14:1{x % 10}: {url(f'c{x}', x)}" for x in contradicting]
    return "\n".join(lines)


def alert_body(*cards: str, heading="🔴 Nie zagra") -> str:
    return "\n".join(
        ["Przed deadline'em GW6", "Stan na pt 09.10, 20:00", "🔴 nie zagra 1", "", heading, ""]
        + ["\n\n".join(cards)]
    )


def add_players(db, count: int):
    with Session(db) as session, session.begin():
        session.add(Season(label=SEASON))
        session.flush()
        session.add(Team(season=SEASON, fpl_id=1, name="Arsenal", short_name="ARS"))
        session.add(Team(season=SEASON, fpl_id=2, name="Newcastle", short_name="NEW"))
        session.flush()
        for fpl_id in range(1, count + 1):
            session.add(
                Player(
                    season=SEASON,
                    fpl_id=fpl_id,
                    web_name=f"Player{fpl_id}",
                    first_name="First",
                    second_name=f"Second{fpl_id}",
                    team_fpl_id=1,
                    position=3,
                )
            )


def add_sent_alert(db, key, deadline_key, body, rows, kind="digest", at=WHEN):
    with Session(db) as session, session.begin():
        result = session.execute(
            sa_text(
                "INSERT INTO delivery_log (idempotency_key, kind, channel, title, text_body,"
                " status, attempts, requested_at) VALUES (:key, 'alert', 'test', 't', :body,"
                " 'sent', 1, :at) RETURNING id"
            ),
            {"key": key, "body": body, "at": at},
        )
        log_id = result.scalar_one()
    gameweek = int(deadline_key.rsplit("gw", 1)[1]) if "gw" in deadline_key else None
    real = deadline()
    record_alert(
        db,
        key=key,
        deadline=real.__class__(deadline_key, real.deadline_at, False, SEASON, gameweek),
        kind=kind,
        slot_minutes=120 if kind == "digest" else None,
        trigger_x_id=None,
        as_of=at,
        status="sent",
        delivery_log_id=log_id,
        posts=[IncludedPost(SEASON, p, x, "new") for p, x in rows],
        recorded_at=at,
    )


def tweets(db, ids, base=WHEN):
    for x_id in ids:
        add_tweet(db, x_id, text=f"post {x_id}", created_at=base - timedelta(hours=x_id % 5 + 1))


def test_the_current_template_parses_with_roles_and_a_reversed_post():
    message = render_alert("digest", deadline(), AS_OF, [full_report()])

    (card,) = parse_cards(message.text)

    assert (card.name, card.club, card.label) == ("Saka", "Arsenal", "🔴 Nie zagra")
    assert [s.x_id for s in card.sources] == [100, 101, 102]
    assert [s.account for s in card.sources] == ["anchoracct", "second", "origin"]
    assert [s.x_id for s in card.contradicting] == [103]
    assert card.reversal and card.reversed_source.x_id == 104
    assert not card.flag
    assert LABELS[card.label] == "out"


def test_older_layouts_parse_with_their_labels_and_reversal_lines():
    body = alert_body(
        card_text("Isak", "Newcastle", "Wypada ze składu", 10, [11], reversal=OLD_REVERSAL),
        card_text("Gakpo", "Liverpool", "Zaczyna na ławce", 20, sources_label="Źródło"),
        card_text("Kane", "Tottenham", "Gotowy do gry", 30, [], [31]),
    )
    first, second, third = parse_cards(body)
    assert first.reversal and first.reversed_source is None and not first.flag
    assert LABELS[first.label] == "out" and LABELS[second.label] == "benched"
    assert LABELS[third.label] == "available"
    assert [s.x_id for s in third.contradicting] == [31]
    assert [s.x_id for s in first.sources] == [10, 11]


def test_a_flag_reversal_keeps_the_flag_news_and_one_without_news_has_none():
    news = card_text(
        "Isak", "Newcastle", "🔴 Nie zagra", 10, reversal="⚠️ Wcześniej: flaga FPL — 75% chance"
    )
    bare = card_text("Kane", "Tottenham", "🟠 Wątpliwy", 30, reversal="⚠️ Wcześniej: flaga FPL")
    first, second = parse_cards(alert_body(news, bare))
    assert first.flag and first.flag_news == "75% chance"
    assert second.flag and second.flag_news is None


def test_lines_that_are_not_cards_are_ignored():
    assert parse_cards("Przed deadline'em GW6\nBrak wiadomości — Trener śpi spokojnie.") == []


def world(db, cards_by_alert, players=40):
    add_players(db, players)
    ids = {x for _, rows in cards_by_alert for _, x in rows}
    tweets(db, ids)


def test_cards_become_cases_with_post_text_roles_and_the_player_from_alert_post(db):
    add_players(db, 5)
    tweets(db, [10, 11, 12, 13])
    body = alert_body(
        card_text(
            "Player1",
            "Arsenal",
            "🔴 Nie zagra",
            10,
            [11],
            [12],
            "⚠️ Wcześniej: flaga FPL — Hamstring",
        )
    )
    add_sent_alert(db, "k1", "2026/27:gw10", body, [(1, 10), (1, 11), (1, 12)])

    built = build_set(db, SEASON, [10], seed=1)

    (case,) = built.cases
    assert case.id == "gw10-1-10" and case.split == "test" and case.gameweek == 10
    assert (case.event_type, case.player_name, case.club) == ("out", "Player1", "Arsenal")
    assert [(p.role, p.author, p.text) for p in case.posts] == [
        ("anchor", "anchoracct", "post 10"),
        ("supporting", "s11", "post 11"),
        ("contradicting", "c12", "post 12"),
    ]
    assert case.flag_news == "Hamstring"
    assert sorted(case.strata) == ["contradiction", "flag", "reversal"]
    assert built.clubs == ["ARS", "Arsenal", "NEW", "Newcastle"]
    assert built.cards_by_gameweek[10] == 1


def test_players_sharing_an_anchor_are_told_apart_by_the_name_on_the_card(db):
    add_players(db, 5)
    tweets(db, [10])
    body = alert_body(
        card_text("Player1", "Arsenal", "🔴 Nie zagra", 10),
        card_text("Player2", "Arsenal", "🔴 Nie zagra", 10),
    )
    add_sent_alert(db, "k1", "2026/27:gw10", body, [(1, 10), (2, 10)])

    built = build_set(db, SEASON, [10], seed=1)

    assert sorted(case.id for case in built.cases) == ["gw10-1-10", "gw10-2-10"]


def test_a_name_shared_by_two_players_or_found_nowhere_is_a_counted_skip(db):
    seed_reference(db)
    tweets(db, [10, 20])
    # Jesus and Gabriel have different web names, so make both players named "Gabriel"
    with Session(db) as session, session.begin():
        session.execute(sa_text("UPDATE player SET web_name = 'Gabriel' WHERE fpl_id IN (3, 4)"))
    body = alert_body(
        card_text("Gabriel", "Arsenal", "🔴 Nie zagra", 10),
        card_text("Ghost", "Arsenal", "🔴 Nie zagra", 20),
    )
    add_sent_alert(db, "k1", "2026/27:gw10", body, [(3, 10), (4, 10), (1, 20)])

    built = build_set(db, SEASON, [10], seed=1)

    assert built.cases == []
    assert built.skipped["player_ambiguous"] == 1
    assert built.skipped["player_not_found"] == 1


def test_an_unknown_category_and_a_missing_post_are_counted_skips(db):
    add_players(db, 5)
    tweets(db, [10, 20])
    body = alert_body(
        card_text("Player1", "Arsenal", "Nieznana etykieta", 10),
        card_text("Player2", "Arsenal", "🔴 Nie zagra", 20, [77]),  # post 77 is not in the database
    )
    add_sent_alert(db, "k1", "2026/27:gw10", body, [(1, 10), (2, 20)])

    built = build_set(db, SEASON, [10], seed=1)

    assert built.cases == []
    assert built.skipped["unknown_category"] == 1
    assert built.skipped["post_missing"] == 1


def test_the_same_player_and_anchor_in_two_alerts_gives_one_case(db):
    add_players(db, 5)
    tweets(db, [10, 11])
    first = alert_body(card_text("Player1", "Arsenal", "🔴 Nie zagra", 10))
    second = alert_body(card_text("Player1", "Arsenal", "🔴 Nie zagra", 10, [11]))
    add_sent_alert(db, "k1", "2026/27:gw10", first, [(1, 10)], at=WHEN)
    add_sent_alert(
        db,
        "k2",
        "2026/27:gw10",
        second,
        [(1, 10), (1, 11)],
        kind="news",
        at=WHEN + timedelta(hours=1),
    )

    built = build_set(db, SEASON, [10], seed=1)

    assert len(built.cases) == 1
    assert [p.role for p in built.cases[0].posts] == ["anchor"]  # the first alert's card
    assert built.skipped["duplicate"] == 1
    assert built.cards_by_gameweek[10] == 2  # duplicates count for the cost per season


def synthetic_candidates(n_dev=40, n_test=60):
    events = ["out", "doubt", "benched", "available", "confirmed_starter"]
    cases = []
    for i in range(n_dev + n_test):
        split = "dev" if i < n_dev else "test"
        strata = [
            t
            for t, on in (
                ("reversal", i % 3 == 0),
                ("contradiction", i % 4 == 0),
                ("flag", i % 5 == 0),
            )
            if on
        ]
        cases.append(
            SummaryCase(
                id=f"gw{6 if split == 'dev' else 10}-{i}-{i}",
                split=split,
                gameweek=6 if split == "dev" else 10,
                event_type=events[i % 5],
                player_name=f"P{i}",
                club="Arsenal",
                posts=[],
                strata=strata,
            )
        )
    return cases


def test_selection_is_stratified_seeded_and_sized():
    candidates = synthetic_candidates()
    chosen = select_cases(candidates, seed=7)
    again = select_cases(candidates, seed=7)
    other = select_cases(candidates, seed=8)

    assert [c.id for c in chosen] == [c.id for c in again]
    assert [c.id for c in chosen] != [c.id for c in other]
    assert sum(c.split == "dev" for c in chosen) == 15
    assert sum(c.split == "test" for c in chosen) == 30
    for split in ("dev", "test"):
        picked = [c for c in chosen if c.split == split]
        assert {c.event_type for c in picked} == {
            "out",
            "doubt",
            "benched",
            "available",
            "confirmed_starter",
        }
        for tag in ("reversal", "contradiction", "flag"):
            assert any(tag in c.strata for c in picked)
            assert any(tag not in c.strata for c in picked)
    assert composition_problems(chosen) == []


def test_a_small_pool_is_taken_whole():
    candidates = synthetic_candidates(5, 5)
    assert len(select_cases(candidates, seed=1)) == 10


def test_composition_problems_name_a_small_split_and_a_missing_category():
    cases = [c for c in synthetic_candidates(5, 40) if c.split == "dev" or c.event_type == "out"]
    problems = composition_problems(cases)
    assert any("dev split" in p for p in problems)
    assert any("the test split has no doubt case" in p for p in problems)
    assert not any("no out case" in p for p in problems)


def test_no_manager_or_league_name_reaches_the_written_cases(db, tmp_path):
    from tests.alerts.helpers import seed_league

    add_players(db, 5)
    tweets(db, [10])
    seed_league(db, 1, {10: ("Jan Kowalski", "Kowalski FC")}, {10: {}})
    body = alert_body(card_text("Player1", "Arsenal", "🔴 Nie zagra", 10))
    add_sent_alert(db, "k1", "2026/27:gw10", body, [(1, 10)])

    built = build_set(db, SEASON, [10], seed=1)
    path = tmp_path / "cases.jsonl"
    write_cases(path, built.cases)

    written = path.read_text(encoding="utf-8")
    assert "Kowalski" not in written and "Jan" not in written
    assert load_cases(path) == built.cases
    assert parse_cases(written) == built.cases


def test_the_build_reads_only(db):
    add_players(db, 5)
    tweets(db, [10])
    body = alert_body(card_text("Player1", "Arsenal", "🔴 Nie zagra", 10))
    add_sent_alert(db, "k1", "2026/27:gw10", body, [(1, 10)])
    statements: list[str] = []

    @event.listens_for(db, "before_cursor_execute")
    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.strip().upper())

    try:
        build_set(db, SEASON, [10], seed=1)
    finally:
        event.remove(db, "before_cursor_execute", record)

    assert statements[0].startswith("SET TRANSACTION READ ONLY") or any(
        s.startswith("SET TRANSACTION READ ONLY") for s in statements[:2]
    )
    assert all(s.startswith(("SELECT", "SET", "BEGIN", "ROLLBACK")) for s in statements)


def test_an_insert_in_a_read_only_session_fails(db):
    with Session(db) as session:
        session.execute(sa_text("SET TRANSACTION READ ONLY"))
        with pytest.raises(Exception, match="read-only"):
            session.execute(sa_text("INSERT INTO season (label) VALUES ('2099/00')"))


def test_alerts_outside_the_range_and_rehearsals_are_left_out(db):
    add_players(db, 5)
    tweets(db, [10, 20])
    add_sent_alert(
        db,
        "k1",
        "2026/27:gw3",
        alert_body(card_text("Player1", "Arsenal", "🔴 Nie zagra", 10)),
        [(1, 10)],
    )
    add_sent_alert(
        db,
        "k2",
        "rehearsal:2026-10-02T16:00Z",
        alert_body(card_text("Player1", "Arsenal", "🔴 Nie zagra", 20)),
        [(1, 20)],
    )
    built = build_set(db, SEASON, [10], seed=1)
    assert built.cases == [] and not built.cards_by_gameweek
