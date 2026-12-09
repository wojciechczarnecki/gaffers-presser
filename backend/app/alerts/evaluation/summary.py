import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from app.core.eval_results import read_header

CHECK_THRESHOLD = 0.95
SUPPORTED_THRESHOLD = 0.95
P95_LIMIT_SECONDS = 4.0
EPSILON = 1e-9
JUDGED_COUNT = 3


@dataclass(frozen=True)
class RunSummary:
    model: str
    split: str
    cards: int
    check_pass_rate: float | None
    failures_per_check: dict[str, int]
    empty_share: float | None
    p50_latency_seconds: float | None
    p95_latency_seconds: float | None
    cost_per_card_usd: float | None
    cost_per_season_usd: float | None
    judged: int
    supported_share: float | None
    contradicted_claims: int | None
    category_agreement: float | None
    empty_right_share: float | None
    inflection_errors: int | None
    group: tuple[str, str] | None = None


def _group(data: dict) -> tuple[str, str] | None:
    header = read_header(data)
    if header is None or not header.get("set_version") or not header.get("prompt_version"):
        return None
    return header["set_version"], header["prompt_version"]


def summarise_run(data: dict) -> RunSummary:
    totals = data["totals"]
    return RunSummary(
        model=data["model"],
        split=data["split"],
        cards=totals["cards"],
        check_pass_rate=totals["check_pass_rate"],
        failures_per_check=totals["failures_per_check"],
        empty_share=totals["empty_share"],
        p50_latency_seconds=totals["p50_latency_seconds"],
        p95_latency_seconds=totals["p95_latency_seconds"],
        cost_per_card_usd=totals["cost_per_card_usd"],
        cost_per_season_usd=totals["cost_per_season_usd"],
        judged=totals["judged"],
        supported_share=totals["supported_share"],
        contradicted_claims=totals["contradicted_claims"],
        category_agreement=totals["category_agreement"],
        empty_right_share=totals["empty_right_share"],
        inflection_errors=totals["inflection_errors"],
        group=_group(data),
    )


def summarise(results_dir: Path, split: str) -> list[RunSummary]:
    runs = []
    for path in sorted(Path(results_dir).glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("split") == split:
            runs.append(summarise_run(data))
    return sorted(runs, key=lambda run: run.model)


def group_runs(runs: Sequence[RunSummary]) -> dict[tuple[str, str], list[RunSummary]]:
    groups: dict[tuple[str, str], list[RunSummary]] = {}
    for run in runs:
        if run.group is not None:
            groups.setdefault(run.group, []).append(run)
    return dict(sorted(groups.items()))


def headerless(runs: Sequence[RunSummary]) -> list[RunSummary]:
    return [run for run in runs if run.group is None]


def passes(run: RunSummary) -> bool:
    return (
        run.check_pass_rate is not None
        and run.check_pass_rate >= CHECK_THRESHOLD - EPSILON
        and run.supported_share is not None
        and run.supported_share >= SUPPORTED_THRESHOLD - EPSILON
        and run.p95_latency_seconds is not None
        and run.p95_latency_seconds <= P95_LIMIT_SECONDS + EPSILON
    )


def top_three(runs: Sequence[RunSummary]) -> list[RunSummary]:
    ranked = sorted(
        runs,
        key=lambda run: (
            -(run.check_pass_rate if run.check_pass_rate is not None else -1.0),
            run.p95_latency_seconds if run.p95_latency_seconds is not None else float("inf"),
            run.model,
        ),
    )
    return ranked[:JUDGED_COUNT]


def choose(runs: Sequence[RunSummary]) -> str | None:
    candidates = [run for run in runs if passes(run) and run.cost_per_card_usd is not None]
    if not candidates:
        return None
    return min(candidates, key=lambda run: (run.cost_per_card_usd, run.model)).model


def format_group(group: tuple[str, str]) -> str:
    return f"set {group[0]} · {group[1]}"


def _fmt(value: float | None, pattern: str = "{:.3f}") -> str:
    return "n/a" if value is None else pattern.format(value)


def format_run(run: RunSummary) -> str:
    text = (
        f"{run.model}: cards {run.cards}  check pass rate {_fmt(run.check_pass_rate)}"
        f"  empty {_fmt(run.empty_share)}"
        f"  p50 {_fmt(run.p50_latency_seconds, '{:.2f}s')}"
        f"  p95 {_fmt(run.p95_latency_seconds, '{:.2f}s')}"
        f"  cost/card {_fmt(run.cost_per_card_usd, '${:.6f}')}"
        f"  per season {_fmt(run.cost_per_season_usd, '${:.2f}')}"
    )
    if run.judged:
        text += (
            f"  | judged {run.judged}  supported {_fmt(run.supported_share)}"
            f"  agrees {_fmt(run.category_agreement)}"
            f"  rightly empty {_fmt(run.empty_right_share)}"
            f"  inflection errors {run.inflection_errors}"
        )
    return text
