import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import typer
from sqlalchemy import Engine, text
from sqlmodel import Session

from app.alerts.backfill import backfill_cards
from app.alerts.config import AlertConfig, AlertSettings, parse_alert_config
from app.alerts.latency import format_report, has_alerts, latest_deadline_key, post_latencies
from app.alerts.schedule import (
    alert_deadlines,
    deadline_key,
    next_alert_deadline,
    parse_gameweek_range,
    resolve_slots,
)
from app.alerts.service import AlertsRuntime, build_slot_alert
from app.alerts.settlement.matches import settled_gameweeks
from app.alerts.settlement.report import build_report, ranges
from app.alerts.settlement.report import format_report as format_settlement
from app.alerts.status import alert_status
from app.alerts.store import included_origins, last_alert_as_of
from app.alerts.summary.config import load_summary_settings, resolve_summary_llm
from app.alerts.summary.runtime import build_summary_runtime
from app.alerts.summary.service import SummaryRuntime
from app.core.clock import Clock, SystemClock
from app.core.errors import AppError
from app.core.local_time import format_local, format_local_day, parse_local
from app.core.settings import load_settings, parse_league_ids
from app.corroboration.config import CorroborationSettings
from app.corroboration.runtime import build_runtime
from app.corroboration.service import CorroborationRuntime
from app.db.engine import make_engine
from app.delivery.service import DeliveryService
from app.fpl.calendar import current_season, load_calendar
from app.llm.settings import LlmSettings, load_llm_settings
from app.llm.tracing import resolve_tracing

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Pre-deadline alerts: status, latency report and preview.",
)


@app.callback()
def _callback() -> None:
    # Keeps `app` a multi-command group whatever the number of commands.
    pass


@dataclass(frozen=True)
class AlertsCliDeps:
    engine: Engine | None
    config: AlertConfig
    clock: Clock
    make_runtime: Callable[[], CorroborationRuntime]
    league_ids_raw: str = ""
    make_summary: Callable[[], SummaryRuntime | None] = lambda: None


def fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(1)


def get_deps(ctx: typer.Context) -> AlertsCliDeps:
    if ctx.obj is None:  # tests inject their own
        ctx.obj = _deps_from_settings()
    return ctx.obj


def _deps_from_settings() -> AlertsCliDeps:
    try:
        config = parse_alert_config(AlertSettings())
        corroboration_settings = load_llm_settings(CorroborationSettings)
        summary_llm = resolve_summary_llm(load_summary_settings(), load_llm_settings(LlmSettings))
        settings = load_settings()
    except AppError as exc:
        raise fail(str(exc)) from None
    clock = SystemClock()
    return AlertsCliDeps(
        engine=make_engine(settings.database_url),
        config=config,
        clock=clock,
        make_runtime=lambda: build_runtime(corroboration_settings, clock),
        league_ids_raw=settings.fpl_league_ids,
        make_summary=(
            (
                lambda: build_summary_runtime(
                    summary_llm, resolve_tracing(corroboration_settings), threading.Event(), clock
                )
            )
            if summary_llm is not None
            else lambda: None
        ),
    )


def db_engine(deps: AlertsCliDeps) -> Engine:
    if deps.engine is None:
        raise fail("DATABASE_URL must be set")
    return deps.engine


@app.command(help="Show the current alert deadline, the next slot and the last alert.")
def status(ctx: typer.Context) -> None:
    deps = get_deps(ctx)
    state = alert_status(db_engine(deps), deps.config, deps.clock.now())
    if state.deadline is None:
        typer.echo("Alert deadline: none upcoming")
    else:
        kind = "rehearsal" if state.deadline.rehearsal else "real"
        typer.echo(
            f"Alert deadline: {state.deadline.key} ({kind})"
            f"  {format_local(state.deadline.deadline_at)} Europe/Warsaw"
        )
    if state.next_slot_at is not None:
        typer.echo(f"Next slot: {state.next_slot_kind} {format_local_day(state.next_slot_at)}")
    elif state.breaking_until is not None:
        typer.echo(f"Next slot: none, breaking until {format_local_day(state.breaking_until)}")
    else:
        typer.echo("Next slot: none")
    if state.last is None:
        typer.echo("Last alert: never")
    else:
        typer.echo(
            f"Last alert: {state.last.kind} {format_local(state.last.recorded_at)}"
            f" {state.last.status}"
        )
    typer.echo(f"Failed alerts: {state.failed}")


@app.command(help="Post to inbox latency of the alerts of one deadline.")
def latency(
    ctx: typer.Context,
    gameweek: Annotated[int | None, typer.Option("--gameweek", help="Gameweek number.")] = None,
    rehearsal: Annotated[bool, typer.Option("--rehearsal", help="The latest rehearsal.")] = False,
) -> None:
    deps = get_deps(ctx)
    engine = db_engine(deps)
    if gameweek is not None and rehearsal:
        raise fail("--gameweek and --rehearsal exclude each other")
    with Session(engine) as session:
        if gameweek is not None:
            season = current_season(session)
            key = deadline_key(season, gameweek) if season is not None else None
        else:
            key = latest_deadline_key(session, rehearsal)
        if key is None or not has_alerts(session, key):
            raise fail("no alerts recorded for that deadline")
        latencies = post_latencies(session, key)
    for line in format_report(key, latencies):
        typer.echo(line)


@app.command(help="Render the alert the worker would send at a moment; sends and writes nothing.")
def preview(
    ctx: typer.Context,
    at: Annotated[str, typer.Option("--at", help="Europe/Warsaw time, YYYY-MM-DDTHH:MM.")],
    kind: Annotated[str, typer.Option("--kind", help="digest or news.")] = "digest",
    html: Annotated[
        Path | None, typer.Option("--html", help="Also write the HTML e-mail to this file.")
    ] = None,
) -> None:
    deps = get_deps(ctx)
    engine = db_engine(deps)
    if kind not in ("digest", "news"):
        raise fail("--kind must be digest or news")
    try:
        moment = parse_local(at)
    except ValueError:
        raise fail("--at must be a Europe/Warsaw time like 2026-10-04T18:00") from None
    try:
        league_ids = parse_league_ids(deps.league_ids_raw)
    except AppError as exc:
        raise fail(str(exc)) from None
    calendar = load_calendar(engine)
    deadlines = alert_deadlines(calendar.season, calendar.gameweeks, deps.config.rehearsal_deadline)
    deadline = next_alert_deadline(deadlines, moment)
    if deadline is None:
        raise fail("no deadline after that time")
    slots = resolve_slots(deps.config.slots, deadline.deadline_at).minutes
    if kind == "news" and len(slots) < 2:
        raise fail("ALERT_SLOTS has no news slot for that deadline")
    with Session(engine) as session:
        included = (
            included_origins(session, deadline.key, before=moment) if kind == "news" else set()
        )
        previous = (
            last_alert_as_of(session, deadline.key, before=moment) if kind == "news" else None
        )
    try:
        corroboration = deps.make_runtime()
    except AppError as exc:
        raise fail(str(exc)) from None
    summary = deps.make_summary()
    runtime = AlertsRuntime(
        deps.config,
        league_ids,
        DeliveryService(engine, None, deps.clock),
        corroboration,
        summary=summary,
    )
    try:
        draft = build_slot_alert(
            engine,
            runtime,
            deadline,
            kind,
            slots[0] if kind == "digest" else slots[1],
            moment,
            included,
            new_since=previous,
        )
    finally:
        corroboration.tracer.flush()
        if summary is not None:
            summary.tracer.flush()
    typer.echo(f"Alert deadline: {deadline.key}  {format_local(deadline.deadline_at)}")
    if draft.message is None:
        typer.echo("The news slot would be skipped: nothing new since the previous alert.")
        return
    typer.echo(f"Title: {draft.message.title}")
    typer.echo("")
    typer.echo(draft.message.text)
    if html is not None and draft.message.html is not None:
        html.write_text(draft.message.html, encoding="utf-8")
        typer.echo(f"HTML written to {html}")


@app.command(
    name="backfill-cards",
    help="Fill the stored cards of the alerts sent before they were stored, from their e-mails.",
)
def backfill_cards_command(ctx: typer.Context) -> None:
    result = backfill_cards(db_engine(get_deps(ctx)))
    typer.echo(f"Cards added: {result.added}")
    typer.echo(f"Cards already stored: {result.existing}")
    typer.echo(f"Cards skipped: {sum(result.skipped.values())}")
    for reason, count in sorted(result.skipped.items()):
        typer.echo(f"  {reason}: {count}")


@app.command(
    help="Settle leaks and alert cards against the real line-ups and print the accuracy report."
)
def settle(
    ctx: typer.Context,
    gameweeks: Annotated[
        str | None, typer.Option("--gameweeks", help="One gameweek or a range, e.g. 6-10.")
    ] = None,
    details: Annotated[
        bool, typer.Option("--details", help="List every wrong claim, wrong card and miss.")
    ] = False,
) -> None:
    deps = get_deps(ctx)
    engine = db_engine(deps)
    wanted: list[int] | None = None
    if gameweeks is not None:
        try:
            wanted = parse_gameweek_range(gameweeks)
        except ValueError:
            raise fail("--gameweeks must look like 6-10") from None
    with Session(engine) as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        available = settled_gameweeks(session)
        numbers = [g.gameweek for g in available]
        if wanted is not None and not set(wanted) <= set(numbers):
            missing = ranges([gw for gw in wanted if gw not in numbers])
            raise fail(
                f"gameweek(s) {missing} cannot be settled: only finished, data-checked"
                f" gameweeks of the current season with results are settled"
                f" (settled: {ranges(numbers) or 'none'})"
            )
        chosen = [g for g in available if wanted is None or g.gameweek in wanted]
        if not chosen:
            typer.echo("No settled gameweek yet: nothing to report.")
            return
        try:
            league_ids = parse_league_ids(deps.league_ids_raw)
        except AppError as exc:
            raise fail(str(exc)) from None
        season = current_season(session)
        assert season is not None
        data = build_report(session, season, league_ids, deps.config, chosen)
    for line in format_settlement(data, details):
        typer.echo(line)


def main() -> None:
    app(prog_name="python -m app.alerts")
