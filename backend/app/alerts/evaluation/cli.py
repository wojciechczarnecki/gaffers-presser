from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import typer
from sqlalchemy import Engine
from sqlmodel import Session

from app.alerts.evaluation.building import build_set
from app.alerts.evaluation.cases import (
    CLUBS_PATH,
    DEFAULT_CASES_PATH,
    META_PATH,
    composition,
    composition_problems,
    load_cases,
    load_clubs,
    load_meta,
    write_cases,
    write_clubs,
)
from app.alerts.evaluation.runner import (
    EvaluationError,
    default_result_path,
    format_totals,
    run_evaluation,
    write_result,
)
from app.alerts.summary.config import summary_chat_model
from app.alerts.summary.writer import SummaryWriter, build_summary_writer
from app.core.clock import Clock, SystemClock
from app.core.errors import AppError, ConfigError
from app.core.eval_results import (
    ResultExistsError,
    check_new_result,
    make_header,
    write_json_atomic,
)
from app.core.settings import load_settings
from app.db.engine import make_engine
from app.fpl.calendar import current_season
from app.llm.chat import single_model_config
from app.llm.models import reasoning_effort_of
from app.llm.pricing import load_prices
from app.llm.settings import LlmSettings, load_llm_settings
from app.llm.structured import StructuredCaller

SEED = 20261209

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Evaluation of the alert summary: set building, runs, judge exchange and the summary.",
)


@app.callback()
def _callback() -> None:
    # Keeps `app` a multi-command group whatever the number of commands.
    pass


def fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(1)


@dataclass(frozen=True)
class EvaluationCliDeps:
    engine: Engine | None
    clock: Clock
    make_writer: Callable[[str], SummaryWriter] | None = None


def _writer(settings: LlmSettings, clock: Clock, model: str) -> SummaryWriter:
    if settings.openrouter_api_key is None:
        raise ConfigError("OPENROUTER_API_KEY is not set")
    config = single_model_config(settings.openrouter_api_key, model)
    caller = StructuredCaller.from_spec(summary_chat_model(config), load_prices(), clock)
    caller.attempts = 1
    return build_summary_writer(caller)


def _deps_from_settings() -> EvaluationCliDeps:
    try:
        settings = load_llm_settings(LlmSettings)
    except ConfigError as exc:
        raise fail(str(exc)) from None
    try:
        engine: Engine | None = make_engine(load_settings().database_url)
    except AppError:
        engine = None  # only `build-set` needs the database
    clock = SystemClock()
    return EvaluationCliDeps(
        engine=engine, clock=clock, make_writer=lambda model: _writer(settings, clock, model)
    )


def get_deps(ctx: typer.Context) -> EvaluationCliDeps:
    if ctx.obj is None:  # tests inject their own
        ctx.obj = _deps_from_settings()
    return ctx.obj


def parse_gameweeks(value: str) -> list[int]:
    try:
        first, _, last = value.partition("-")
        start, end = int(first), int(last or first)
    except ValueError:
        raise fail("--gameweeks must look like 6-14") from None
    if start < 1 or end < start:
        raise fail("--gameweeks must look like 6-14")
    return list(range(start, end + 1))


def echo_composition(cases) -> None:
    counts = composition(cases)
    typer.echo(
        f"cases: {sum(counts['split'].values())}  "
        + "  ".join(f"{split}: {n}" for split, n in sorted(counts["split"].items()))
    )
    for key, n in sorted(counts["event_type"].items()):
        typer.echo(f"  {key}: {n}")
    for key, n in sorted(counts["strata"].items()):
        typer.echo(f"  {key}: {n}")


@app.command(
    name="build-set",
    help="Build evaluation set v1 from the sent alerts in the database (read-only).",
)
def build_set_command(
    ctx: typer.Context,
    gameweeks: Annotated[str, typer.Option("--gameweeks", help="Range, e.g. 6-14.")] = "6-14",
    output: Annotated[Path, typer.Option("--output", help="The cases file.")] = DEFAULT_CASES_PATH,
    force: Annotated[bool, typer.Option("--force", help="Replace an existing set.")] = False,
) -> None:
    deps = get_deps(ctx)
    if deps.engine is None:
        raise fail("DATABASE_URL must be set")
    if output.exists() and not force:
        raise fail(f"{output.name} exists; use --force to replace it")
    wanted = parse_gameweeks(gameweeks)
    with Session(deps.engine) as session:
        season = current_season(session)
    if season is None:
        raise fail("no season in the database")
    built = build_set(deps.engine, season, wanted, SEED)
    write_cases(output, built.cases)
    write_clubs(output.with_name(CLUBS_PATH.name), built.clubs)
    gameweeks_with_cards = [gw for gw, n in built.cards_by_gameweek.items() if n]
    total_cards = sum(built.cards_by_gameweek.values())
    meta = {
        "season": season,
        "gameweeks": wanted,
        "seed": SEED,
        "built_at": deps.clock.now().isoformat(),
        "candidates": built.candidates,
        "skipped": dict(built.skipped),
        "cards_by_gameweek": {str(gw): n for gw, n in sorted(built.cards_by_gameweek.items())},
        "sent_cards": total_cards,
        "cards_per_gameweek": (
            total_cards / len(gameweeks_with_cards) if gameweeks_with_cards else 0
        ),
    }
    write_json_atomic(output.with_name(META_PATH.name), meta)
    typer.echo(f"sent cards: {total_cards}  candidates: {built.candidates}")
    typer.echo(f"skipped: {dict(built.skipped) or 'none'}")
    echo_composition(built.cases)


@app.command(help="Run a model over a split of set v1 and check every line.")
def evaluate(
    ctx: typer.Context,
    split: Annotated[str, typer.Option("--split", help="dev or test.")],
    model: Annotated[str, typer.Option("--model", help="Writer model ID.")],
    cases_path: Annotated[Path, typer.Option("--cases")] = DEFAULT_CASES_PATH,
    output: Annotated[Path | None, typer.Option("--output")] = None,
    force: Annotated[bool, typer.Option("--force", help="Overwrite an existing run file.")] = False,
) -> None:
    if split not in ("dev", "test"):
        raise fail("--split must be dev or test")
    path = output or default_result_path(split, model)
    try:
        check_new_result(path, force)
    except ResultExistsError as exc:
        raise fail(str(exc)) from None
    deps = get_deps(ctx)
    if deps.make_writer is None:
        raise fail("no writer available")
    cases = load_cases(cases_path)
    set_dir = cases_path.parent
    clubs = load_clubs(set_dir / CLUBS_PATH.name)
    meta = load_meta(set_dir / META_PATH.name)
    try:
        writer = deps.make_writer(model)
        data = run_evaluation(
            cases,
            writer,
            clubs,
            split,
            model,
            deps.clock.now(),
            meta.get("cards_per_gameweek"),
        )
    except (AppError, EvaluationError) as exc:
        raise fail(str(exc)) from None
    data["header"] = make_header(
        set_version=set_dir.name,
        model=model,
        prompt_version=data["prompt_version"],
        reasoning_effort=reasoning_effort_of(model),
        judge=None,
        now=deps.clock.now(),
    )
    write_result(path, data)
    typer.echo(format_totals(data))
    typer.echo(f"result: {path}")


@app.command(name="check-set", help="Load the set and print its composition.")
def check_set(
    cases_path: Annotated[Path, typer.Option("--cases")] = DEFAULT_CASES_PATH,
) -> None:
    if not cases_path.exists():
        raise fail(f"{cases_path} does not exist")
    cases = load_cases(cases_path)
    echo_composition(cases)
    problems = composition_problems(cases)
    for problem in problems:
        typer.echo(f"problem: {problem}", err=True)
    if problems:
        raise typer.Exit(1)
    typer.echo("set ok")


def main() -> None:
    app(prog_name="python -m app.alerts.evaluation")
