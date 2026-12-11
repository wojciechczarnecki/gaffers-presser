from typer.testing import CliRunner

from app.alerts.evaluation.cases import SummaryCase, write_cases
from app.alerts.evaluation.cli import EvaluationCliDeps, app
from tests.corroboration.helpers import NOW
from tests.delivery.fakes import FixedClock

EVENTS = ["out", "doubt", "benched", "available", "confirmed_starter"]


def case(i: int, split: str) -> SummaryCase:
    return SummaryCase(
        id=f"{split}-{i}",
        split=split,
        gameweek=6 if split == "dev" else 10,
        event_type=EVENTS[i % 5],
        player_name="Saka",
        club="Arsenal",
        posts=[],
    )


def invoke(*args, engine=None):
    deps = EvaluationCliDeps(engine=engine, clock=FixedClock(NOW))
    return CliRunner().invoke(app, list(args), obj=deps)


def test_check_set_passes_for_a_full_set(tmp_path):
    path = tmp_path / "cases.jsonl"
    write_cases(path, [case(i, "dev") for i in range(12)] + [case(i, "test") for i in range(25)])

    result = invoke("check-set", "--cases", str(path))

    assert result.exit_code == 0, result.stderr
    assert "set ok" in result.stdout and "dev: 12" in result.stdout and "test: 25" in result.stdout


def test_check_set_fails_on_a_small_split_or_a_missing_category(tmp_path):
    path = tmp_path / "cases.jsonl"
    write_cases(
        path, [case(i, "dev") for i in range(11)] + [case(i * 5, "test") for i in range(30)]
    )

    result = invoke("check-set", "--cases", str(path))

    assert result.exit_code == 1
    assert "dev split: 11 cases" in result.stderr
    assert "the test split has no doubt case" in result.stderr


def test_check_set_fails_without_a_file(tmp_path):
    result = invoke("check-set", "--cases", str(tmp_path / "missing.jsonl"))
    assert result.exit_code == 1 and "does not exist" in result.stderr


def test_build_set_needs_a_database_and_refuses_to_overwrite(tmp_path):
    path = tmp_path / "cases.jsonl"
    path.write_text("")
    assert invoke("build-set", "--output", str(path)).exit_code == 1
    refused = invoke("build-set", "--output", str(path), engine=object())
    assert refused.exit_code == 1 and "--force" in refused.stderr
