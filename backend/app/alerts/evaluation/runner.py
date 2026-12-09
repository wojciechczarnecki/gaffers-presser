import json
import math
import time
from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from app.alerts.evaluation.cases import DEFAULT_RESULTS_DIR, SummaryCase
from app.alerts.evaluation.judge import PROMPT_VERSION as JUDGE_PROMPT_VERSION
from app.alerts.evaluation.judge import JudgeVerdict, render_judge_input
from app.alerts.render import load_template
from app.alerts.summary.card import check_context
from app.alerts.summary.checks import run_checks
from app.alerts.summary.writer import PROMPT_VERSION, SummaryWriter
from app.core.eval_results import write_json_atomic

SEASON_GAMEWEEKS = 38


class EvaluationError(Exception):
    pass


def default_result_path(split: str, model: str, results_dir: Path = DEFAULT_RESULTS_DIR) -> Path:
    return results_dir / f"{split}-{model.replace('/', '-')}.json"


def percentile(values: Sequence[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(math.ceil(fraction * len(ordered)) - 1, 0)]


def _average(values: Sequence[float | None]) -> float | None:
    present = [value for value in values if value is not None]
    return sum(present) / len(present) if present else None


def compute_totals(cards: Sequence[dict[str, Any]], cards_per_gameweek: float | None) -> dict:
    outcomes = Counter(card["outcome"] for card in cards)
    non_empty = outcomes["generated"] + outcomes["rejected"] + outcomes["failed"]
    latencies = [c["latency_seconds"] for c in cards if c["latency_seconds"] is not None]
    cost_per_card = _average([c["cost_usd"] for c in cards])
    totals: dict[str, Any] = {
        "cards": len(cards),
        "generated": outcomes["generated"],
        "empty": outcomes["empty"],
        "rejected": outcomes["rejected"],
        "failed": outcomes["failed"],
        "check_pass_rate": outcomes["generated"] / non_empty if non_empty else None,
        "failures_per_check": dict(
            Counter(c["failed_check"] for c in cards if c["failed_check"] is not None)
        ),
        "empty_share": outcomes["empty"] / len(cards) if cards else None,
        "p50_latency_seconds": percentile(latencies, 0.5),
        "p95_latency_seconds": percentile(latencies, 0.95),
        "cost_per_card_usd": cost_per_card,
        "cost_per_season_usd": (
            cost_per_card * cards_per_gameweek * SEASON_GAMEWEEKS
            if cost_per_card is not None and cards_per_gameweek is not None
            else None
        ),
    }
    totals.update(_judge_totals(cards))
    return totals


def _judge_totals(cards: Sequence[dict[str, Any]]) -> dict[str, Any]:
    judged = [c for c in cards if c.get("verdict") is not None]
    if not judged:
        return {
            "judged": 0,
            "supported_share": None,
            "contradicted_claims": None,
            "category_agreement": None,
            "empty_right_share": None,
            "inflection_errors": None,
        }
    claims = [claim["label"] for c in judged for claim in c["verdict"]["claims"]]
    empties = [
        c["verdict"]["empty_right"] for c in judged if c["verdict"]["empty_right"] is not None
    ]
    non_empty = [c for c in judged if c["verdict"]["empty_right"] is None]
    return {
        "judged": len(judged),
        "supported_share": claims.count("supported") / len(claims) if claims else None,
        "contradicted_claims": claims.count("contradicted"),
        "category_agreement": (
            sum(c["verdict"]["category_agrees"] for c in non_empty) / len(non_empty)
            if non_empty
            else None
        ),
        "empty_right_share": sum(empties) / len(empties) if empties else None,
        "inflection_errors": sum(c["verdict"]["inflection_errors"] for c in judged),
    }


def _record(case: SummaryCase) -> dict[str, Any]:
    return {
        "case_id": case.id,
        "line": None,
        "outcome": None,
        "failed_check": None,
        "input_tokens": None,
        "output_tokens": None,
        "cost_usd": None,
        "latency_seconds": None,
        "error_class": None,
        "verdict": None,
    }


def run_evaluation(
    cases: Sequence[SummaryCase],
    writer: SummaryWriter,
    clubs: frozenset[str],
    split: str,
    model: str,
    now: datetime,
    cards_per_gameweek: float | None = None,
) -> dict[str, Any]:
    """One call per card, the first attempt production makes, then the deterministic checks."""
    chosen = [case for case in cases if case.split == split]
    if not chosen:
        raise EvaluationError(f"the {split} split has no cases")
    labels = load_template()["category"]
    cards = []
    for case in chosen:
        record = _record(case)
        cards.append(record)
        item = case.to_input(labels[case.event_type])
        started = time.monotonic()
        try:
            reply = writer.run(item)
        except Exception as exc:
            record.update(
                outcome="failed",
                error_class=type(exc).__name__,
                latency_seconds=time.monotonic() - started,
            )
            continue
        line = reply.parsed.line
        record.update(
            line=line,
            input_tokens=reply.usage.input_tokens,
            output_tokens=reply.usage.output_tokens,
            cost_usd=reply.cost_usd,
            latency_seconds=time.monotonic() - started,
        )
        if not line:
            record["outcome"] = "empty"
            continue
        failed = run_checks(line, check_context(item, clubs))
        record.update(outcome="generated" if failed is None else "rejected", failed_check=failed)
    return {
        "model": model,
        "prompt_version": PROMPT_VERSION,
        "judge_model": None,
        "judge_prompt_version": None,
        "split": split,
        "date": now.isoformat(),
        "cards_per_gameweek": cards_per_gameweek,
        "cards": cards,
        "totals": compute_totals(cards, cards_per_gameweek),
    }


def load_result(path: Path) -> dict[str, Any]:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise EvaluationError(f"cannot read the run file {path.name}") from None


def write_result(path: Path, data: dict[str, Any]) -> None:
    write_json_atomic(path, data)


def format_totals(data: dict[str, Any]) -> str:
    totals = data["totals"]

    def fmt(value: float | None, pattern: str = "{:.3f}") -> str:
        return "n/a" if value is None else pattern.format(value)

    lines = [
        f"model: {data['model']}  split: {data['split']}  prompt: {data['prompt_version']}",
        f"cards: {totals['cards']}  generated: {totals['generated']}  empty: {totals['empty']}"
        f"  rejected: {totals['rejected']}  failed: {totals['failed']}",
        f"check pass rate: {fmt(totals['check_pass_rate'])}"
        f"  failures per check: {totals['failures_per_check'] or 'none'}",
        f"empty share: {fmt(totals['empty_share'])}"
        f"  latency p50: {fmt(totals['p50_latency_seconds'], '{:.2f}s')}"
        f"  p95: {fmt(totals['p95_latency_seconds'], '{:.2f}s')}",
        f"cost per card: {fmt(totals['cost_per_card_usd'], '${:.6f}')}"
        f"  per season: {fmt(totals['cost_per_season_usd'], '${:.2f}')}",
    ]
    if totals["judged"]:
        lines.append(
            f"judged: {totals['judged']}  supported share: {fmt(totals['supported_share'])}"
            f"  contradicted: {totals['contradicted_claims']}"
            f"  category agreement: {fmt(totals['category_agreement'])}"
            f"  rightly empty: {fmt(totals['empty_right_share'])}"
            f"  inflection errors: {totals['inflection_errors']}"
        )
    return "\n".join(lines)


JUDGED_OUTCOMES = ("generated", "empty")


def judge_inputs(data: dict[str, Any], cases: Sequence[SummaryCase]) -> dict[str, str]:
    """The judge's user message per case ID, exactly as an API judge would get it. Only lines
    an alert would show (passed the checks) or leave empty are judged."""
    by_id = {case.id: case for case in cases}
    labels = load_template()["category"]
    inputs = {}
    for card in data["cards"]:
        if card["outcome"] not in JUDGED_OUTCOMES:
            continue
        case = by_id.get(card["case_id"])
        if case is None:
            raise EvaluationError(f"case {card['case_id']} is not in the cases file")
        inputs[case.id] = render_judge_input(case.to_input(labels[case.event_type]), card["line"])
    return inputs


def import_verdicts(
    data: dict[str, Any], verdicts: dict[str, JudgeVerdict], judge_model: str
) -> dict[str, Any]:
    """Records verdicts given outside the API (a Claude Code session) in a run."""
    judged = {c["case_id"] for c in data["cards"] if c["outcome"] in JUDGED_OUTCOMES}
    missing = sorted(judged - verdicts.keys())
    if missing:
        raise EvaluationError(f"no verdict for: {', '.join(missing)}")
    unknown = sorted(verdicts.keys() - judged)
    if unknown:
        raise EvaluationError(f"verdicts for cards that were not judged: {', '.join(unknown)}")
    for card in data["cards"]:
        if card["case_id"] in judged:
            verdict = verdicts[card["case_id"]]
            if (card["outcome"] == "empty") != (verdict.empty_right is not None):
                raise EvaluationError(f"the verdict of {card['case_id']} does not fit its line")
            card["verdict"] = verdict.model_dump()
    data["judge_model"] = judge_model
    data["judge_prompt_version"] = JUDGE_PROMPT_VERSION
    if isinstance(data.get("header"), dict):
        data["header"]["judge"] = judge_model
    data["totals"] = compute_totals(data["cards"], data.get("cards_per_gameweek"))
    return data
