import threading

import pytest
import typer

from app.alerts.summary import runtime as summary_runtime_module
from app.alerts.summary.service import SummaryRuntime
from tests.worker.test_cli import (  # noqa: F401
    _alert_environment,
    _all_features,
    _no_extraction_variables,
)


def test_worker_stops_at_start_for_an_uncatalogued_summary_model(monkeypatch, tmp_path, capsys):
    worker_cli = _alert_environment(monkeypatch, tmp_path, ALERT_SUMMARY_MODEL="x/unknown-model")
    _all_features(monkeypatch)

    with pytest.raises(typer.Exit) as info:
        worker_cli._deps_from_settings()

    assert info.value.exit_code == 1
    err = capsys.readouterr().err
    assert "ALERT_SUMMARY_MODEL" in err and "model_settings.toml" in err
    assert "sk-sentinel-value" not in err


def test_worker_runs_with_summaries_off_when_the_value_is_empty(monkeypatch, tmp_path):
    worker_cli = _alert_environment(monkeypatch, tmp_path, ALERT_SUMMARY_MODEL="")
    _all_features(monkeypatch)

    deps = worker_cli._deps_from_settings()

    assert deps.alerts is not None and deps.alerts.make_summary is None


def test_a_catalogued_summary_model_builds_a_runtime_with_a_one_attempt_caller(
    monkeypatch, tmp_path
):
    worker_cli = _alert_environment(
        monkeypatch, tmp_path, ALERT_SUMMARY_MODEL="google/gemini-3.1-flash-lite"
    )
    _all_features(monkeypatch)

    callers = []
    build_writer = summary_runtime_module.build_summary_writer

    def recording_writer(caller):
        callers.append(caller)
        return build_writer(caller)

    monkeypatch.setattr(summary_runtime_module, "build_summary_writer", recording_writer)

    deps = worker_cli._deps_from_settings()
    stop = threading.Event()
    runtime = deps.alerts.make_summary(stop)

    assert isinstance(runtime, SummaryRuntime)
    assert runtime.model == "google/gemini-3.1-flash-lite"
    assert runtime.stop_event is stop
    # the slot retry is the service's own fresh call: the caller itself never backs off and retries
    (caller,) = callers
    assert caller.attempts == 1
    assert caller.stop_event is stop


def test_an_uncatalogued_summary_model_is_ignored_while_alerts_are_off(monkeypatch, tmp_path):
    worker_cli = _alert_environment(monkeypatch, tmp_path, ALERT_SUMMARY_MODEL="x/unknown-model")

    deps = worker_cli._deps_from_settings()

    assert deps.alerts is None
