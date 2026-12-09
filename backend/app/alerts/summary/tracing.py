from langfuse import Langfuse

from app.llm.tracing import (
    GenerationTracer,
    LangfuseGenerationTracer,
    NullGenerationTracer,
    TracingConfig,
    make_generation_tracer,
)

SummaryTracer = GenerationTracer
NULL_SUMMARY_TRACER = NullGenerationTracer()


class LangfuseSummaryTracer(LangfuseGenerationTracer):
    def __init__(self, client: Langfuse) -> None:
        super().__init__(client, label="alert summary", generation_name="alert-summary")


def make_summary_tracer(tracing: TracingConfig | None) -> SummaryTracer:
    return make_generation_tracer(
        tracing, "alert summary", LangfuseSummaryTracer, NULL_SUMMARY_TRACER
    )
