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
    write_cases,
    write_clubs,
)
from app.core.clock import Clock, SystemClock
from app.core.errors import AppError
from app.core.eval_results import write_json_atomic
from app.core.settings import load_settings
from app.db.engine import make_engine
from app.fpl.calendar import current_season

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
    make_writer: Callable[[str], object] | None = None


def _deps_from_settings() -> EvaluationCliDeps:
    try:
        engine: Engine | None = make_engine(load_settings().database_url)
    except AppError:
        engine = None  # only `build-set` needs the database
    return EvaluationCliDeps(engine=engine, clock=SystemClock())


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
