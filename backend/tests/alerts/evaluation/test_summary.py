import json

from typer.testing import CliRunner

from app.alerts.evaluation.cli import EvaluationCliDeps, app
from app.alerts.evaluation.runner import compute_totals
from app.alerts.evaluation.summary import group_runs, summarise
from tests.corroboration.helpers import NOW
from tests.delivery.fakes import FixedClock


def card(outcome="generated", check=None, latency=1.0, cost=0.001):
    return {
        "case_id": "c",
        "line": "x",
        "outcome": outcome,
        "failed_check": check,
        "latency_seconds": latency,
        "cost_usd": cost,
        "verdict": None,
    }


def write_run(directory, model, split="test", prompt="alert_summary@3", cards=None):
    cards = cards or [card(), card("rejected", "numbers")]
    data = {
        "model": model,
        "split": split,
        "prompt_version": prompt,
        "cards": cards,
        "totals": compute_totals(cards, 20),
        "header": {"set_version": "v1", "prompt_version": prompt},
    }
    (directory / f"{split}-{model.replace('/', '-')}.json").write_text(json.dumps(data))


def test_runs_are_listed_per_split_and_grouped_by_set_and_prompt(tmp_path):
    write_run(tmp_path, "b/model")
    write_run(tmp_path, "a/model")
    write_run(tmp_path, "a/model", split="dev")
    write_run(tmp_path, "c/model", prompt="alert_summary@4")

    runs = summarise(tmp_path, "test")

    assert [run.model for run in runs] == ["a/model", "b/model", "c/model"]
    assert runs[0].check_pass_rate == 0.5 and runs[0].cards == 2
    assert sorted(group_runs(runs)) == [("v1", "alert_summary@3"), ("v1", "alert_summary@4")]


def test_the_summary_command_prints_each_run(tmp_path):
    write_run(tmp_path, "a/model")
    result = CliRunner().invoke(
        app,
        ["summary", "--split", "test", "--results-dir", str(tmp_path)],
        obj=EvaluationCliDeps(engine=None, clock=FixedClock(NOW)),
    )
    assert result.exit_code == 0, result.stderr
    assert "set v1 · alert_summary@3" in result.stdout
    assert "a/model: cards 2  check pass rate 0.500" in result.stdout
    empty = CliRunner().invoke(
        app,
        ["summary", "--split", "dev", "--results-dir", str(tmp_path)],
        obj=EvaluationCliDeps(engine=None, clock=FixedClock(NOW)),
    )
    assert "no dev runs" in empty.stdout
