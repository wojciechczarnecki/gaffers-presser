import re
import tomllib
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Literal

GradeLevel = Literal["high", "medium", "low"]

LAYOUTS_PATH = Path(__file__).resolve().parent.parent / "content" / "alert_card_layouts.toml"

_PLAYER_WITH_CLUB = re.compile(r"^(?P<name>.+?) \((?P<club>[^()]+)\) — (?P<label>.+)$")
_PLAYER = re.compile(r"^(?P<name>.+?) — (?P<label>.+)$")
_SOURCE = re.compile(
    r"@(?P<account>[^\s,]+),\s.*?\d\d:\d\d: "
    r"(?P<url>https://x\.com/[^/\s]+/status/(?P<x_id>\d+))"
)


@cache
def load_layouts(path: Path = LAYOUTS_PATH) -> dict:
    return tomllib.loads(Path(path).read_text(encoding="utf-8"))


def load_category_labels(path: Path = LAYOUTS_PATH) -> dict[str, str]:
    return load_layouts(path)["labels"]


@dataclass(frozen=True)
class ParsedSource:
    account: str
    x_id: int


@dataclass(frozen=True)
class ParsedCard:
    name: str
    club: str | None
    label: str
    grade: GradeLevel
    sources: tuple[ParsedSource, ...]
    contradicting: tuple[ParsedSource, ...]
    reversal: bool
    reversed_source: ParsedSource | None
    flag: bool
    flag_news: str | None


def _player_line(line: str) -> tuple[str, str | None, str] | None:
    match = _PLAYER_WITH_CLUB.match(line) or _PLAYER.match(line)
    if match is None:
        return None
    return match["name"], match.groupdict().get("club"), match["label"]


def _grade(line: str) -> GradeLevel | None:
    for marker, level in load_layouts()["grade_lines"].items():
        if line.startswith(marker):
            return level
    return None


def _grade_position(lines: list[str], index: int) -> tuple[int, GradeLevel] | None:
    """The grade line of a card whose player line is `index`: right after it, or after the
    one-line summary the template has had since 2026-12-11."""
    following = index + 1
    if following < len(lines) and (level := _grade(lines[following])) is not None:
        return following, level
    second = index + 2
    if following < len(lines) and lines[following].strip() and second < len(lines):
        level = _grade(lines[second])
        if level is not None:
            return second, level
    return None


def parse_cards(body: str) -> list[ParsedCard]:
    """The cards of a sent alert's plain-text part, in any template layout since 2026-10-07."""
    lines = body.split("\n")
    cards = []
    index = 0
    while index < len(lines) - 1:
        head = _player_line(lines[index])
        grade = _grade_position(lines, index) if head is not None else None
        if head is None or grade is None:
            index += 1
            continue
        position, level = grade
        end = position + 1
        while end < len(lines) and lines[end].strip():
            end += 1
        cards.append(_parse_block(head, level, lines[position + 1 : end]))
        index = end
    return cards


def _parse_block(
    head: tuple[str, str | None, str], grade: GradeLevel, lines: list[str]
) -> ParsedCard:
    layout = load_layouts()
    sources: list[ParsedSource] = []
    contradicting: list[ParsedSource] = []
    mode = "sources"
    reversal = False
    reversed_source = None
    flag = False
    flag_news = None
    for line in lines:
        if line.startswith(layout["earlier"]):
            reversal = True
            found = _SOURCE.search(line)
            if found is not None:
                reversed_source = ParsedSource(found["account"], int(found["x_id"]))
            elif layout["flag"] in line:
                flag = True
                _, separator, news = line.partition(f"{layout['flag']} — ")
                flag_news = (news.strip() or None) if separator else None
            continue
        stripped = line.strip()
        if stripped in layout["sources"]:
            mode = "sources"
            continue
        if stripped == layout["contradicting"]:
            mode = "contradicting"
            continue
        found = _SOURCE.search(line)
        if found is None or line.startswith("⚠️"):
            continue
        source = ParsedSource(found["account"], int(found["x_id"]))
        (sources if mode == "sources" else contradicting).append(source)
    name, club, label = head
    return ParsedCard(
        name=name,
        club=club,
        label=label,
        grade=grade,
        sources=tuple(sources),
        contradicting=tuple(contradicting),
        reversal=reversal,
        reversed_source=reversed_source,
        flag=flag,
        flag_news=flag_news,
    )
