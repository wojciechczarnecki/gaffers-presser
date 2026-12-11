import random
import re
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from sqlalchemy import Engine, text
from sqlmodel import Session

from app.alerts.evaluation.cases import (
    CATEGORY_LABELS_PATH,
    CasePost,
    SummaryCase,
)
from app.core.local_time import WARSAW

DEV_GAMEWEEKS = range(6, 10)
TEST_GAMEWEEKS = range(10, 15)
DEV_TARGET = 15
TEST_TARGET = 30
POST_TIME = "%Y-%m-%d %H:%M"

_PLAYER_WITH_CLUB = re.compile(r"^(?P<name>.+?) \((?P<club>[^()]+)\) — (?P<label>.+)$")
_PLAYER = re.compile(r"^(?P<name>.+?) — (?P<label>.+)$")
_SOURCE = re.compile(
    r"@(?P<account>[^\s,]+),\s.*?\d\d:\d\d: "
    r"(?P<url>https://x\.com/[^/\s]+/status/(?P<x_id>\d+))"
)
LAYOUT_PATH = CATEGORY_LABELS_PATH.with_name("layout.toml")


@cache
def load_layout(path: Path = LAYOUT_PATH) -> dict:
    return tomllib.loads(Path(path).read_text(encoding="utf-8"))


@dataclass(frozen=True)
class ParsedSource:
    account: str
    x_id: int


@dataclass(frozen=True)
class ParsedCard:
    name: str
    club: str | None
    label: str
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


def parse_cards(body: str) -> list[ParsedCard]:
    """The cards of a sent alert's plain-text part, in any template layout since 2026-10-07."""
    lines = body.split("\n")
    cards = []
    index = 0
    while index < len(lines) - 1:
        head = _player_line(lines[index])
        if head is None or not lines[index + 1].startswith(tuple(load_layout()["grade_lines"])):
            index += 1
            continue
        end = index + 2
        while end < len(lines) and lines[end].strip():
            end += 1
        cards.append(_parse_block(head, lines[index + 2 : end]))
        index = end
    return cards


def _parse_block(head: tuple[str, str | None, str], lines: list[str]) -> ParsedCard:
    layout = load_layout()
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
        sources=tuple(sources),
        contradicting=tuple(contradicting),
        reversal=reversal,
        reversed_source=reversed_source,
        flag=flag,
        flag_news=flag_news,
    )


def load_category_labels(path: Path = CATEGORY_LABELS_PATH) -> dict[str, str]:
    return tomllib.loads(Path(path).read_text(encoding="utf-8"))["labels"]


@dataclass
class BuildResult:
    cases: list[SummaryCase]
    candidates: int = 0
    skipped: Counter = field(default_factory=Counter)
    cards_by_gameweek: Counter = field(default_factory=Counter)
    clubs: list[str] = field(default_factory=list)


def strata_of(card: ParsedCard) -> list[str]:
    tags = []
    if card.reversal:
        tags.append("reversal")
    if card.contradicting:
        tags.append("contradiction")
    if card.flag:
        tags.append("flag")
    return tags


def select_cases(
    candidates: list[SummaryCase],
    seed: int,
    dev_target: int = DEV_TARGET,
    test_target: int = TEST_TARGET,
) -> list[SummaryCase]:
    """A seeded selection that rotates over the categories and, within a category, over the
    strata (reversal, contradiction, flag), so every category and every stratum is covered
    before any is repeated."""
    rng = random.Random(seed)
    chosen: list[SummaryCase] = []
    for split, target in (("dev", dev_target), ("test", test_target)):
        pool = sorted((case for case in candidates if case.split == split), key=lambda c: c.id)
        rng.shuffle(pool)
        by_event: dict[str, dict[tuple, list[SummaryCase]]] = {}
        for case in pool:
            strata = (
                "reversal" in case.strata,
                "contradiction" in case.strata,
                "flag" in case.strata,
            )
            by_event.setdefault(case.event_type, {}).setdefault(strata, []).append(case)
        picked: list[SummaryCase] = []
        turn = {event: 0 for event in by_event}
        while len(picked) < target and any(any(b.values()) for b in by_event.values()):
            for event in sorted(by_event):
                buckets = by_event[event]
                keys = sorted(key for key in buckets if buckets[key])
                if not keys or len(picked) >= target:
                    continue
                key = keys[turn[event] % len(keys)]
                turn[event] += 1
                picked.append(buckets[key].pop(0))
        chosen.extend(sorted(picked, key=lambda c: c.id))
    return chosen


def _gameweek(deadline_key: str) -> int | None:
    found = re.search(r":gw(\d+)$", deadline_key)
    return int(found.group(1)) if found else None


def build_set(
    engine: Engine,
    season: str,
    gameweeks: list[int],
    seed: int,
    labels: dict[str, str] | None = None,
) -> BuildResult:
    """Builds the cases from the sent alerts of a season, reading only: the session is a
    read-only transaction, so nothing here can write."""
    labels = labels if labels is not None else load_category_labels()
    result = BuildResult(cases=[])
    with Session(engine) as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        alerts = session.execute(
            text(
                "SELECT a.id, a.deadline_key, d.text_body FROM alert a"
                " JOIN delivery_log d ON d.id = a.delivery_log_id"
                " WHERE a.status = 'sent' AND a.deadline_key LIKE :pattern"
                " ORDER BY a.as_of, a.id"
            ),
            {"pattern": f"{season}:gw%"},
        ).all()
        alerts = [row for row in alerts if _gameweek(row.deadline_key) in gameweeks]
        alert_ids = [row.id for row in alerts]
        rows = session.execute(
            text(
                "SELECT ap.alert_id, ap.player_fpl_id, ap.tweet_x_id, p.web_name"
                " FROM alert_post ap JOIN player p"
                " ON p.season = ap.player_season AND p.fpl_id = ap.player_fpl_id"
                " WHERE ap.alert_id = ANY(:ids)"
            ),
            {"ids": alert_ids},
        ).all()
        by_alert: dict[int, list] = {}
        for row in rows:
            by_alert.setdefault(row.alert_id, []).append(row)
        parsed = [(row, parse_cards(row.text_body)) for row in alerts]
        x_ids = {
            source.x_id
            for _, cards in parsed
            for card in cards
            for source in (
                *card.sources,
                *card.contradicting,
                *([card.reversed_source] if card.reversed_source else []),
            )
        }
        tweets = {
            row.x_id: row
            for row in session.execute(
                text("SELECT x_id, text, created_at FROM tweet WHERE x_id = ANY(:ids)"),
                {"ids": sorted(x_ids)},
            )
        }
        result.clubs = sorted(
            {
                name
                for row in session.execute(
                    text("SELECT name, short_name FROM team WHERE season = :season"),
                    {"season": season},
                )
                for name in row
            }
        )

    seen: set[tuple[int, int]] = set()
    candidates: list[SummaryCase] = []
    for alert, cards in parsed:
        gameweek = _gameweek(alert.deadline_key)
        assert gameweek is not None
        for card in cards:
            result.cards_by_gameweek[gameweek] += 1
            case = _case(card, alert, gameweek, by_alert.get(alert.id, []), tweets, labels, result)
            if case is None:
                continue
            key, built = case
            if key in seen:
                result.skipped["duplicate"] += 1
                continue
            seen.add(key)
            candidates.append(built)
    result.candidates = len(candidates)
    result.cases = select_cases(candidates, seed)
    return result


def _post(role: str, source: ParsedSource, tweets: dict) -> CasePost | None:
    tweet = tweets.get(source.x_id)
    if tweet is None:
        return None
    return CasePost(
        role=role,  # type: ignore[arg-type]
        author=source.account,
        time=tweet.created_at.astimezone(WARSAW).strftime(POST_TIME),
        text=tweet.text,
    )


def _case(
    card: ParsedCard,
    alert,
    gameweek: int,
    alert_posts: list,
    tweets: dict,
    labels: dict[str, str],
    result: BuildResult,
) -> tuple[tuple[int, int], SummaryCase] | None:
    event_type = labels.get(card.label)
    if event_type is None:
        result.skipped["unknown_category"] += 1
        return None
    if not card.sources:
        result.skipped["no_sources"] += 1
        return None
    anchor = card.sources[0]
    named = {
        row.player_fpl_id
        for row in alert_posts
        if row.tweet_x_id == anchor.x_id and row.web_name == card.name
    }
    if len(named) != 1:
        result.skipped["player_not_found" if not named else "player_ambiguous"] += 1
        return None
    fpl_id = named.pop()
    posts = []
    ordered = [
        ("anchor", anchor),
        *(("supporting", s) for s in card.sources[1:]),
        *(("contradicting", s) for s in card.contradicting),
        *([("reversed", card.reversed_source)] if card.reversed_source else []),
    ]
    for role, source in ordered:
        post = _post(role, source, tweets)
        if post is None:
            result.skipped["post_missing"] += 1
            return None
        posts.append(post)
    split = "dev" if gameweek in DEV_GAMEWEEKS else "test"
    case = SummaryCase(
        id=f"gw{gameweek}-{fpl_id}-{anchor.x_id}",
        split=split,
        gameweek=gameweek,
        event_type=event_type,
        player_name=card.name,
        club=card.club,
        posts=posts,
        flag_news=card.flag_news,
        strata=strata_of(card),
    )
    return (fpl_id, anchor.x_id), case
