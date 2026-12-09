import logging
from unittest.mock import MagicMock

from app.llm.structured import Usage
from app.llm.tracing import LangfuseGenerationTracer, NullGenerationTracer


def _tracer(client: MagicMock) -> LangfuseGenerationTracer:
    return LangfuseGenerationTracer(client, label="test", generation_name="gen")


def _generation(tracer, **extra):
    tracer.generation(
        model="m/x",
        input="in",
        output="out",
        usage=Usage(3, 2),
        cost_usd=0.1,
        **extra,
    )


def test_a_generation_with_a_trace_id_joins_that_trace():
    client = MagicMock()
    _generation(_tracer(client), trace_id="t-1")
    kwargs = client.start_observation.call_args.kwargs
    assert kwargs["trace_context"] == {"trace_id": "t-1"}
    assert kwargs["name"] == "gen"


def test_a_generation_without_a_trace_id_has_no_trace_context():
    client = MagicMock()
    _generation(_tracer(client))
    assert "trace_context" not in client.start_observation.call_args.kwargs


def test_score_creates_a_categorical_score_on_the_trace():
    client = MagicMock()
    _tracer(client).score("t-1", "alert-summary-check", "rejected", "check=names")
    client.create_score.assert_called_once_with(
        trace_id="t-1",
        name="alert-summary-check",
        value="rejected",
        data_type="CATEGORICAL",
        comment="check=names",
    )


def test_a_failing_score_is_logged_by_class_name_and_swallowed(caplog):
    client = MagicMock()
    client.create_score.side_effect = RuntimeError("secret detail")
    with caplog.at_level(logging.ERROR):
        _tracer(client).score("t-1", "n", "v", "c")
    assert "RuntimeError" in caplog.text
    assert "secret detail" not in caplog.text


def test_the_null_tracer_scores_nothing():
    assert NullGenerationTracer().score("t", "n", "v", "c") is None
    assert NullGenerationTracer().generation(trace_id="t") is None
