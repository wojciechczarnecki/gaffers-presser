from datetime import timedelta

import pytest
from sqlmodel import Session

from app.alerts.settlement.matches import settled_gameweeks
from app.alerts.settlement.report import (
    AccountScores,
    ReportData,
    build_report,
    format_report,
)
from app.alerts.settlement.scoring import Score
from tests.alerts.helpers import seed_league
from tests.alerts.settlement.helpers import add_alert, add_match, add_result
from tests.alerts.settlement.scenario import (
    CONFIG,
    D6,
    GABRIEL,
    ISAK,
    JESUS,
    SAKA,
    at,
    scenario,
)
from tests.corroboration.helpers import SEASON, add_claim


def report_of(db, details=False, league_ids=(1,)):
    with Session(db) as session:
        data = build_report(session, SEASON, list(league_ids), CONFIG, settled_gameweeks(session))
    return data, "\n".join(format_report(data, details))


def row_of(text, label):
    return next(line for line in text.splitlines() if line.strip().startswith(label))


def score(right, total, posts, gameweeks, naive_right=0, naive_total=0, naive_missing=0):
    return Score(
        right=right,
        total=total,
        naive_right=naive_right,
        naive_total=naive_total,
        naive_missing=naive_missing,
        post_ids=set(range(posts)),
        gameweek_set=set(range(gameweeks)),
    )


def data_with(accounts: dict[str, AccountScores]) -> ReportData:
    data = ReportData([6])
    data.accounts = accounts
    data.unsettled = {"claims": {}, "cards": {}, "misses": {}}  # type: ignore[dict-item]
    return data


def test_account_rows():
    total = score(16, 20, 14, 6, 12, 19, 1)
    account = AccountScores(
        total,
        {"out": score(10, 12, 9, 5, 8, 12), "benched": score(6, 8, 6, 4, 4, 7, 1)},
    )

    text = "\n".join(format_report(data_with({"somereporter": account})))

    total_row = row_of(text, "somereporter")
    assert "16/20 80%" in total_row and "58-92%" in total_row and "12/19 63%" in total_row
    assert total_row.split()[-3:] == ["20", "14", "6"]
    out_row = row_of(text, "out")
    assert out_row.split()[-3:] == ["12", "9", "5"]
    assert "10/12 83%" in out_row and "55-95%" in out_row and "8/12 67%" in out_row
    assert "Left out of the naive figure (no known previous match): 1" in text


def test_too_little_data():
    accounts = {
        "enough": AccountScores(score(18, 20, 10, 5)),
        "claims19": AccountScores(score(19, 19, 10, 6)),
        "weeks4": AccountScores(score(20, 20, 10, 4)),
        "strong": AccountScores(score(30, 30, 10, 6)),
    }

    lines = format_report(data_with(accounts))
    text = "\n".join(lines)

    head, _, tail = text.partition("Too little data")
    assert "enough" in head and "strong" in head
    assert head.index("strong") < head.index("enough")
    assert "claims19" in tail and "weeks4" in tail
    assert "claims19" not in head and "weeks4" not in head


def test_the_report_warns_about_posts():
    text = "\n".join(format_report(data_with({})))

    assert "Claims from one post are not independent" in text
    assert "an interval may be too narrow" in text
    assert "an account that has left it is not shown" in text


def test_a_type_or_grade_with_nothing_scored_has_no_row():
    data = data_with({})
    data.claims_by_type = {"benched": Score(), "out": score(1, 2, 2, 1)}
    data.alert_total = score(1, 2, 2, 1)
    data.alerts_by_category = {"out": score(1, 2, 2, 1), "benched": Score()}
    data.alerts_by_grade = {"high": score(1, 2, 2, 1), "medium": Score()}

    text = "\n".join(format_report(data))

    assert "benched" not in text and "●●○" not in text and "0-100%" not in text
    assert "●●●" in text


def test_alert_scores():
    data = data_with({})
    data.alert_total = score(5, 8, 8, 3, 4, 7, 1)
    data.alerts_by_category = {"out": score(2, 4, 4, 3, 2, 4), "benched": score(3, 4, 4, 2, 2, 3)}
    data.alerts_by_grade = {
        "high": score(4, 5, 5, 3, 3, 5),
        "low": score(1, 3, 3, 2, 1, 2, 1),
    }

    text = "\n".join(format_report(data))

    assert "all cards" in text and "5/8 62%" in text
    assert "4/5 80%" in row_of(text, "●●●") and row_of(text, "●●●").split()[-3:] == ["5", "5", "3"]
    assert "1/3 33%" in row_of(text, "●○○") and row_of(text, "●○○").split()[-3:] == ["3", "3", "2"]
    assert "●●○" not in text
    out_row = row_of(text, "out")
    assert "2/4 50%" in out_row and "2/4 50%" in out_row.split("2/4 50%", 1)[1]


def test_doubt_and_available_are_described(db):
    scenario(db)

    data, text = report_of(db)

    assert data.claims_described["doubt"].settled == 1
    assert data.claims_described["doubt"].started == 0
    assert "Doubt and available claims (not scored)" in text
    assert "doubt: 1 settled, 0% started, 0% played" in text
    assert "available: none settled" in text
    assert data.accounts["alpha"].total.total == 1


def test_doubt_and_available_cards_are_described(db):
    scenario(db)
    cards = {JESUS: ("doubt", "low", 12), ISAK: ("available", "medium", 13)}
    add_alert(db, "a2", D6, 6, at(2), cards, kind="news")

    data, text = report_of(db)

    _, _, described = text.partition("Doubt and available cards (not scored):")
    assert "doubt: 1 settled, 0% started, 0% played" in described
    assert "available: 1 settled, 100% started, 100% played" in described
    assert (data.alert_total.right, data.alert_total.total) == (0, 1)
    assert set(data.alerts_by_category) == {"out"}
    assert set(data.alerts_by_grade) == {"medium"}


@pytest.mark.parametrize("card", ["benched", "confirmed_starter", "doubt", "available"])
def test_an_unknown_start_in_a_double_gameweek_is_unsettled_everywhere(db, card):
    scenario(db)
    add_match(db, 61, 6, D6 + timedelta(days=2))
    add_result(db, GABRIEL, 6, 1, {60: 45, 61: 45})
    seed_league(db, 2, {20: ("Ewa Nowak", "Nowak XI")}, {20: {5: [GABRIEL]}})
    add_claim(db, 7, GABRIEL, "benched", created_at=at(26), author="alpha", mention="Gabriel")
    add_claim(db, 8, GABRIEL, "out", created_at=at(25), author="beta", mention="Gabriel")
    add_alert(db, "a2", D6, 6, at(2), {GABRIEL: (card, "low", 7)}, kind="news")

    data, text = report_of(db, league_ids=(1, 2))

    # gamma's doubt and alpha's benched are unsettled; beta's `out` is wrong: he has minutes
    assert data.unsettled["claims"] == {"start_unknown": 2}
    assert data.unsettled["cards"] == {"start_unknown": 1}
    assert data.unsettled["misses"] == {"start_unknown": 1}
    assert "cards: start_unknown 1" in text
    assert data.claims_described["doubt"].settled == 1
    assert data.cards_described == {}
    assert data.alert_total.total == 2
    assert (data.claims_by_type["out"].right, data.claims_by_type["out"].total) == (0, 2)
    gw6 = data.misses[-1]
    assert GABRIEL in gw6.checked
    assert gw6.did_not_start == 1 and [m.web_name for m in gw6.missed] == ["Jesus"]


def test_unsettled_items_are_counted_and_not_scored(db):
    scenario(db)

    data, text = report_of(db)

    assert data.unsettled["claims"] == {"no_result": 1}
    assert "claims: no_result 1" in text
    assert sum(s.total for s in data.claims_by_type.values()) == 2


def test_the_scenario_is_scored_as_expected(db):
    scenario(db)

    data, text = report_of(db)

    assert (data.accounts["alpha"].total.right, data.accounts["alpha"].total.total) == (0, 1)
    assert (data.accounts["beta"].total.right, data.accounts["beta"].total.total) == (1, 1)
    assert (data.alert_total.right, data.alert_total.total) == (1, 2)
    assert (data.alerts_by_grade["medium"].right, data.alerts_by_grade["high"].right) == (0, 1)
    assert data.alerts_by_category["out"].total == 1
    gw6 = data.misses[-1]
    assert (gw6.did_not_start, gw6.warned, gw6.reassured) == (1, 0, 0)
    assert [(m.web_name, m.group) for m in gw6.missed] == [("Jesus", "missed_leak")]
    assert [m.gap for m in data.misses] == [True, True, True, False]
    for account in data.accounts.values():
        assert sum(t.right for t in account.by_type.values()) == account.total.right
        assert sum(t.total for t in account.by_type.values()) == account.total.total
    assert "Gameweeks with no sent alert (gaps): 3-5" in text
    assert "missed leak 1" in text
    assert "no deadline snapshot" in text


def test_alert_scores_in_the_scenario_have_the_naive_figure(db):
    scenario(db)

    data, _ = report_of(db)

    assert data.alert_total.naive_total == 2
    assert data.alert_total.naive_right == 2


def test_the_naive_rule_looks_at_the_match_before_the_settled_one(db):
    scenario(db, rested_in_gw5=(SAKA,))

    data, _ = report_of(db)

    # Saka had 0 minutes in GW5 and played in GW6, Isak started both
    assert (data.claims_by_type["out"].naive_right, data.claims_by_type["out"].naive_total) == (
        0,
        1,
    )
    assert (data.alert_total.naive_right, data.alert_total.naive_total) == (1, 2)


def test_cards_not_stored_name_the_backfill(db):
    scenario(db)
    add_alert(db, "a2", D6, 6, at(2), {SAKA: 10, ISAK: 11}, kind="news")

    data, text = report_of(db)

    assert data.pairs_without_card == 2 and data.cards_not_stored == 2
    assert "2 alert cards are not stored" in text
    assert "python -m app.alerts backfill-cards" in text
    assert data.alert_total.total == 0


def test_the_naive_rule_is_counted_beside_every_accuracy(db):
    scenario(db)

    data, text = report_of(db)

    assert data.accounts["alpha"].total.naive_total == 1
    assert data.claims_by_type["out"].naive_right == 1
    assert "naive" in text
