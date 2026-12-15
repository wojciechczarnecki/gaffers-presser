import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import partial
from typing import Literal

from sqlalchemy import Engine
from sqlmodel import Session

from app.alerts.config import AlertConfig
from app.alerts.players import listed_players
from app.alerts.render import GROUP_ORDER, render_alert
from app.alerts.schedule import resolve_slots
from app.alerts.schemas import AlertDeadline, ListedPlayer, PlayerReport, SummaryAttempt
from app.alerts.store import (
    IncludedCard,
    IncludedPost,
    alert_exists,
    included_origins,
    last_alert_as_of,
    post_origin_sets,
    record_alert,
)
from app.alerts.summary.card import club_names
from app.alerts.summary.service import SummaryRuntime, summarise_slot
from app.core.clock import Clock
from app.core.shutdown import Shutdown
from app.corroboration.runtime import sql_only_runtime
from app.corroboration.schemas import Corroboration
from app.corroboration.service import CorroborationRuntime, corroborate
from app.delivery.channels.base import Message
from app.delivery.service import DeliveryService
from app.extraction.linking import load_aliases
from app.extraction.store import first_extractions
from app.fpl.calendar import current_season
from app.fpl.deadlines import previous_gameweek_end, window_floor

logger = logging.getLogger(__name__)

SEARCH_FAILED_REASON = "the search part failed"
# players corroborated at once: each runs ~10 sequential judge calls, and one at a time a
# 47-player digest took 13 minutes; with the worker's other threads 6 stays within SQLAlchemy's
# default pool (5 + 10 overflow), so raising it means sizing the pool in `make_engine` too
CORROBORATION_WORKERS = 6


@dataclass(frozen=True)
class AlertsRuntime:
    config: AlertConfig
    league_ids: list[int]
    delivery: DeliveryService
    corroboration: CorroborationRuntime
    corroboration_workers: int = CORROBORATION_WORKERS
    stop_event: threading.Event = field(default_factory=threading.Event)
    summary: SummaryRuntime | None = None


@dataclass(frozen=True)
class SlotDraft:
    kind: Literal["digest", "news"]
    as_of: datetime
    message: Message | None
    reports: list[PlayerReport]
    posts: list[IncludedPost]

    @property
    def skipped(self) -> bool:
        return self.message is None


def alert_key(deadline: AlertDeadline, kind: str, suffix: int | str) -> str:
    return f"alert:{deadline.key}:{kind}:{suffix}"


def alert_window_start(
    session: Session, as_of: datetime, deadline: AlertDeadline, config: AlertConfig
) -> datetime:
    # the window starts after the last match of the previous gameweek that has ended by as_of
    # (its deadline when none has), but no further back than the lookback before the alert
    # deadline, so a long break does not fill alerts with stale news. Once all of that
    # gameweek's matches have ended, every alert of a deadline shares one window.
    return window_floor(
        previous_gameweek_end(session, as_of), deadline.deadline_at, config.max_lookback, as_of
    )


def shown_x_ids(result: Corroboration) -> set[int]:
    shown = {c.x_id for c in result.supporting + result.contradicting}
    if result.anchor is not None:
        shown.add(result.anchor.post.x_id)
    if result.reversed_post is not None:
        shown.add(result.reversed_post.x_id)
    return shown


@dataclass(frozen=True)
class Newness:
    included: set[int]
    since: datetime | None
    origins: dict[int, set[int]]
    first_extracted: dict[int, datetime]

    def is_new(self, x_id: int) -> bool:
        if self.origins.get(x_id, {x_id}) & self.included:
            return False
        first = self.first_extracted.get(x_id)
        # a post with no successful extraction can only be a judged one, never a
        # re-extraction, so it is new; a judged post that was extracted (with no event for
        # the player) is dated by its first extraction, like a claim
        return self.since is None or first is None or first > self.since

    def with_posts(self, session: Session, x_ids: set[int]) -> "Newness":
        origins_missing = [x for x in x_ids if x not in self.origins]
        first_missing = [x for x in x_ids if x not in self.first_extracted]
        if not origins_missing and not first_missing:
            return self
        return replace(
            self,
            origins={**self.origins, **post_origin_sets(session, origins_missing)},
            first_extracted={**self.first_extracted, **first_extractions(session, first_missing)},
        )


def corroborate_player(
    engine: Engine,
    runtime: CorroborationRuntime,
    listed: ListedPlayer,
    as_of: datetime,
    since: datetime,
    new_since: datetime | None,
    newness: Newness,
    summary: SummaryRuntime | None = None,
) -> PlayerReport:
    search_failed = False
    try:
        result = corroborate(engine, listed.player, as_of, new_since, since=since, runtime=runtime)
    except Exception as exc:
        logger.warning("alert corroboration failed: %s", type(exc).__name__)
        search_failed = True
        result = corroborate(
            engine,
            listed.player,
            as_of,
            new_since,
            since=since,
            runtime=sql_only_runtime(SEARCH_FAILED_REASON, runtime.tracer),
        )
    shown = shown_x_ids(result)
    with Session(engine) as session:
        newness = newness.with_posts(session, shown)
    new_x_ids = frozenset(x_id for x_id in {*listed.claim_x_ids, *shown} if newness.is_new(x_id))
    player_report = PlayerReport(listed, result, new_x_ids, search_failed)
    if summary is None:
        return player_report
    # the summary runs in this pool thread, right after the player's corroboration
    return replace(player_report, summary=summarise_slot(summary, player_report, result.trace_id))


def summary_attempts(reports: list[PlayerReport]) -> list[SummaryAttempt]:
    return [
        attempt
        for report in reports
        if report.summary is not None
        for attempt in report.summary.attempts
    ]


def included_rows(reports: list[PlayerReport]) -> list[IncludedPost]:
    rows = []
    for report in reports:
        if report.corroboration.anchor is None:
            # a player with no card shows no post, so none of its posts is used up
            continue
        player = report.listed.player
        shown = shown_x_ids(report.corroboration)
        for x_id in sorted({*report.listed.claim_x_ids, *shown}):
            freshness = "new" if x_id in report.new_x_ids else "context"
            rows.append(IncludedPost(player.season, player.fpl_id, x_id, freshness))
    return rows


def card_rows(reports: list[PlayerReport]) -> list[IncludedCard]:
    """The cards the alert shows: the conditions of `render.group_cards`."""
    rows = []
    for report in reports:
        result = report.corroboration
        if result.anchor is None or result.grade is None:
            continue
        if result.anchor.event_type not in GROUP_ORDER:
            continue
        player = report.listed.player
        rows.append(
            IncludedCard(
                player.season,
                player.fpl_id,
                result.anchor.event_type,
                result.grade.level,
                result.anchor.post.x_id,
            )
        )
    return rows


def sent_card_rows(delivery_status: str, reports: list[PlayerReport]) -> list[IncludedCard]:
    # `already_sent`: the e-mail carries the cards of an earlier draft whose recording failed;
    # `backfill-cards` reads them from its text
    return [] if delivery_status == "already_sent" else card_rows(reports)


def build_slot_alert(
    engine: Engine,
    runtime: AlertsRuntime,
    deadline: AlertDeadline,
    kind: Literal["digest", "news"],
    slot_minutes: int,
    as_of: datetime,
    included: set[int],
    new_since: datetime | None = None,
) -> SlotDraft:
    with Session(engine) as session:
        season = current_season(session)
        if season is None:
            return SlotDraft(kind, as_of, None, [], [])
        summary = (
            replace(runtime.summary, clubs=club_names(session, season))
            if runtime.summary is not None
            else None
        )
        start = alert_window_start(session, as_of, deadline, runtime.config)
        listed = listed_players(session, season, runtime.league_ids, start, as_of, runtime.config)
        all_claims = sorted({x for item in listed for x in item.claim_x_ids})
        newness = Newness(
            included,
            new_since,
            post_origin_sets(session, all_claims),
            first_extractions(session, all_claims),
        )

    if kind == "news":
        listed = [item for item in listed if any(newness.is_new(x) for x in item.claim_x_ids)]
        if not listed:
            return SlotDraft(kind, as_of, None, [], [])

    corroboration = runtime.corroboration
    if corroboration.embedder is not None:
        corroboration = replace(corroboration, player_aliases=load_aliases()[0])
    corroborate_one = partial(
        corroborate_player,
        engine,
        corroboration,
        as_of=as_of,
        since=start,
        new_since=new_since,
        newness=newness,
        summary=summary,
    )

    def corroborate_unless_stopped(item: ListedPlayer) -> PlayerReport:
        if runtime.stop_event.is_set():
            raise Shutdown
        return corroborate_one(item)

    # every player is its own trace, so the tracing context of a worker thread is its own;
    # `map` keeps the order of `listed`, so the alert reads the same as one built in turn
    pool = ThreadPoolExecutor(max_workers=runtime.corroboration_workers)
    try:
        reports = list(pool.map(corroborate_unless_stopped, listed))
    except BaseException:
        # the pool's threads are joined at exit: queued players must not run after a failure
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    pool.shutdown()
    if runtime.stop_event.is_set():
        # judge calls stopped mid-player leave posts unjudged: such an alert is never sent
        raise Shutdown
    if kind == "news" and all(report.corroboration.anchor is None for report in reports):
        return SlotDraft(kind, as_of, None, reports, [])
    message = render_alert(kind, deadline, as_of, reports)
    return SlotDraft(kind, as_of, message, reports, included_rows(reports))


def run_slot(
    engine: Engine,
    runtime: AlertsRuntime,
    deadline: AlertDeadline,
    slot_index: int,
    clock: Clock,
) -> str:
    slot = resolve_slots(runtime.config.slots, deadline.deadline_at).minutes[slot_index]
    kind: Literal["digest", "news"] = "digest" if slot_index == 0 else "news"
    key = alert_key(deadline, kind, slot)
    as_of = clock.now()
    if as_of >= deadline.deadline_at:
        logger.info("alert %s not built: the deadline has passed", key)
        return "cutoff"
    with Session(engine) as session:
        if alert_exists(session, key):
            return "exists"
        included = included_origins(session, deadline.key)
        previous = last_alert_as_of(session, deadline.key)

    draft = build_slot_alert(
        engine, runtime, deadline, kind, slot, as_of, included, new_since=previous
    )
    if draft.message is None:
        record_alert(
            engine,
            key=key,
            deadline=deadline,
            kind=kind,
            slot_minutes=slot,
            trigger_x_id=None,
            as_of=as_of,
            status="skipped",
            delivery_log_id=None,
            posts=[],
            recorded_at=clock.now(),
        )
        logger.info("alert %s skipped: nothing new", key)
        return "skipped"

    if clock.now() >= deadline.deadline_at:
        logger.info("alert %s not sent: the deadline has passed", key)
        return "cutoff"
    outcome = runtime.delivery.send(key, "alert", draft.message)
    if outcome.status == "disabled":
        return "disabled"
    status = "failed" if outcome.status == "failed" else "sent"
    record_alert(
        engine,
        key=key,
        deadline=deadline,
        kind=kind,
        slot_minutes=slot,
        trigger_x_id=None,
        as_of=as_of,
        status=status,
        delivery_log_id=outcome.log_id,
        posts=draft.posts,
        recorded_at=clock.now(),
        summaries=summary_attempts(draft.reports),
        cards=sent_card_rows(outcome.status, draft.reports),
    )
    logger.info(
        "alert %s %s: players=%d posts=%d",
        key,
        status,
        len(draft.reports),
        len(draft.posts),
    )
    return status
