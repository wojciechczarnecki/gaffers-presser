import logging
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace

from app.alerts.render import GROUP_ORDER, load_template
from app.alerts.schemas import CardSummary, PlayerReport, SummaryAttempt, SummaryOutcome
from app.alerts.summary.card import SummaryInput, card_input, check_context
from app.alerts.summary.checks import run_checks
from app.alerts.summary.tracing import SummaryTracer
from app.alerts.summary.writer import PROMPT_VERSION, SummaryWriter, human_message

logger = logging.getLogger(__name__)

BREAKING_LIMIT_SECONDS = 5.0
BREAKING_WORKERS = 6
SCORE_NAME = "alert-summary-check"
BREAKING_SPAN = "breaking-alert-summary"
MAX_SLOT_ATTEMPTS = 2


@dataclass(frozen=True)
class SummaryRuntime:
    writer: SummaryWriter
    tracer: SummaryTracer
    clubs: frozenset[str] = frozenset()
    stop_event: threading.Event = field(default_factory=threading.Event)
    breaking_limit_seconds: float = BREAKING_LIMIT_SECONDS

    @property
    def model(self) -> str:
        return self.writer.model


def eligible(report: PlayerReport) -> bool:
    result = report.corroboration
    return (
        result.anchor is not None
        and result.grade is not None
        and result.anchor.event_type in GROUP_ORDER
    )


def _attempt(
    report: PlayerReport,
    runtime: SummaryRuntime,
    number: int,
    outcome: SummaryOutcome,
    *,
    line: str | None = None,
    failed_check: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cost_usd: float | None = None,
    latency_seconds: float | None = None,
    trace_id: str | None = None,
) -> SummaryAttempt:
    player = report.listed.player
    return SummaryAttempt(
        player_season=player.season,
        player_fpl_id=player.fpl_id,
        attempt=number,
        line=line,
        outcome=outcome,
        failed_check=failed_check,
        model=runtime.model,
        prompt_version=PROMPT_VERSION,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
        latency_seconds=latency_seconds,
        trace_id=trace_id,
    )


def _trace(runtime: SummaryRuntime, attempt: SummaryAttempt, item: SummaryInput | None, usage):
    try:
        runtime.tracer.generation(
            model=runtime.model,
            input=human_message(item) if item is not None else "",
            output=attempt.line,
            usage=usage,
            cost_usd=attempt.cost_usd,
            latency_seconds=attempt.latency_seconds,
            error_class="SummaryFailed" if attempt.outcome == "failed" else None,
            trace_id=attempt.trace_id,
        )
        if attempt.trace_id is not None:
            comment = (
                f"check={attempt.failed_check or '-'}; player={attempt.player_fpl_id};"
                f" attempt={attempt.attempt}"
            )
            runtime.tracer.score(attempt.trace_id, SCORE_NAME, attempt.outcome, comment)
    except Exception as exc:
        logger.error("alert summary tracing failed: %s", type(exc).__name__)


def summarise_card(
    runtime: SummaryRuntime,
    report: PlayerReport,
    number: int,
    trace_id: str | None,
    abandoned: threading.Event | None = None,
) -> SummaryAttempt:
    started = time.perf_counter()
    item = None
    usage = None
    try:
        label = load_template()["category"][report.corroboration.anchor.event_type]  # type: ignore[union-attr]
        item = card_input(report, label)
        if item is None:
            raise ValueError("no card")
        reply = runtime.writer.run(item)
        usage = reply.usage
        latency = time.perf_counter() - started
        common = {
            "input_tokens": reply.usage.input_tokens,
            "output_tokens": reply.usage.output_tokens,
            "cost_usd": reply.cost_usd,
            "latency_seconds": latency,
            "trace_id": trace_id,
        }
        line = reply.parsed.line
        if not line:
            attempt = _attempt(report, runtime, number, "empty", **common)
        else:
            failed = run_checks(line, check_context(item, runtime.clubs))
            if failed is None:
                attempt = _attempt(report, runtime, number, "generated", line=line, **common)
            else:
                attempt = _attempt(
                    report, runtime, number, "rejected", line=line, failed_check=failed, **common
                )
    except Exception as exc:
        attempt = _attempt(
            report,
            runtime,
            number,
            "failed",
            latency_seconds=time.perf_counter() - started,
            trace_id=trace_id,
        )
        logger.warning(
            "alert summary failed: player=%d attempt=%d error=%s",
            attempt.player_fpl_id,
            number,
            type(exc).__name__,
        )
    else:
        if attempt.outcome == "rejected":
            logger.warning(
                "alert summary rejected: player=%d attempt=%d check=%s",
                attempt.player_fpl_id,
                number,
                attempt.failed_check,
            )
    if abandoned is None or not abandoned.is_set():
        _trace(runtime, attempt, item, usage)
    return attempt


def _summary(attempts: Sequence[SummaryAttempt]) -> CardSummary:
    last = attempts[-1]
    return CardSummary(last.line if last.outcome == "generated" else None, tuple(attempts))


def summarise_slot(
    runtime: SummaryRuntime, report: PlayerReport, trace_id: str | None
) -> CardSummary | None:
    try:
        if runtime.stop_event.is_set() or not eligible(report):
            return None
        attempts: list[SummaryAttempt] = []
        for number in range(1, MAX_SLOT_ATTEMPTS + 1):
            if number > 1 and runtime.stop_event.is_set():
                break
            attempts.append(summarise_card(runtime, report, number, trace_id))
            if attempts[-1].outcome in ("generated", "empty"):
                break
        return _summary(attempts) if attempts else None
    except Exception as exc:
        logger.error("alert summary step failed: %s", type(exc).__name__)
        return None


def summarise_breaking(
    runtime: SummaryRuntime, reports: list[PlayerReport], time_left_seconds: float | None = None
) -> list[PlayerReport]:
    try:
        return _summarise_breaking(runtime, reports, time_left_seconds)
    except Exception as exc:
        logger.error("alert summary step failed: %s", type(exc).__name__)
        return reports


def _summarise_breaking(
    runtime: SummaryRuntime, reports: list[PlayerReport], time_left_seconds: float | None
) -> list[PlayerReport]:
    cards = [report for report in reports if eligible(report)]
    if not cards or runtime.stop_event.is_set():
        return reports
    limit = runtime.breaking_limit_seconds
    if time_left_seconds is not None:
        limit = min(limit, time_left_seconds)
    limit = max(limit, 0.0)
    players = [report.listed.player.fpl_id for report in cards]
    with runtime.tracer.span(BREAKING_SPAN, {"players": players}) as span:
        trace_id = span.trace_id
        pool = ThreadPoolExecutor(max_workers=min(len(cards), BREAKING_WORKERS))
        # a card still running after the limit is dropped, so it must not trace a late result
        abandoned = threading.Event()
        futures = {
            pool.submit(summarise_card, runtime, report, 1, trace_id, abandoned): report
            for report in cards
        }
        done, _ = wait(futures, timeout=limit)
        abandoned.set()
        pool.shutdown(wait=False, cancel_futures=True)
        summaries: dict[int, CardSummary] = {}
        for future, report in futures.items():
            if future in done and future.exception() is None:
                attempt = future.result()
            else:
                attempt = _attempt(
                    report, runtime, 1, "timeout", latency_seconds=limit, trace_id=trace_id
                )
                logger.warning("alert summary timeout: player=%d attempt=1", attempt.player_fpl_id)
                _trace(runtime, attempt, None, None)
            summaries[report.listed.player.fpl_id] = _summary([attempt])
        span.update(output={"outcomes": {k: v.attempts[0].outcome for k, v in summaries.items()}})
    return [
        replace(report, summary=summaries[report.listed.player.fpl_id])
        if report.listed.player.fpl_id in summaries
        else report
        for report in reports
    ]
