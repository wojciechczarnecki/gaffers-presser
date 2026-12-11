import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from app.alerts.evaluation.cases import write_cases
from app.alerts.evaluation.cli import EvaluationCliDeps, app
from app.alerts.evaluation.judge import (
    JUDGE_PROMPT,
    PROMPT_VERSION,
    JudgeVerdict,
    render_judge_input,
)
from app.alerts.evaluation.runner import (
    EvaluationError,
    compute_totals,
    import_verdicts,
    judge_inputs,
    run_evaluation,
)
from tests.alerts.evaluation.test_runner import CLUBS, GOOD, case
from tests.alerts.summary.fakes import FakeSummaryWriter
from tests.delivery.fakes import FixedClock

NOW = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)


def verdict(claims=("supported",), agrees=True, empty_right=None, inflection=0) -> dict:
    return {
        "claims": [{"claim": f"c{i}", "label": label} for i, label in enumerate(claims)],
        "category_agrees": agrees,
        "empty_right": empty_right,
        "inflection_errors": inflection,
    }


def parse(**kwargs) -> JudgeVerdict:
    return JudgeVerdict.model_validate(verdict(**kwargs))


def make_run():
    cases = [case("t1"), case("t2"), case("t3"), case("t4")]
    writer = FakeSummaryWriter(GOOD, "", "Przerwa na 9 tygodni.", RuntimeError("down"))
    return cases, run_evaluation(cases, writer, CLUBS, "test", "fake/model", NOW, 20)


def test_the_judge_prompt_is_versioned():
    assert PROMPT_VERSION == f"alert_summary_judge@{JUDGE_PROMPT.version}"
    assert "supported" in JUDGE_PROMPT.text and "empty_right" in JUDGE_PROMPT.text


def test_a_verdict_must_have_a_boolean_for_an_empty_line_and_none_otherwise():
    assert parse(claims=(), empty_right=False).empty_right is False
    for bad in (
        verdict(claims=(), empty_right=None),
        verdict(claims=("supported",), empty_right=True),
        verdict(inflection=-1),
        verdict(claims=("maybe",)),
        {**verdict(), "inflection_errors": 1.5},
        {**verdict(), "inflection_errors": True},
        {**verdict(), "why": "x"},
    ):
        with pytest.raises(ValidationError):
            JudgeVerdict.model_validate(bad)


def test_the_judge_input_is_the_card_and_the_line_with_no_model_name():
    cases, data = make_run()
    inputs = judge_inputs(data, cases)

    assert sorted(inputs) == ["t1", "t2"]  # the generated and the empty line only
    assert "# Card" in inputs["t1"] and "Saka is out for 3 weeks" in inputs["t1"]
    assert f"# Line to check\n{GOOD}" in inputs["t1"]
    assert "# Line to check\n(empty)" in inputs["t2"]
    assert "# Glossary" not in inputs["t1"]
    assert "fake/model" not in inputs["t1"]


def test_importing_verdicts_adds_the_judged_totals_and_the_judge_header():
    cases, data = make_run()
    data["header"] = {"judge": None}
    verdicts = {
        "t1": parse(claims=("supported", "supported", "unsupported", "contradicted"), inflection=2),
        "t2": parse(claims=(), empty_right=True),
    }

    import_verdicts(data, verdicts, "claude-opus-5-5 (session)")

    totals = data["totals"]
    assert totals["judged"] == 2
    assert totals["supported_share"] == pytest.approx(2 / 4)
    assert totals["contradicted_claims"] == 1
    assert totals["category_agreement"] == 1.0
    assert totals["empty_right_share"] == 1.0
    assert totals["inflection_errors"] == 2
    assert data["judge_model"] == "claude-opus-5-5 (session)"
    assert data["judge_prompt_version"] == PROMPT_VERSION
    assert data["header"]["judge"] == "claude-opus-5-5 (session)"


def test_a_missing_extra_or_misfitting_verdict_is_refused():
    cases, data = make_run()
    with pytest.raises(EvaluationError, match="no verdict for: t2"):
        import_verdicts(data, {"t1": parse()}, "j")
    with pytest.raises(EvaluationError, match="not judged: t3"):
        import_verdicts(
            data, {"t1": parse(), "t2": parse(claims=(), empty_right=True), "t3": parse()}, "j"
        )
    with pytest.raises(EvaluationError, match="does not fit"):
        import_verdicts(data, {"t1": parse(claims=(), empty_right=True), "t2": parse()}, "j")


def test_category_agreement_counts_the_lines_that_were_not_empty():
    cards = [
        {"outcome": "generated", "failed_check": None, "latency_seconds": 1, "cost_usd": None,
         "verdict": verdict(agrees=False)},
        {"outcome": "generated", "failed_check": None, "latency_seconds": 1, "cost_usd": None,
         "verdict": verdict(agrees=True)},
        {"outcome": "empty", "failed_check": None, "latency_seconds": 1, "cost_usd": None,
         "verdict": verdict(claims=(), empty_right=False)},
    ]  # fmt: skip
    totals = compute_totals(cards, None)
    assert totals["category_agreement"] == 0.5
    assert totals["empty_right_share"] == 0.0


def test_the_cli_exports_inputs_and_imports_verdicts(tmp_path):
    cases, data = make_run()
    cases_path = tmp_path / "cases.jsonl"
    write_cases(cases_path, cases)
    run = tmp_path / "run.json"
    run.write_text(json.dumps(data))
    deps = EvaluationCliDeps(engine=None, clock=FixedClock(NOW))
    out = tmp_path / "export" / "inputs"

    exported = CliRunner().invoke(
        app,
        ["export-judge-inputs", "--run", str(run), "--out", str(out), "--cases", str(cases_path)],
        obj=deps,
    )
    assert exported.exit_code == 0, exported.stderr
    assert sorted(p.name for p in out.iterdir()) == ["judge-prompt.md", "t1.md", "t2.md"]
    assert (out / "judge-prompt.md").read_text() == JUDGE_PROMPT.text
    again = CliRunner().invoke(
        app, ["export-judge-inputs", "--run", str(run), "--out", str(out)], obj=deps
    )
    assert again.exit_code == 1 and "not empty" in again.stderr

    verdicts = tmp_path / "verdicts"
    verdicts.mkdir()
    (verdicts / "t1.json").write_text(json.dumps(verdict(claims=("supported",))))
    (verdicts / "t2.json").write_text(json.dumps(verdict(claims=(), empty_right=True)))
    imported = CliRunner().invoke(
        app,
        ["import-judge", "--run", str(run), "--verdicts", str(verdicts), "--judge-model", "j"],
        obj=deps,
    )
    assert imported.exit_code == 0, imported.stderr
    result = json.loads(run.read_text())
    assert result["judge_model"] == "j" and result["totals"]["supported_share"] == 1.0
    repeated = CliRunner().invoke(
        app,
        ["import-judge", "--run", str(run), "--verdicts", str(verdicts), "--judge-model", "j"],
        obj=deps,
    )
    assert repeated.exit_code == 1 and "--force" in repeated.stderr

    (verdicts / "t1.json").write_text('{"claims": []}')
    bad = CliRunner().invoke(
        app,
        ["import-judge", "--run", str(run), "--verdicts", str(verdicts),
         "--judge-model", "j", "--force"],
        obj=deps,
    )  # fmt: skip
    assert bad.exit_code == 1 and "t1.json is not a valid verdict" in bad.stderr


def test_render_judge_input_marks_an_empty_line():
    _, data = make_run()
    item = case("t1").to_input("🔴 Nie zagra")
    assert render_judge_input(item, "").endswith("# Line to check\n(empty)")
