from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import text
from sqlmodel import Session

from app.alerts.cards import load_layouts
from app.alerts.config import AlertConfig
from app.alerts.settlement.cards import LastCard, LastCards, NotStored, last_cards
from app.alerts.settlement.claims import last_claims
from app.alerts.settlement.matches import (
    PlayerMatch,
    SeasonResults,
    SettledGameweek,
    load_season_results,
)
from app.alerts.settlement.misses import GameweekMisses, MissedPlayer, gameweek_misses
from app.alerts.settlement.scoring import (
    DESCRIPTIVE_TYPES,
    SCORED_TYPES,
    Descriptive,
    Score,
    verdict,
)
from app.core.local_time import format_local

MIN_CLAIMS = 20
MIN_GAMEWEEKS = 5
GRADES = ("high", "medium", "low")
BACKFILL_COMMAND = "python -m app.alerts backfill-cards"
GROUP_TITLES = {
    "missed_leak": "missed leak",
    "to_check": "to check",
    "rotation": "rotation with no leak",
}


@dataclass
class AccountScores:
    total: Score = field(default_factory=Score)
    by_type: dict[str, Score] = field(default_factory=dict)

    @property
    def enough(self) -> bool:
        return self.total.total >= MIN_CLAIMS and self.total.gameweeks >= MIN_GAMEWEEKS


@dataclass(frozen=True)
class WrongItem:
    kind: str  # claim | card
    gameweek: int
    player_fpl_id: int
    source: str  # the account, or the grade of a card
    claimed: str
    x_id: int
    match: PlayerMatch


@dataclass
class ReportData:
    gameweeks: list[int]
    accounts: dict[str, AccountScores] = field(default_factory=dict)
    claims_by_type: dict[str, Score] = field(default_factory=dict)
    claims_described: dict[str, Descriptive] = field(default_factory=dict)
    alert_total: Score = field(default_factory=Score)
    alerts_by_category: dict[str, Score] = field(default_factory=dict)
    alerts_by_grade: dict[str, Score] = field(default_factory=dict)
    cards_described: dict[str, Descriptive] = field(default_factory=dict)
    misses: list[GameweekMisses] = field(default_factory=list)
    unsettled: dict[str, Counter] = field(default_factory=dict)
    pairs_without_card: int = 0
    cards_not_stored: int = 0
    wrong_claims: list[WrongItem] = field(default_factory=list)
    wrong_cards: list[WrongItem] = field(default_factory=list)
    names: dict[int, str] = field(default_factory=dict)
    tweets: dict[int, tuple[str, datetime]] = field(default_factory=dict)

    @property
    def has_scores(self) -> bool:
        return sum(s.total for s in self.claims_by_type.values()) > 0 or self.alert_total.total > 0


def _score_item(
    scores: list[Score],
    event_type: str,
    match: PlayerMatch,
    results: SeasonResults,
    player: int,
    x_id: int,
    gameweek: int,
) -> bool | None:
    result = verdict(event_type, match)
    if result is None:
        return None
    previous = next(iter(results.matches_before(player, match.kickoff_at)), None)
    for score in scores:
        score.add(event_type, match, previous, x_id, gameweek)
    return result


def build_report(
    session: Session,
    season: str,
    league_ids: list[int],
    config: AlertConfig,
    gameweeks: list[SettledGameweek],
) -> ReportData:
    data = ReportData([g.gameweek for g in gameweeks])
    data.unsettled = {"claims": Counter(), "cards": Counter(), "misses": Counter()}
    results = load_season_results(session, season)
    data.names = {
        row.fpl_id: row.web_name
        for row in session.execute(
            text("SELECT fpl_id, web_name FROM player WHERE season = :season"),
            {"season": season},
        )
    }
    stored = last_cards(session, season, data.gameweeks)
    data.pairs_without_card = stored.pairs_without_card
    data.cards_not_stored = len(stored.not_stored)
    x_ids: set[int] = set()
    for settled in gameweeks:
        _score_claims(data, session, season, config, results, settled, x_ids)
        _score_cards(data, stored, results, settled, x_ids)
        data.misses.append(
            gameweek_misses(
                session,
                season,
                league_ids,
                config,
                results,
                settled,
                _cards_of(stored, settled.gameweek),
            )
        )
        data.unsettled["misses"].update(data.misses[-1].unsettled)
    for gap in data.misses:
        x_ids.update(post.x_id for player in gap.missed for post in player.posts)
    data.tweets = _tweets(session, x_ids)
    return data


def _cards_of(stored: LastCards, gameweek: int) -> dict[int, LastCard | NotStored]:
    found: dict[int, LastCard | NotStored] = {}
    for card in [*stored.cards, *stored.not_stored]:
        if card.gameweek == gameweek:
            found[card.player_fpl_id] = card
    return found


def _score_claims(
    data: ReportData,
    session: Session,
    season: str,
    config: AlertConfig,
    results: SeasonResults,
    settled: SettledGameweek,
    x_ids: set[int],
) -> None:
    for claim in last_claims(session, season, settled.deadline, config):
        settlement = results.settle_match(
            claim.player_fpl_id, settled.gameweek, settled.deadline.deadline_at
        )
        if settlement.match is None:
            data.unsettled["claims"][settlement.reason or "no_match"] += 1
            continue
        match = settlement.match
        if claim.event_type in DESCRIPTIVE_TYPES:
            if match.started is None:
                data.unsettled["claims"]["start_unknown"] += 1
                continue
            data.claims_described.setdefault(claim.event_type, Descriptive()).add(match)
            continue
        if claim.event_type not in SCORED_TYPES:
            continue
        account = data.accounts.setdefault(claim.account, AccountScores())
        scores = [
            account.total,
            account.by_type.setdefault(claim.event_type, Score()),
            data.claims_by_type.setdefault(claim.event_type, Score()),
        ]
        result = _score_item(
            scores,
            claim.event_type,
            match,
            results,
            claim.player_fpl_id,
            claim.x_id,
            settled.gameweek,
        )
        if result is None:
            data.unsettled["claims"]["start_unknown"] += 1
        elif not result:
            x_ids.add(claim.x_id)
            data.wrong_claims.append(
                WrongItem(
                    "claim",
                    settled.gameweek,
                    claim.player_fpl_id,
                    claim.account,
                    claim.event_type,
                    claim.x_id,
                    match,
                )
            )


def _score_cards(
    data: ReportData,
    stored: LastCards,
    results: SeasonResults,
    settled: SettledGameweek,
    x_ids: set[int],
) -> None:
    for card in stored.cards:
        if card.gameweek != settled.gameweek:
            continue
        settlement = results.settle_match(
            card.player_fpl_id, settled.gameweek, settled.deadline.deadline_at
        )
        if settlement.match is None:
            data.unsettled["cards"][settlement.reason or "no_match"] += 1
            continue
        match = settlement.match
        if card.event_type in DESCRIPTIVE_TYPES:
            if match.started is None:
                data.unsettled["cards"]["start_unknown"] += 1
                continue
            data.cards_described.setdefault(card.event_type, Descriptive()).add(match)
            continue
        scores = [
            data.alert_total,
            data.alerts_by_category.setdefault(card.event_type, Score()),
            data.alerts_by_grade.setdefault(card.grade, Score()),
        ]
        result = _score_item(
            scores,
            card.event_type,
            match,
            results,
            card.player_fpl_id,
            card.anchor_x_id,
            settled.gameweek,
        )
        if result is None:
            data.unsettled["cards"]["start_unknown"] += 1
        elif not result:
            x_ids.add(card.anchor_x_id)
            data.wrong_cards.append(
                WrongItem(
                    "card",
                    settled.gameweek,
                    card.player_fpl_id,
                    card.grade,
                    card.event_type,
                    card.anchor_x_id,
                    match,
                )
            )


def _tweets(session: Session, x_ids: set[int]) -> dict[int, tuple[str, datetime]]:
    if not x_ids:
        return {}
    rows = session.execute(
        text("SELECT x_id, author_handle, created_at FROM tweet WHERE x_id = ANY(:ids)"),
        {"ids": sorted(x_ids)},
    )
    return {row.x_id: (row.author_handle, row.created_at) for row in rows}


def ranges(numbers: list[int]) -> str:
    parts = []
    start = previous = None
    for number in sorted(numbers):
        if start is None:
            start = previous = number
        elif number == previous + 1:
            previous = number
        else:
            parts.append(f"{start}-{previous}" if previous != start else str(start))
            start = previous = number
    if start is not None:
        parts.append(f"{start}-{previous}" if previous != start else str(start))
    return ", ".join(parts)


def _share(right: int, total: int) -> str:
    return f"{right}/{total} {round(100 * right / total)}%" if total else "-"


def _row(label: str, score: Score, width: int) -> str:
    low, high = score.interval
    interval = f"{round(100 * low)}-{round(100 * high)}%"
    naive = _share(score.naive_right, score.naive_total)
    return (
        f"{label:<{width}} {_share(score.right, score.total):<13} {interval:<9} {naive:<13}"
        f" {score.total:>6} {score.posts:>6} {score.gameweeks:>4}"
    )


def _header(first: str, width: int) -> str:
    return (
        f"{first:<{width}} {'right':<13} {'95%':<9} {'naive':<13}"
        f" {'items':>6} {'posts':>6} {'GWs':>4}"
    )


def _table(rows: list[tuple[str, Score]], first: str) -> list[str]:
    width = max([len(first), *(len(label) for label, _ in rows)])
    lines = [_header(first, width)]
    lines.extend(_row(label, score, width) for label, score in rows)
    missing = sum(score.naive_missing for label, score in rows if not label.startswith(" "))
    lines.append(f"Left out of the naive figure (no known previous match): {missing}")
    return lines


def _typed(by_type: dict[str, Score], indent: str = "  ") -> list[tuple[str, Score]]:
    return [
        (f"{indent}{event}", by_type[event])
        for event in SCORED_TYPES
        if event in by_type and by_type[event].total
    ]


def _described(title: str, items: dict[str, Descriptive]) -> list[str]:
    lines = [title]
    for event in DESCRIPTIVE_TYPES:
        item = items.get(event, Descriptive())
        if not item.settled:
            lines.append(f"  {event}: none settled")
            continue
        started = f"{round(100 * item.started / item.settled)}%"
        played = f"{round(100 * item.played / item.settled)}%"
        lines.append(f"  {event}: {item.settled} settled, {started} started, {played} played")
    return lines


def _account_lines(data: ReportData) -> list[str]:
    scored = {name: acc for name, acc in data.accounts.items() if acc.total.total}
    enough = sorted(
        (item for item in scored.items() if item[1].enough),
        key=lambda item: (-item[1].total.interval[0], item[0]),
    )
    little = sorted(
        (item for item in scored.items() if not item[1].enough),
        key=lambda item: (-item[1].total.total, item[0]),
    )
    lines = ["Accounts (the last claim per account, player and gameweek)"]
    if not scored:
        return [*lines, "  no scored claims"]
    rows: list[tuple[str, Score]] = []
    for name, account in enough:
        rows.append((name, account.total))
        rows.extend(_typed(account.by_type))
    lines.extend(_table(rows, "account") if rows else ["  no account has enough data"])
    if little:
        lines.append("")
        lines.append(
            f"Too little data (fewer than {MIN_CLAIMS} claims or {MIN_GAMEWEEKS} gameweeks)"
        )
        rows = []
        for name, account in little:
            rows.append((name, account.total))
            rows.extend(_typed(account.by_type))
        lines.extend(_table(rows, "account"))
    return lines


def _alert_lines(data: ReportData) -> list[str]:
    markers = {level: marker for marker, level in load_layouts()["grade_lines"].items()}
    lines = ["Alerts (the last sent card per player and gameweek)"]
    if not data.alert_total.total:
        lines.append("  no scored cards")
    else:
        rows = [("all cards", data.alert_total), *_typed(data.alerts_by_category)]
        rows.extend(
            (f"  {markers[grade]}", data.alerts_by_grade[grade])
            for grade in GRADES
            if grade in data.alerts_by_grade and data.alerts_by_grade[grade].total
        )
        lines.extend(_table(rows, "cards"))
    lines.extend(_described("Doubt and available cards (not scored):", data.cards_described))
    return lines


def _miss_lines(data: ReportData) -> list[str]:
    lines = ["Misses (regular starters who did not start)"]
    for misses in data.misses:
        week = f"GW{misses.gameweek}"
        if misses.gap:
            lines.append(f"  {week}: no sent alert (gap), not counted")
            continue
        groups = Counter(player.group for player in misses.missed)
        parts = ", ".join(f"{GROUP_TITLES[g]} {groups[g]}" for g in GROUP_TITLES)
        lines.append(
            f"  {week}: {len(misses.checked)} regular starters checked, {misses.did_not_start}"
            f" did not start: warned {misses.warned}, reassured {misses.reassured},"
            f" missed {len(misses.missed)} ({parts})"
        )
        if misses.card_not_stored:
            lines.append(f"    card not stored: {misses.card_not_stored}")
        if not misses.snapshot:
            lines.append("    no deadline snapshot: widely owned players were not checked")
    return lines


def _unsettled_lines(data: ReportData) -> list[str]:
    lines = ["Unsettled items (never part of an accuracy)"]
    for kind in ("claims", "cards", "misses"):
        counter = data.unsettled[kind]
        detail = ", ".join(f"{reason} {count}" for reason, count in sorted(counter.items()))
        lines.append(f"  {kind}: {detail or 'none'}")
    return lines


def format_report(data: ReportData, details: bool = False) -> list[str]:
    lines = ["Leak settlement report", f"Gameweeks: {ranges(data.gameweeks)}"]
    gaps = [m.gameweek for m in data.misses if m.gap]
    if gaps:
        lines.append(f"Gameweeks with no sent alert (gaps): {ranges(gaps)}")
    if not data.has_scores:
        lines.append("No scored claim or card in these gameweeks.")
    lines.extend(["", *_account_lines(data)])
    by_type = _typed(data.claims_by_type, indent="")
    if by_type:
        lines.extend(["", *_table(by_type, "all accounts")])
    lines.extend(
        ["", *_described("Doubt and available claims (not scored):", data.claims_described)]
    )
    lines.extend(["", *_alert_lines(data)])
    lines.extend(["", *_miss_lines(data)])
    lines.extend(["", *_unsettled_lines(data)])
    if data.pairs_without_card:
        lines.extend(
            [
                "",
                f"{data.pairs_without_card} alert cards are not stored (posts with no card);"
                f" run `{BACKFILL_COMMAND}`.",
            ]
        )
    lines.extend(
        [
            "",
            "Claims from one post are not independent: an interval may be too narrow.",
            "Claims are read by today's X List: an account that has left it is not shown, and its"
            " claims are missing from the totals.",
        ]
    )
    if details:
        lines.extend(["", *_detail_lines(data)])
    return lines


def _link(data: ReportData, x_id: int) -> str:
    author, created_at = data.tweets.get(x_id, ("i", None))
    when = format_local(created_at) if created_at is not None else "?"
    return f"https://x.com/{author}/status/{x_id}  {when}"


def _happened(match: PlayerMatch) -> str:
    start = {True: "started", False: "did not start", None: "start unknown"}[match.started]
    return f"{start}, {match.minutes} min"


def _detail_lines(data: ReportData) -> list[str]:
    lines = ["Wrong claims"]
    for item in sorted(data.wrong_claims, key=lambda i: (i.gameweek, i.source, i.player_fpl_id)):
        lines.append(
            f"  GW{item.gameweek} @{item.source} {data.names.get(item.player_fpl_id, '?')}:"
            f" said {item.claimed}; {_happened(item.match)}  {_link(data, item.x_id)}"
        )
    lines.append("Wrong cards")
    for item in sorted(data.wrong_cards, key=lambda i: (i.gameweek, i.player_fpl_id)):
        lines.append(
            f"  GW{item.gameweek} {data.names.get(item.player_fpl_id, '?')}: card {item.claimed}"
            f" ({item.source}); {_happened(item.match)}  {_link(data, item.x_id)}"
        )
    lines.append("Missed players")
    for misses in data.misses:
        for player in misses.missed:
            lines.append(_missed_line(data, player))
            for post in player.posts:
                tag = ", ".join(filter(None, (post.event_type, post.status))) or "names him"
                lines.append(f"      {tag}: {_link(data, post.x_id)} @{post.author}")
    return lines


def _missed_line(data: ReportData, player: MissedPlayer) -> str:
    return (
        f"  GW{player.gameweek} {player.web_name}: {GROUP_TITLES[player.group]};"
        f" {_happened(player.match)}"
    )
