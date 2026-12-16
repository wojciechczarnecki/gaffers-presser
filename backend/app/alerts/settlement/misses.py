import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from sqlalchemy import text
from sqlmodel import Session

from app.alerts.config import AlertConfig
from app.alerts.settlement.cards import LastCard, NotStored
from app.alerts.settlement.claims import claim_window_start
from app.alerts.settlement.matches import PlayerMatch, SeasonResults, SettledGameweek
from app.extraction.linking import load_aliases, normalise, surname_parts, surname_tokens
from app.extraction.store import current_extractions
from app.tweets.classes import source_post_sql

LAST_PICK_POSITION = 15
REGULAR_MATCHES = 3
REGULAR_STARTS = 2
LEAK_EVENTS = ("out", "doubt", "benched")
WARNING_EVENTS = ("out", "doubt", "benched")
MIN_NAME_LENGTH = 3


@dataclass(frozen=True)
class WindowPost:
    x_id: int
    author: str
    created_at: datetime
    event_type: str | None
    status: str | None  # kept | dropped | not_source, for a leak; None for a post that names him


@dataclass(frozen=True)
class MissedPlayer:
    gameweek: int
    player_fpl_id: int
    web_name: str
    group: str  # missed_leak | to_check | rotation
    match: PlayerMatch
    posts: tuple[WindowPost, ...] = ()


@dataclass
class GameweekMisses:
    gameweek: int
    gap: bool = False
    snapshot: bool = True
    owned: int = 0
    checked: list[int] = field(default_factory=list)
    did_not_start: int = 0
    warned: int = 0
    reassured: int = 0
    card_not_stored: int = 0
    missed: list[MissedPlayer] = field(default_factory=list)
    unsettled: Counter = field(default_factory=Counter)


def is_regular_starter(matches: list[PlayerMatch]) -> bool:
    """At least 2 of the last 3 matches started; a start that is not known counts as started."""
    recent = matches[:REGULAR_MATCHES]
    return sum(match.started is not False for match in recent) >= REGULAR_STARTS


def has_sent_alert(session: Session, season: str, gameweek: int) -> bool:
    return (
        session.execute(
            text("SELECT 1 FROM alert WHERE status = 'sent' AND deadline_key = :key LIMIT 1"),
            {"key": f"{season}:gw{gameweek}"},
        ).first()
        is not None
    )


def owned_players(
    session: Session,
    season: str,
    league_ids: list[int],
    gameweek: int,
    threshold: Decimal,
) -> tuple[set[int], bool]:
    """The players owned in the leagues in the latest gameweek before `gameweek` with picks, or
    by at least `threshold` percent in the deadline snapshot of `gameweek`; and whether that
    snapshot exists."""
    league = session.execute(
        text(
            "WITH members AS ("
            " SELECT DISTINCT entry_id FROM league_membership"
            " WHERE season = :season AND league_fpl_id = ANY(:league_ids)),"
            " latest AS (SELECT max(p.gameweek_fpl_id) AS gameweek FROM manager_pick p"
            "  JOIN members m ON m.entry_id = p.entry_id"
            "  WHERE p.season = :season AND p.gameweek_fpl_id < :gameweek)"
            " SELECT DISTINCT p.player_fpl_id FROM manager_pick p"
            " JOIN members m ON m.entry_id = p.entry_id"
            " JOIN latest l ON l.gameweek = p.gameweek_fpl_id"
            " WHERE p.season = :season AND p.position <= :last_position"
        ),
        {
            "season": season,
            "league_ids": league_ids,
            "gameweek": gameweek,
            "last_position": LAST_PICK_POSITION,
        },
    )
    owned = {row.player_fpl_id for row in league}
    snapshot = session.execute(
        text(
            "SELECT player_fpl_id, selected_by_percent FROM deadline_snapshot_player"
            " WHERE season = :season AND gameweek_fpl_id = :gameweek"
        ),
        {"season": season, "gameweek": gameweek},
    ).all()
    owned |= {row.player_fpl_id for row in snapshot if row.selected_by_percent >= threshold}
    return owned, bool(snapshot)


@dataclass(frozen=True)
class PlayerNames:
    web_name: str
    forms: tuple[str, ...]


def _words(value: str) -> str:
    return re.sub(r"\W+", " ", normalise(value)).strip()


def load_names(session: Session, season: str) -> dict[int, PlayerNames]:
    aliases: dict[int, list[str]] = defaultdict(list)
    for alias in load_aliases()[0]:
        if alias.season == season:
            aliases[alias.fpl_id].append(alias.alias)
    names = {}
    rows = session.execute(
        text("SELECT fpl_id, web_name, first_name, second_name FROM player WHERE season = :season"),
        {"season": season},
    )
    for row in rows:
        tokens = [_words(token) for token in surname_tokens(row.second_name)]
        forms = {
            _words(re.sub(r"^\w\.\s*", "", row.web_name)),
            *(_words(part) for part in surname_parts(row.second_name)),
            *(f"{_words(row.first_name)} {token}" for token in tokens),
            *(_words(alias) for alias in aliases.get(row.fpl_id, [])),
        }
        names[row.fpl_id] = PlayerNames(
            row.web_name, tuple(sorted(f for f in forms if len(f) >= MIN_NAME_LENGTH))
        )
    return names


def names_player(text_value: str, names: PlayerNames) -> bool:
    haystack = f" {_words(text_value)} "
    return any(f" {form} " in haystack for form in names.forms)


@dataclass
class WindowReading:
    source_posts: list
    events: dict[int, list[tuple[int, str]]]  # player -> (x_id, event_type) of every post
    kept: set[tuple[int, int, str]]
    authors: dict[int, tuple[str, datetime]]
    source_ids: set[int]


def read_window(session: Session, config: AlertConfig, settled: SettledGameweek) -> WindowReading:
    deadline = settled.deadline
    start = claim_window_start(session, deadline, config)
    source_posts = session.execute(
        text(
            "SELECT t.x_id, t.author_handle, t.text, t.created_at FROM tweet t"
            " WHERE t.created_at >= :start AND t.created_at < :end AND "
            + source_post_sql("t")
            + " ORDER BY t.created_at, t.x_id"
        ),
        {"start": start, "end": deadline.deadline_at},
    ).all()
    everything = current_extractions(
        session,
        created_from=start,
        created_until=deadline.deadline_at,
        sources_only=False,
        fresh_lineups_only=False,
    )
    kept_rows = current_extractions(
        session,
        created_from=start,
        created_until=deadline.deadline_at,
        sources_only=True,
        fresh_lineups_only=True,
    )
    events: dict[int, list[tuple[int, str]]] = defaultdict(list)
    authors = {}
    for row in everything:
        authors[row.tweet_x_id] = (row.author_handle, row.created_at)
        for event in row.events:
            if event.player_fpl_id is not None:
                events[event.player_fpl_id].append((row.tweet_x_id, event.event_type))
    kept = {
        (row.tweet_x_id, event.player_fpl_id, event.event_type)
        for row in kept_rows
        for event in row.events
        if event.player_fpl_id is not None
    }
    return WindowReading(source_posts, events, kept, authors, {post.x_id for post in source_posts})


def classify_missed(
    reading: WindowReading, player: int, names: PlayerNames
) -> tuple[str, tuple[WindowPost, ...]]:
    leaks = []
    others = []
    for x_id, event_type in reading.events.get(player, []):
        author, created_at = reading.authors[x_id]
        if event_type in LEAK_EVENTS:
            if x_id not in reading.source_ids:
                status = "not_source"
            elif (x_id, player, event_type) in reading.kept:
                status = "kept"
            else:
                status = "dropped"
            leaks.append(WindowPost(x_id, author, created_at, event_type, status))
        elif x_id in reading.source_ids:
            others.append(WindowPost(x_id, author, created_at, event_type, None))
    if leaks:
        return "missed_leak", tuple(sorted(leaks, key=lambda p: (p.created_at, p.x_id)))
    seen = {post.x_id for post in others}
    for post in reading.source_posts:
        if post.x_id not in seen and names_player(post.text, names):
            others.append(WindowPost(post.x_id, post.author_handle, post.created_at, None, None))
    if others:
        return "to_check", tuple(sorted(others, key=lambda p: (p.created_at, p.x_id)))
    return "rotation", ()


def gameweek_misses(
    session: Session,
    season: str,
    league_ids: list[int],
    config: AlertConfig,
    results: SeasonResults,
    settled: SettledGameweek,
    cards: dict[int, LastCard | NotStored],
) -> GameweekMisses:
    gameweek = settled.gameweek
    outcome = GameweekMisses(gameweek)
    if not has_sent_alert(session, season, gameweek):
        outcome.gap = True
        return outcome
    deadline_at = settled.deadline.deadline_at
    owned, outcome.snapshot = owned_players(
        session, season, league_ids, gameweek, config.widely_owned_percent
    )
    outcome.owned = len(owned)
    regular = sorted(
        player
        for player in owned
        if is_regular_starter(results.matches_before(player, deadline_at))
    )
    outcome.checked = regular
    reading = None
    names = load_names(session, season)
    for player in regular:
        settlement = results.settle_match(player, gameweek, deadline_at)
        if settlement.match is None:
            outcome.unsettled[settlement.reason or "no_match"] += 1
            continue
        match = settlement.match
        if match.started is None:
            outcome.unsettled["start_unknown"] += 1
            continue
        if match.started:
            continue
        outcome.did_not_start += 1
        card = cards.get(player)
        if isinstance(card, NotStored):
            outcome.card_not_stored += 1
        elif card is not None:
            if card.event_type in WARNING_EVENTS:
                outcome.warned += 1
            else:
                outcome.reassured += 1
        else:
            if reading is None:
                reading = read_window(session, config, settled)
            player_names = names.get(player, PlayerNames(str(player), ()))
            group, posts = classify_missed(reading, player, player_names)
            outcome.missed.append(
                MissedPlayer(gameweek, player, player_names.web_name, group, match, posts)
            )
    return outcome
