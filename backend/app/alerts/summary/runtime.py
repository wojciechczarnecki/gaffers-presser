import threading

from app.alerts.summary.config import summary_chat_model
from app.alerts.summary.service import SummaryRuntime
from app.alerts.summary.tracing import make_summary_tracer
from app.alerts.summary.writer import build_summary_writer
from app.core.clock import Clock, StopAwareClock
from app.llm.chat import LlmConfig
from app.llm.pricing import load_prices
from app.llm.structured import StructuredCaller
from app.llm.tracing import TracingConfig


def build_summary_runtime(
    config: LlmConfig,
    tracing: TracingConfig | None,
    stop_event: threading.Event,
    clock: Clock | None = None,
) -> SummaryRuntime:
    caller = StructuredCaller.from_spec(
        summary_chat_model(config), load_prices(), clock or StopAwareClock(stop_event)
    )
    # one retry is the service's own fresh call, so the caller makes a single attempt
    caller.attempts = 1
    caller.stop_event = stop_event
    return SummaryRuntime(
        writer=build_summary_writer(caller),
        tracer=make_summary_tracer(tracing),
        stop_event=stop_event,
    )
