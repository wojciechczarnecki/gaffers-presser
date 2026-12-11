import json
from datetime import UTC, datetime

import pytest
from typer.testing import CliRunner

from app.alerts.evaluation.cases import CasePost, SummaryCase, write_cases
from app.alerts.evaluation.cli import EvaluationCliDeps, app
from app.alerts.evaluation.runner import (
    EvaluationError,
    compute_totals,
    default_result_path,
    percentile,
    run_evaluation,
)
from app.alerts.summary.writer import PROMPT_VERSION
from tests.alerts.summary.fakes import FakeSummaryWriter
from tests.delivery.fakes import FixedClock

NOW = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)
CLUBS = frozenset({"Arsenal", "Liverpool"})


def case(case_id: str, split="test", event="out") -> SummaryCase:
    return SummaryCase(
        id=case_id,
        split=split,
        gameweek=10,
        event_type=event,
        player_name="Saka",
        club="Arsenal",
        posts=[
            CasePost(
                role="anchor",
                author="reporter",
                time="2026-11-08 12:00",
                text="Saka is out for 3 weeks",
            )
        ],
    )


GOOD = "Uraz kostki, przerwa na 3 tygodnie."


def test_one_call_per_card_with_outcomes_checks_and_totals():
    writer = FakeSummaryWriter(
        GOOD,  # generated
        "Przerwa na 9 tygodni.",  # rejected: numbers
        "",  # empty
        RuntimeError("down"),  # failed
        "Uraz kostki.",  # generated
    )
    cases = [case(f"c{i}") for i in range(5)] + [case("dev1", split="dev")]

    data = run_evaluation(cases, writer, CLUBS, "test", "fake/model", NOW, cards_per_gameweek=40)

    assert len(writer.calls) == 5
    assert [c["outcome"] for c in data["cards"]] == [
        "generated",
        "rejected",
        "empty",
        "failed",
        "generated",
    ]
    totals = data["totals"]
    # non-empty lines and failed calls: 2 generated + 1 rejected + 1 failed = 4
    assert totals["check_pass_rate"] == pytest.approx(2 / 4)
    assert totals["failures_per_check"] == {"numbers": 1}
    assert totals["empty_share"] == pytest.approx(1 / 5)
    assert (totals["generated"], totals["empty"], totals["rejected"], totals["failed"]) == (
        2,
        1,
        1,
        1,
    )
    assert (
        data["cards"][1]["failed_check"] == "numbers"
        and data["cards"][3]["error_class"] == "RuntimeError"
    )
    assert data["prompt_version"] == PROMPT_VERSION and data["split"] == "test"
    # four answered calls at 0.001 USD each; 40 cards a gameweek, 38 gameweeks
    assert totals["cost_per_card_usd"] == pytest.approx(0.001)
    assert totals["cost_per_season_usd"] == pytest.approx(0.001 * 40 * 38)
    assert totals["p50_latency_seconds"] is not None and totals["p95_latency_seconds"] is not None


def test_the_pass_rate_of_an_all_empty_run_is_unknown():
    data = run_evaluation([case("c1")], FakeSummaryWriter(""), CLUBS, "test", "m", NOW)
    assert data["totals"]["check_pass_rate"] is None
    assert data["totals"]["empty_share"] == 1.0
    assert data["totals"]["cost_per_season_usd"] is None


def test_an_empty_split_is_an_error():
    with pytest.raises(EvaluationError):
        run_evaluation([case("c1", split="dev")], FakeSummaryWriter(GOOD), CLUBS, "test", "m", NOW)


def test_percentiles_use_the_nearest_rank():
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 0.5) == 5
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 0.95) == 10
    assert percentile([], 0.5) is None
    assert percentile([3.0], 0.95) == 3.0


def test_the_result_path_is_per_split_and_model():
    path = default_result_path("test", "openai/gpt-6-luna")
    assert path.name == "test-openai-gpt-6-luna.json"


def test_totals_without_judge_verdicts_have_no_judge_fields():
    totals = compute_totals([], None)
    assert totals["judged"] == 0 and totals["supported_share"] is None


def invoke(tmp_path, *extra, writer=None):
    cases = tmp_path / "v1" / "cases.jsonl"
    cases.parent.mkdir(exist_ok=True)
    write_cases(cases, [case("t1"), case("t2", event="doubt")])
    (cases.parent / "clubs.json").write_text(json.dumps(["Arsenal"]))
    (cases.parent / "meta.json").write_text(json.dumps({"cards_per_gameweek": 20}))
    deps = EvaluationCliDeps(
        engine=None,
        clock=FixedClock(NOW),
        make_writer=lambda model: writer or FakeSummaryWriter(GOOD, GOOD, model=model),
    )
    return CliRunner().invoke(
        app,
        ["evaluate", "--split", "test", "--model", "fake/model", "--cases", str(cases), *extra],
        obj=deps,
    )


def test_evaluate_writes_a_run_file_with_the_header_and_refuses_to_overwrite(tmp_path):
    output = tmp_path / "run.json"

    first = invoke(tmp_path, "--output", str(output))
    assert first.exit_code == 0, first.stderr
    data = json.loads(output.read_text())
    header = data["header"]
    assert header["set_version"] == "v1" and header["model"] == "fake/model"
    assert header["prompt_version"] == PROMPT_VERSION
    assert header["date"] == NOW.isoformat()
    assert data["totals"]["cards"] == 2 and data["cards_per_gameweek"] == 20
    assert "check pass rate: 1.000" in first.stdout

    again = invoke(tmp_path, "--output", str(output))
    assert again.exit_code == 1 and "--force" in again.stderr
    assert invoke(tmp_path, "--output", str(output), "--force").exit_code == 0


def test_evaluate_rejects_an_unknown_split(tmp_path):
    result = CliRunner().invoke(
        app,
        ["evaluate", "--split", "nope", "--model", "m"],
        obj=EvaluationCliDeps(engine=None, clock=FixedClock(NOW)),
    )
    assert result.exit_code == 1 and "dev or test" in result.stderr
