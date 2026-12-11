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


def run_of(model, checks=1.0, supported=1.0, p95=1.0, cost=0.001, judged=True):
    from app.alerts.evaluation.summary import RunSummary

    return RunSummary(
        model=model,
        split="test",
        cards=30,
        check_pass_rate=checks,
        failures_per_check={},
        empty_share=0.0,
        p50_latency_seconds=p95 / 2,
        p95_latency_seconds=p95,
        cost_per_card_usd=cost,
        cost_per_season_usd=cost * 1000,
        judged=30 if judged else 0,
        supported_share=supported if judged else None,
        contradicted_claims=0 if judged else None,
        category_agreement=1.0 if judged else None,
        empty_right_share=None,
        inflection_errors=0 if judged else None,
        group=("v1", "alert_summary@3"),
    )


def test_top_three_by_checks_and_latency():
    from app.alerts.evaluation.summary import top_three

    runs = [
        run_of("a", checks=0.90, p95=1.0),
        run_of("b", checks=1.0, p95=3.0),
        run_of("c", checks=1.0, p95=2.0),
        run_of("d", checks=0.97, p95=0.5),
        run_of("e", checks=0.97, p95=0.4),
        run_of("f", checks=None, p95=0.1),
    ]
    assert [run.model for run in top_three(runs)] == ["c", "b", "e"]


def test_pass_rule_and_cheapest_passing_model():
    from app.alerts.evaluation.summary import choose, passes

    boundary = run_of("edge", checks=0.95, supported=0.95, p95=4.0)
    assert passes(boundary)
    assert not passes(run_of("x", checks=0.949))
    assert not passes(run_of("x", supported=0.949))
    assert not passes(run_of("x", p95=4.01))
    assert not passes(run_of("x", judged=False))
    assert not passes(run_of("x", checks=None))

    runs = [
        run_of("pricey", cost=0.003),
        run_of("cheap", cost=0.001),
        run_of("cheaper-but-failing", cost=0.0005, supported=0.9),
        run_of("unjudged", cost=0.0001, judged=False),
    ]
    assert choose(runs) == "cheap"
    assert choose([run_of("x", supported=0.5), run_of("y", p95=9.0)]) is None
    assert choose([]) is None


def test_the_test_summary_names_the_judged_three_and_the_verdict(tmp_path):
    for i, checks in enumerate((1.0, 0.9, 0.95, 0.8)):
        cards = [card() for _ in range(round(checks * 20))] + [
            card("rejected", "names") for _ in range(20 - round(checks * 20))
        ]
        write_run(tmp_path, f"m{i}/model", cards=cards)

    result = CliRunner().invoke(
        app,
        ["summary", "--split", "test", "--results-dir", str(tmp_path)],
        obj=EvaluationCliDeps(engine=None, clock=FixedClock(NOW)),
    )

    assert "judge: m0/model, m2/model, m1/model" in result.stdout
    assert "not judged yet" in result.stdout
