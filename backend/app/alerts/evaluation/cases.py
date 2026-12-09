import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.alerts.summary.card import SummaryInput, SummaryPost
from app.core.eval_results import write_json_atomic, write_lines_atomic

EVALS_DIR = Path(__file__).resolve().parents[3] / "evals" / "alert_summary"
SET_DIR = EVALS_DIR / "v1"
DEFAULT_CASES_PATH = SET_DIR / "cases.jsonl"
CLUBS_PATH = SET_DIR / "clubs.json"
META_PATH = SET_DIR / "meta.json"
CATEGORY_LABELS_PATH = SET_DIR / "category_labels.toml"
DEFAULT_RESULTS_DIR = EVALS_DIR / "results"

EVENT_TYPES = ("out", "doubt", "benched", "available", "confirmed_starter")
MIN_DEV_CASES = 12
MIN_TEST_CASES = 25


class CasePost(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["anchor", "supporting", "contradicting", "reversed"]
    author: str
    time: str
    text: str


class SummaryCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    split: Literal["dev", "test"]
    gameweek: int
    event_type: str
    player_name: str
    club: str | None
    posts: list[CasePost]
    flag_news: str | None = None
    strata: list[str] = Field(default_factory=list)

    def to_input(self, category_label: str) -> SummaryInput:
        return SummaryInput(
            player_name=self.player_name,
            club=self.club,
            category_label=category_label,
            event_type=self.event_type,
            posts=tuple(SummaryPost(p.role, p.author, p.time, p.text) for p in self.posts),
            flag_news=self.flag_news,
        )


def parse_cases(text: str) -> list[SummaryCase]:
    return [SummaryCase.model_validate_json(line) for line in text.splitlines() if line.strip()]


def load_cases(path: Path = DEFAULT_CASES_PATH) -> list[SummaryCase]:
    return parse_cases(Path(path).read_text(encoding="utf-8"))


def write_cases(path: Path, cases: Sequence[SummaryCase]) -> None:
    write_lines_atomic(path, [case.model_dump_json() for case in cases])


def load_clubs(path: Path = CLUBS_PATH) -> frozenset[str]:
    return frozenset(json.loads(Path(path).read_text(encoding="utf-8")))


def write_clubs(path: Path, clubs: Sequence[str]) -> None:
    write_json_atomic(path, sorted(clubs))  # type: ignore[arg-type]


def load_meta(path: Path = META_PATH) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def composition(cases: Sequence[SummaryCase]) -> dict[str, Counter]:
    return {
        "split": Counter(case.split for case in cases),
        "event_type": Counter(f"{case.split}:{case.event_type}" for case in cases),
        "strata": Counter(tag for case in cases for tag in case.strata),
    }


def composition_problems(cases: Sequence[SummaryCase]) -> list[str]:
    problems: list[str] = []
    dev = sum(case.split == "dev" for case in cases)
    test = sum(case.split == "test" for case in cases)
    if dev < MIN_DEV_CASES:
        problems.append(f"dev split: {dev} cases, need at least {MIN_DEV_CASES}")
    if test < MIN_TEST_CASES:
        problems.append(f"test split: {test} cases, need at least {MIN_TEST_CASES}")
    in_test = {case.event_type for case in cases if case.split == "test"}
    for event in EVENT_TYPES:
        if event not in in_test:
            problems.append(f"the test split has no {event} case")
    ids = [case.id for case in cases]
    duplicates = sorted({case_id for case_id in ids if ids.count(case_id) > 1})
    if duplicates:
        problems.append(f"duplicate ids: {', '.join(duplicates)}")
    return problems
