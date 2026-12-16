import pytest
from sqlalchemy import event
from typer.testing import CliRunner

from app.alerts.cli import AlertsCliDeps, app
from tests.alerts.helpers import seed_league
from tests.alerts.settlement.helpers import add_gameweek
from tests.alerts.settlement.scenario import CONFIG, D6, GABRIEL, ISAK, JESUS, SAKA, scenario
from tests.corroboration.helpers import NOW, seed_reference
from tests.delivery.fakes import FixedClock


def boom():
    raise AssertionError("the report must not build an LLM runtime")


def invoke(db, *args, league_ids="1"):
    deps = AlertsCliDeps(
        engine=db,
        config=CONFIG,
        clock=FixedClock(NOW),
        make_runtime=boom,
        league_ids_raw=league_ids,
        make_summary=boom,
    )
    return CliRunner().invoke(app, ["settle", *args], obj=deps)


def test_the_default_report_covers_every_settled_gameweek(db):
    scenario(db)

    result = invoke(db)

    assert result.exit_code == 0, result.output
    assert "Gameweeks: 3-6" in result.output
    assert "alpha" in result.output and "beta" in result.output


def test_range(db):
    scenario(db)

    one = invoke(db, "--gameweeks", "6")
    several = invoke(db, "--gameweeks", "5-6")

    assert "Gameweeks: 6" in one.output and "gaps" not in one.output
    assert "Gameweeks: 5-6" in several.output
    assert "Gameweeks with no sent alert (gaps): 5" in several.output


@pytest.mark.parametrize("option", ["7", "6-8"])
def test_an_unsettled_gameweek_is_an_error(db, option):
    scenario(db)
    add_gameweek(db, 7, D6.replace(day=10), finished=False, data_checked=False)

    result = invoke(db, "--gameweeks", option)

    assert result.exit_code == 1
    assert "gameweek(s) 7" in result.output and "cannot be settled" in result.output
    assert "Leak settlement report" not in result.output


@pytest.mark.parametrize("option", ["six", "10-6", "0"])
def test_a_malformed_range_is_an_error(db, option):
    scenario(db)

    result = invoke(db, "--gameweeks", option)

    assert result.exit_code == 1 and "--gameweeks must look like" in result.output


def test_asking_for_a_gameweek_when_none_is_settled_names_it(db):
    seed_reference(db)

    result = invoke(db, "--gameweeks", "6")

    assert result.exit_code == 1 and "gameweek(s) 6" in result.output


def test_details_list_links_and_warsaw_times(db):
    scenario(db)

    result = invoke(db, "--details")

    assert result.exit_code == 0, result.output
    output = result.output
    assert "Wrong claims" in output and "Wrong cards" in output and "Missed players" in output
    claim = next(line for line in output.splitlines() if "@alpha Saka" in line)
    # post 1 was written 30 hours before the 10:00 UTC deadline: 06:00 in Warsaw
    assert "said out; started, 90 min" in claim
    assert "https://x.com/alpha/status/1" in claim and "2026-10-02 06:00" in claim
    card = next(line for line in output.splitlines() if "card out (medium)" in line)
    assert "Saka" in card and "status/1" in card
    missed = next(line for line in output.splitlines() if "Jesus: missed leak" in line)
    assert "did not start, 0 min" in missed
    assert "doubt, kept: https://x.com/alpha/status/5" in output


def test_without_details_no_item_is_listed(db):
    scenario(db)

    result = invoke(db)

    assert "Wrong claims" not in result.output and "status/1" not in result.output


def test_nothing_to_settle(db):
    seed_reference(db)

    result = invoke(db)

    assert result.exit_code == 0
    assert "No settled gameweek" in result.output


def test_nothing_to_settle_does_not_need_the_leagues(db):
    seed_reference(db)

    assert invoke(db, league_ids="").exit_code == 0


def test_nothing_scored(db):
    scenario(db)
    with db.begin() as conn:
        conn.exec_driver_sql("DELETE FROM alert_card")
        conn.exec_driver_sql("DELETE FROM alert_post")
        conn.exec_driver_sql("DELETE FROM alert")
        conn.exec_driver_sql("DELETE FROM extraction_event")

    result = invoke(db, "--gameweeks", "6")

    assert result.exit_code == 0, result.output
    assert "No scored claim or card in these gameweeks." in result.output


@pytest.mark.parametrize("raw", ["", "abc", "0"])
def test_a_missing_or_invalid_league_setting_is_an_error_that_does_not_repeat_it(db, raw):
    scenario(db)

    result = invoke(db, league_ids=raw)

    assert result.exit_code == 1
    assert "FPL_LEAGUE_IDS" in result.output
    if raw:
        assert raw not in result.output.replace("FPL_LEAGUE_IDS", "")


def test_the_report_only_reads(db):
    scenario(db)
    statements: list[str] = []

    @event.listens_for(db, "before_cursor_execute")
    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.strip().upper())

    try:
        result = invoke(db)
    finally:
        event.remove(db, "before_cursor_execute", record)

    assert result.exit_code == 0, result.output
    assert statements[0].startswith("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    assert all(s.startswith(("SELECT", "WITH", "SET", "BEGIN", "ROLLBACK")) for s in statements)


def test_no_llm_and_no_private_name(db):
    scenario(db)
    seed_league(
        db,
        987654,
        {55: ("Zenon Prywatny", "Prywatny Klub")},
        {55: {5: [SAKA, ISAK, JESUS, GABRIEL]}},
    )

    result = invoke(db, "--details", league_ids="987654")

    assert result.exit_code == 0, result.output
    for private in ("987654", "Zenon", "Prywatny", "Jan Kowalski", "Kowalski"):
        assert private not in result.output
    assert "Jesus" in result.output
