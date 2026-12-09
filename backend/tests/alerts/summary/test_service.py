import logging
import threading
import time

import pytest

from app.alerts.schemas import ManagerRef
from app.alerts.summary import service
from app.alerts.summary.service import summarise_breaking, summarise_card, summarise_slot
from app.corroboration.schemas import PlayerRef
from tests.alerts.helpers import SEASON, corroboration, listed, report
from tests.alerts.summary.fakes import BySurname, FakeSummaryWriter, RecordingTracer, runtime

GOOD = "Saka wypada z urazem kostki."


def card(name: str = "Saka", fpl_id: int = 1, **overrides):
    player = PlayerRef(SEASON, fpl_id, name, "Arsenal")
    value = corroboration(player, anchor_x_id=100 + fpl_id, event_type="out", **overrides)
    value = value.__class__(**{**value.__dict__, "trace_id": f"corr-{fpl_id}"})
    return report(listed(player, managers=(ManagerRef("Jan Kowalski", "Kowalski FC"),)), value)


def test_a_clean_line_is_generated_with_usage_and_trace():
    writer = FakeSummaryWriter(GOOD)
    # the line must pass the checks: it names no number and no unknown name
    attempt = summarise_card(runtime(writer), card(), 1, "t-1")
    assert attempt.outcome == "generated" and attempt.line == GOOD
    assert (attempt.input_tokens, attempt.output_tokens, attempt.cost_usd) == (10, 5, 0.001)
    assert attempt.model == "fake/model" and attempt.prompt_version.startswith("alert_summary@")
    assert attempt.trace_id == "t-1" and attempt.latency_seconds is not None
    assert attempt.failed_check is None and attempt.attempt == 1


def test_an_empty_line_is_empty_and_not_retried():
    writer = FakeSummaryWriter("", GOOD)
    summary = summarise_slot(runtime(writer), card(), "t-1")
    assert summary.line is None
    assert [a.outcome for a in summary.attempts] == ["empty"]
    assert len(writer.calls) == 1


def test_a_rejected_line_names_the_first_failed_check():
    attempt = summarise_card(runtime(FakeSummaryWriter("Wypada na 9 tygodni.")), card(), 1, None)
    assert (attempt.outcome, attempt.failed_check) == ("rejected", "numbers")
    assert attempt.line == "Wypada na 9 tygodni."


def test_an_exception_becomes_a_failed_attempt():
    attempt = summarise_card(runtime(FakeSummaryWriter(RuntimeError("down"))), card(), 1, None)
    assert attempt.outcome == "failed" and attempt.line is None


def test_slot_retries_once_after_failed_or_rejected():
    for first in (RuntimeError("down"), "Wypada na 9 tygodni."):
        writer = FakeSummaryWriter(first, GOOD)
        summary = summarise_slot(runtime(writer), card(), "t-1")
        assert len(writer.calls) == 2
        assert [a.attempt for a in summary.attempts] == [1, 2]
        assert summary.attempts[1].outcome == "generated"
        assert summary.line == GOOD


def test_slot_has_no_line_when_both_attempts_fail():
    writer = FakeSummaryWriter("Wypada na 9 tygodni.", RuntimeError("down"), GOOD)
    summary = summarise_slot(runtime(writer), card(), None)
    assert len(writer.calls) == 2
    assert summary.line is None
    assert [a.outcome for a in summary.attempts] == ["rejected", "failed"]


def test_slot_makes_no_call_when_stopped_or_for_a_card_without_a_group():
    stop = threading.Event()
    stop.set()
    writer = FakeSummaryWriter(GOOD)
    assert summarise_slot(runtime(writer, stop_event=stop), card(), None) is None
    other = card()
    object.__setattr__(other.corroboration.anchor, "event_type", "unknown")
    assert summarise_slot(runtime(writer), other, None) is None
    assert writer.calls == []


def test_breaking_drops_summaries_after_the_limit_without_retry():
    release = threading.Event()
    writer = BySurname({"Saka": GOOD, "Odegaard": release})
    reports = [card("Saka", 1), card("Odegaard", 2)]
    started = time.perf_counter()
    result = summarise_breaking(runtime(writer, breaking_limit_seconds=0.1), reports)
    elapsed = time.perf_counter() - started
    release.set()
    assert elapsed < 1.0
    by_name = {r.listed.player.web_name: r.summary for r in result}
    assert by_name["Saka"].line == GOOD
    assert by_name["Odegaard"].line is None
    assert [a.outcome for a in by_name["Odegaard"].attempts] == ["timeout"]
    assert len(writer.calls) == 2
    assert by_name["Odegaard"].attempts[0].latency_seconds == pytest.approx(0.1)


def test_a_breaking_card_finishing_after_the_limit_traces_only_its_timeout():
    tracer = RecordingTracer()
    release = threading.Event()
    writer = BySurname({"Saka": GOOD, "Odegaard": release})
    summarise_breaking(
        runtime(writer, tracer, breaking_limit_seconds=0.1), [card("Saka", 1), card("Odegaard", 2)]
    )
    release.set()
    for thread in writer.threads:
        thread.join(timeout=5)

    late = [score for score in tracer.scores if "player=2" in score[3]]
    assert [(score[0], score[2]) for score in late] == [("span-trace", "timeout")]
    assert len(tracer.generations) == 2


def test_breaking_limit_is_the_smaller_of_the_limit_and_the_time_to_the_deadline():
    release = threading.Event()
    writer = BySurname({"Saka": release})
    started = time.perf_counter()
    result = summarise_breaking(
        runtime(writer, breaking_limit_seconds=30), [card("Saka", 1)], time_left_seconds=0.1
    )
    release.set()
    assert time.perf_counter() - started < 1.0
    assert result[0].summary.attempts[0].outcome == "timeout"
    assert result[0].summary.attempts[0].latency_seconds == pytest.approx(0.1)


def test_breaking_leaves_a_card_without_a_group_alone():
    plain = card("Saka", 1)
    object.__setattr__(plain.corroboration.anchor, "event_type", "unknown")
    writer = FakeSummaryWriter(GOOD)
    assert summarise_breaking(runtime(writer), [plain]) == [plain]
    assert writer.calls == []


def test_an_exception_never_leaves_the_summary_step(monkeypatch):
    broken = runtime(FakeSummaryWriter(RuntimeError("down"), RuntimeError("down")))
    summary = summarise_slot(broken, card(), None)
    assert [a.outcome for a in summary.attempts] == ["failed", "failed"]

    def boom(*args, **kwargs):
        raise RuntimeError("check bug")

    monkeypatch.setattr(service, "run_checks", boom)
    attempt = summarise_card(runtime(FakeSummaryWriter(GOOD)), card(), 1, None)
    assert attempt.outcome == "failed"

    monkeypatch.setattr(service, "card_input", boom)
    failed = summarise_slot(runtime(FakeSummaryWriter(GOOD)), card(), None)
    assert [a.outcome for a in failed.attempts] == ["failed", "failed"]
    in_breaking = summarise_breaking(runtime(FakeSummaryWriter(GOOD)), [card()])
    assert in_breaking[0].summary.attempts[0].outcome == "failed"

    monkeypatch.setattr(service, "eligible", boom)
    assert summarise_slot(runtime(FakeSummaryWriter(GOOD)), card(), None) is None
    untouched = card()
    assert summarise_breaking(runtime(FakeSummaryWriter(GOOD)), [untouched]) == [untouched]


def test_a_failing_tracer_never_fails_the_step():
    class Broken(RecordingTracer):
        def generation(self, **kwargs):
            raise RuntimeError("tracing down")

    attempt = summarise_card(runtime(FakeSummaryWriter(GOOD), Broken()), card(), 1, "t")
    assert attempt.outcome == "generated"


def test_every_call_is_traced_with_its_check_score():
    tracer = RecordingTracer()
    writer = FakeSummaryWriter("Wypada na 9 tygodni.", GOOD)
    summarise_slot(runtime(writer, tracer), card("Saka", 1), "corr-1")
    assert [g["trace_id"] for g in tracer.generations] == ["corr-1", "corr-1"]
    assert tracer.generations[0]["output"] == "Wypada na 9 tygodni."
    assert tracer.generations[0]["model"] == "fake/model"
    assert tracer.generations[0]["usage"].input_tokens == 10
    assert [(s[0], s[1], s[2]) for s in tracer.scores] == [
        ("corr-1", "alert-summary-check", "rejected"),
        ("corr-1", "alert-summary-check", "generated"),
    ]
    assert "check=numbers" in tracer.scores[0][3] and "attempt=1" in tracer.scores[0][3]
    assert "player=1" in tracer.scores[0][3]


def test_breaking_traces_one_span_and_every_card_in_its_trace():
    tracer = RecordingTracer()
    writer = BySurname({"Saka": GOOD, "Odegaard": ""})
    summarise_breaking(runtime(writer, tracer), [card("Saka", 1), card("Odegaard", 2)])
    assert [span["name"] for span in tracer.spans] == ["breaking-alert-summary"]
    assert {g["trace_id"] for g in tracer.generations} == {"span-trace"}
    assert len(tracer.generations) == 2
    assert {s[0] for s in tracer.scores} == {"span-trace"}
    assert {s[2] for s in tracer.scores} == {"generated", "empty"}
    assert tracer.spans[0]["outputs"]


def test_logs_name_outcome_and_check_never_the_line(caplog):
    caplog.set_level(logging.INFO)
    rejected = "Wypada po faulu Rodriego Kowalskiego."
    summarise_card(runtime(FakeSummaryWriter(rejected)), card(), 1, None)
    summarise_card(runtime(FakeSummaryWriter(RuntimeError("Jan Kowalski secret"))), card(), 1, None)
    assert "rejected" in caplog.text and "check=names" in caplog.text
    assert "failed" in caplog.text and "RuntimeError" in caplog.text
    for forbidden in ("Rodriego", "Kowalski", "secret", "Jan"):
        assert forbidden not in caplog.text
