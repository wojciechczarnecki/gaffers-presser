import threading
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlmodel import Session, select

from app.alerts.config import AlertConfig
from app.alerts.models import Alert, AlertCard, AlertPost
from app.alerts.render import load_template
from app.alerts.schemas import AlertDeadline
from app.alerts.service import build_slot_alert, run_slot
from app.core.shutdown import Shutdown
from app.delivery.channels.base import ChannelRejectedError
from app.delivery.models import DeliveryLog
from tests.alerts.helpers import (
    SEASON,
    alerts_runtime,
    embed_tweet,
    scripted_corroboration,
    seed_league,
)
from tests.corroboration.helpers import (
    ISAK,
    NOW,
    SAKA,
    add_claim,
    add_extraction,
    add_fixture,
    seed_reference,
)
from tests.delivery.fakes import FakeChannel, FixedClock
from tests.retrieval.helpers import add_tweet
from tests.tweets.membership_helpers import set_members

TEMPLATE = load_template()
PREVIOUS = NOW - timedelta(days=3)
DEADLINE_AT = NOW + timedelta(hours=2)  # the digest is due at NOW, the news at NOW + 90 min
REAL = AlertDeadline(f"{SEASON}:gw6", DEADLINE_AT, False, SEASON, 6)
REHEARSAL = AlertDeadline("rehearsal:2026-09-29T20:00Z", DEADLINE_AT, True, None, None)
DIGEST_KEY = "alert:2026/27:gw6:digest:120"
NEWS_KEY = "alert:2026/27:gw6:news:30"
MARKER = TEMPLATE["sources"]["new_marker"]


def seed(db):
    seed_reference(db, {5: PREVIOUS, 6: DEADLINE_AT})
    seed_league(
        db,
        1,
        {10: ("Jan Kowalski", "Kowalski FC")},
        {10: {5: [SAKA, ISAK]}},
    )


def setup(db, corroboration=None, channel=None, at=NOW, config=None, workers=1):
    clock = FixedClock(at)
    channel = channel or FakeChannel(["msg-1"])
    runtime = alerts_runtime(db, channel, clock, corroboration, config=config, workers=workers)
    return runtime, channel, clock


def alerts(db):
    with Session(db) as session:
        return list(session.exec(select(Alert).order_by(Alert.id)).all())


def alert_posts(db, key):
    with Session(db) as session:
        alert = session.exec(select(Alert).where(Alert.key == key)).one()
        rows = session.exec(select(AlertPost).where(AlertPost.alert_id == alert.id)).all()
        return {(row.player_fpl_id, row.tweet_x_id): row.freshness for row in rows}


def test_digest_covers_previous_deadline_to_slot_with_full_corroboration(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=PREVIOUS - timedelta(hours=1), author="before")
    add_claim(db, 2, SAKA, "out", created_at=NOW - timedelta(hours=5), author="a2")
    add_claim(db, 3, SAKA, "out", created_at=NOW - timedelta(hours=2), author="a3")
    add_claim(db, 4, SAKA, "out", created_at=NOW + timedelta(minutes=5), author="after")
    add_tweet(db, 10, "Saka is out for weeks", created_at=NOW - timedelta(hours=1), author="j1")
    corroboration, fake = scripted_corroboration("contradicts")
    runtime, channel, clock = setup(db, corroboration)

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"

    assert channel.keys == [DIGEST_KEY]
    assert len(fake.received_messages) == 1
    (row,) = alerts(db)
    assert (row.key, row.kind, row.slot_minutes, row.status, row.as_of) == (
        DIGEST_KEY,
        "digest",
        120,
        "sent",
        NOW,
    )
    assert row.deadline_key == REAL.key
    with Session(db) as session:
        delivery = session.exec(select(DeliveryLog)).one()
    assert row.delivery_log_id == delivery.id and delivery.status == "sent"
    assert alert_posts(db, DIGEST_KEY) == {
        (SAKA, 2): "new",
        (SAKA, 3): "new",
        (SAKA, 10): "new",
    }
    assert "Saka" in channel.calls[0].text
    assert "https://x.com/j1/status/10" in channel.calls[0].text
    assert "status/1\n" not in channel.calls[0].text


def test_digest_without_claims_says_no_news(db):
    seed(db)
    runtime, channel, clock = setup(db)

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"

    assert len(channel.calls) == 1
    text = channel.calls[0].text
    assert TEMPLATE["digest"]["empty"] in text
    assert alert_posts(db, DIGEST_KEY) == {}


def test_news_reports_only_players_with_unincluded_posts_and_marks_new(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    add_claim(
        db, 2, ISAK, "doubt", created_at=NOW - timedelta(hours=3), author="a2", mention="Isak"
    )
    runtime, channel, clock = setup(db)
    run_slot(db, runtime, REAL, 0, clock)
    add_claim(db, 3, SAKA, "out", created_at=NOW + timedelta(minutes=20), author="a3")
    clock.advance(timedelta(minutes=90))

    assert run_slot(db, runtime, REAL, 1, clock) == "sent"

    assert channel.keys == [DIGEST_KEY, NEWS_KEY]
    news = channel.calls[1].text
    assert "Saka" in news and "Isak" not in news
    marked = [line for line in news.splitlines() if MARKER in line]
    assert len(marked) == 1 and "status/3" in marked[0]
    assert alert_posts(db, NEWS_KEY) == {(SAKA, 1): "context", (SAKA, 3): "new"}


def test_a_reextracted_old_post_is_not_new(db):
    seed(db)
    add_claim(db, 1, None, created_at=NOW - timedelta(hours=3), author="a1")
    runtime, channel, clock = setup(db)
    run_slot(db, runtime, REAL, 0, clock)
    # the owner re-extracts the window later: the old post now names Saka
    add_extraction(db, 1, SAKA, "out", finished_at=NOW + timedelta(minutes=20))
    clock.advance(timedelta(minutes=90))

    assert run_slot(db, runtime, REAL, 1, clock) == "skipped"

    assert len(channel.calls) == 1
    assert alert_posts(db, NEWS_KEY) == {}


def test_a_late_ingested_post_first_extracted_after_the_digest_is_new(db):
    seed(db)
    runtime, channel, clock = setup(db)
    run_slot(db, runtime, REAL, 0, clock)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1", finished=1200)
    clock.advance(timedelta(minutes=90))

    assert run_slot(db, runtime, REAL, 1, clock) == "sent"

    news = channel.calls[1].text
    marked = [line for line in news.splitlines() if MARKER in line]
    assert len(marked) == 1 and "status/1" in marked[0]
    assert alert_posts(db, NEWS_KEY) == {(SAKA, 1): "new"}


def test_a_failed_then_retried_extraction_after_the_digest_is_new(db):
    seed(db)
    add_tweet(db, 1, "Saka is out", created_at=NOW - timedelta(hours=3), author="a1")
    add_extraction(db, 1, None, status="failed", finished_at=NOW - timedelta(hours=1))
    runtime, channel, clock = setup(db)
    run_slot(db, runtime, REAL, 0, clock)
    add_extraction(db, 1, SAKA, "out", finished_at=NOW + timedelta(minutes=20))
    clock.advance(timedelta(minutes=90))

    assert run_slot(db, runtime, REAL, 1, clock) == "sent"

    assert alert_posts(db, NEWS_KEY) == {(SAKA, 1): "new"}


def test_a_judged_post_first_extracted_before_the_digest_is_context(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    # extracted before the digest with no event for Saka; only the news alert's judge shows it
    add_claim(db, 10, None, created_at=NOW - timedelta(hours=1), author="j1", text="Saka update")
    corroboration, _ = scripted_corroboration("related", "contradicts")
    runtime, channel, clock = setup(db, corroboration)
    run_slot(db, runtime, REAL, 0, clock)
    assert "status/10" not in channel.calls[0].text
    add_claim(db, 3, SAKA, "out", created_at=NOW + timedelta(minutes=20), author="a3")
    clock.advance(timedelta(minutes=90))

    assert run_slot(db, runtime, REAL, 1, clock) == "sent"

    news = channel.calls[1].text
    assert "https://x.com/j1/status/10" in news
    marked = [line for line in news.splitlines() if MARKER in line]
    assert len(marked) == 1 and "status/3" in marked[0]
    assert alert_posts(db, NEWS_KEY) == {
        (SAKA, 1): "context",
        (SAKA, 3): "new",
        (SAKA, 10): "context",
    }


def test_a_judged_post_with_no_extraction_created_after_the_digest_is_new(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    runtime, channel, clock = setup(db, scripted_corroboration("contradicts")[0])
    run_slot(db, runtime, REAL, 0, clock)
    add_claim(db, 3, SAKA, "out", created_at=NOW + timedelta(minutes=20), author="a3")
    add_tweet(db, 10, "Saka is fine", created_at=NOW + timedelta(minutes=30), author="j1")
    clock.advance(timedelta(minutes=90))

    assert run_slot(db, runtime, REAL, 1, clock) == "sent"

    news = channel.calls[1].text
    assert f"https://x.com/j1/status/10{MARKER}" in news
    assert alert_posts(db, NEWS_KEY) == {(SAKA, 1): "context", (SAKA, 3): "new", (SAKA, 10): "new"}


def test_an_own_account_reversal_records_the_reversed_post(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=5), author="a1")
    runtime, channel, clock = setup(db)
    run_slot(db, runtime, REAL, 0, clock)
    # the same reporter reverses the story: the out post is neither supporting nor contradicting
    add_claim(
        db, 2, SAKA, "available", "confirmed", created_at=NOW + timedelta(minutes=20), author="a1"
    )
    clock.advance(timedelta(minutes=90))

    assert run_slot(db, runtime, REAL, 1, clock) == "sent"

    news = channel.calls[1].text
    assert TEMPLATE["category"]["available"] in news
    assert TEMPLATE["note"]["earlier"] + " @a1," in news
    assert alert_posts(db, NEWS_KEY) == {(SAKA, 1): "context", (SAKA, 2): "new"}


def test_a_judged_support_is_not_an_included_post(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    add_tweet(db, 10, "Saka tips: too early to say", created_at=NOW - timedelta(hours=1))
    corroboration, fake = scripted_corroboration("supports")
    runtime, channel, clock = setup(db, corroboration)

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"

    assert len(fake.received_messages) == 1
    assert alert_posts(db, DIGEST_KEY) == {(SAKA, 1): "new"}
    assert "status/10" not in channel.calls[0].text


def test_news_with_nothing_new_is_skipped(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    runtime, channel, clock = setup(db)
    run_slot(db, runtime, REAL, 0, clock)
    clock.advance(timedelta(minutes=90))

    assert run_slot(db, runtime, REAL, 1, clock) == "skipped"

    assert len(channel.calls) == 1
    news = alerts(db)[1]
    assert (news.key, news.status, news.delivery_log_id) == (NEWS_KEY, "skipped", None)
    assert alert_posts(db, NEWS_KEY) == {}


def test_news_with_only_a_non_reversing_available_post_is_skipped(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    runtime, channel, clock = setup(db)
    run_slot(db, runtime, REAL, 0, clock)
    add_claim(
        db,
        2,
        ISAK,
        "available",
        created_at=NOW + timedelta(minutes=20),
        author="a2",
        mention="Isak",
    )
    clock.advance(timedelta(minutes=90))

    assert run_slot(db, runtime, REAL, 1, clock) == "skipped"

    assert len(channel.calls) == 1
    news = alerts(db)[1]
    assert (news.key, news.status, news.delivery_log_id) == (NEWS_KEY, "skipped", None)
    assert alert_posts(db, NEWS_KEY) == {}


def test_a_player_without_a_card_uses_up_no_post(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    add_claim(
        db, 2, ISAK, "available", created_at=NOW - timedelta(hours=2), author="a2", mention="Isak"
    )
    runtime, channel, clock = setup(db)

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"

    assert "Isak" not in channel.calls[0].text
    assert alert_posts(db, DIGEST_KEY) == {(SAKA, 1): "new"}


def test_repeated_run_sends_once(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    runtime, channel, clock = setup(db)

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"
    assert run_slot(db, runtime, REAL, 0, clock) == "exists"

    assert len(channel.calls) == 1 and len(alerts(db)) == 1


def test_lost_record_after_send_is_recovered_without_resend(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    runtime, channel, clock = setup(db)
    run_slot(db, runtime, REAL, 0, clock)
    (first,) = alerts(db)
    with Session(db) as session:
        session.exec(AlertCard.__table__.delete())
        session.exec(AlertPost.__table__.delete())
        session.exec(Alert.__table__.delete())
        session.commit()

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"

    assert len(channel.calls) == 1
    (again,) = alerts(db)
    assert again.status == "sent" and again.delivery_log_id == first.delivery_log_id


def test_restart_sends_missed_slot_up_to_send_time(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    add_claim(db, 2, SAKA, "out", created_at=NOW + timedelta(minutes=30), author="a2")
    add_claim(db, 3, SAKA, "out", created_at=NOW + timedelta(minutes=99), author="a3")
    add_claim(db, 4, SAKA, "out", created_at=NOW + timedelta(minutes=105), author="a4")
    runtime, channel, clock = setup(db, at=DEADLINE_AT - timedelta(minutes=20))

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"

    (row,) = alerts(db)
    assert row.as_of == DEADLINE_AT - timedelta(minutes=20)
    assert alert_posts(db, DIGEST_KEY) == {(SAKA, 1): "new", (SAKA, 2): "new", (SAKA, 3): "new"}


class JumpingClock(FixedClock):
    def __init__(self, first, later):
        super().__init__(first)
        self.later = later
        self.calls = 0

    def now(self):
        self.calls += 1
        return self._now if self.calls == 1 else self.later


def test_no_send_at_or_after_deadline(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    channel = FakeChannel(["msg-1"])
    clock = JumpingClock(DEADLINE_AT - timedelta(seconds=30), DEADLINE_AT + timedelta(seconds=1))
    runtime = alerts_runtime(db, channel, clock)

    assert run_slot(db, runtime, REAL, 0, clock) == "cutoff"

    assert channel.calls == [] and alerts(db) == []

    at_deadline = FixedClock(DEADLINE_AT)
    assert run_slot(db, alerts_runtime(db, channel, at_deadline), REAL, 0, at_deadline) == "cutoff"
    assert channel.calls == [] and alerts(db) == []


def test_failed_delivery_recorded_and_not_retried(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    channel = FakeChannel([ChannelRejectedError("rejected", 422)])
    runtime, channel, clock = setup(db, channel=channel)

    assert run_slot(db, runtime, REAL, 0, clock) == "failed"
    assert run_slot(db, runtime, REAL, 0, clock) == "exists"
    clock.advance(timedelta(minutes=90))
    assert run_slot(db, runtime, REAL, 1, clock) == "skipped"

    assert len(channel.calls) == 1
    first, news = alerts(db)
    assert (first.status, news.status) == ("failed", "skipped")
    with Session(db) as session:
        assert session.exec(select(DeliveryLog)).one().status == "failed"
    assert alert_posts(db, DIGEST_KEY) == {(SAKA, 1): "new"}


@pytest.mark.parametrize("workers", [1, 2])
def test_failed_corroboration_falls_back_to_sql_with_note(db, monkeypatch, workers):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    add_claim(
        db, 2, ISAK, "doubt", created_at=NOW - timedelta(hours=3), author="a2", mention="Isak"
    )
    add_tweet(db, 10, "Saka and Isak news", created_at=NOW - timedelta(hours=1), author="j1")
    embed_tweet(db, 10)
    corroboration, _ = scripted_corroboration("supports", "supports")
    runtime, channel, clock = setup(db, corroboration, workers=workers)
    from app.alerts import service

    real = service.corroborate

    def flaky(engine, player, as_of, new_since=None, **kwargs):
        if kwargs["runtime"].embedder is not None and player.fpl_id == ISAK:
            raise RuntimeError("search exploded")
        return real(engine, player, as_of, new_since, **kwargs)

    monkeypatch.setattr(service, "corroborate", flaky)

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"

    text = channel.calls[0].text
    assert "Isak" in text and "Saka" in text
    assert text.count(TEMPLATE["note"]["search_failed"]) == 1
    isak_section = text[text.index("Isak") :]
    assert TEMPLATE["note"]["search_failed"] in isak_section
    assert TEMPLATE["note"]["search_failed"] not in text[: text.index("Isak")]


def test_rehearsal_alerts_do_not_count_for_the_real_deadline(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    runtime, channel, clock = setup(db)
    rehearsal_news_key = "alert:rehearsal:2026-09-29T20:00Z:news:30"

    assert run_slot(db, runtime, REHEARSAL, 0, clock) == "sent"
    clock.advance(timedelta(minutes=90))
    assert run_slot(db, runtime, REHEARSAL, 1, clock) == "skipped"
    clock.advance(-timedelta(minutes=90))

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"
    clock.advance(timedelta(minutes=90))
    assert run_slot(db, runtime, REAL, 1, clock) == "skipped"

    assert channel.keys == [
        "alert:rehearsal:2026-09-29T20:00Z:digest:120",
        DIGEST_KEY,
    ]
    assert alert_posts(db, DIGEST_KEY) == {(SAKA, 1): "new"}
    assert alert_posts(db, "alert:rehearsal:2026-09-29T20:00Z:digest:120") == {(SAKA, 1): "new"}
    assert "status/1" in channel.calls[1].text
    assert rehearsal_news_key in {a.key for a in alerts(db)}


def test_window_is_capped_by_the_lookback_after_a_long_break(db):
    seed(db)  # the previous deadline is 3 days before the digest
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(days=2), author="old")
    add_claim(
        db, 2, ISAK, "doubt", created_at=NOW - timedelta(days=2), author="old", mention="Isak"
    )
    add_claim(db, 3, SAKA, "out", created_at=NOW - timedelta(hours=5), author="fresh")
    config = AlertConfig((120, 30), 3, Decimal("15"), None, max_lookback=timedelta(days=1))
    runtime, channel, clock = setup(db, config=config)

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"

    text = channel.calls[0].text
    assert "Saka" in text and "Isak" not in text
    assert "status/3" in text and "status/1" not in text
    assert alert_posts(db, DIGEST_KEY) == {(SAKA, 3): "new"}


def test_window_is_the_same_for_every_alert_of_a_deadline(db):
    from app.alerts.service import alert_window_start

    seed(db)
    config = AlertConfig((120, 30), 3, Decimal("15"), None, max_lookback=timedelta(days=1))
    with Session(db) as session:
        starts = {
            alert_window_start(session, NOW + offset, REAL, config)
            for offset in (timedelta(0), timedelta(minutes=90), timedelta(minutes=115))
        }
        assert starts == {DEADLINE_AT - timedelta(days=1)}
        # with a short break the previous deadline is the start
        long = replace(config, max_lookback=timedelta(days=30))
        assert alert_window_start(session, NOW, REAL, long) == PREVIOUS


def test_context_post_absent_from_digest_and_counts(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="member")
    add_claim(
        db,
        2,
        SAKA,
        "out",
        created_at=NOW - timedelta(hours=2),
        author="outsider",
        embedded=True,
    )
    set_members(db, ["member"])
    runtime, channel, clock = setup(db)

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"

    assert alert_posts(db, DIGEST_KEY) == {(SAKA, 1): "new"}
    assert "status/2" not in channel.calls[0].text


def test_quoted_post_included_once_across_slots(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="outsider")
    add_tweet(
        db,
        2,
        "confirmed",
        author="member",
        quoted_x_id=1,
        created_at=NOW - timedelta(hours=2),
    )
    add_extraction(db, 2, None)
    set_members(db, ["member"])
    runtime, channel, clock = setup(db)

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"
    assert alert_posts(db, DIGEST_KEY) == {(SAKA, 1): "new"}

    clock.advance(timedelta(minutes=90))
    assert run_slot(db, runtime, REAL, 1, clock) == "skipped"
    assert channel.keys == [DIGEST_KEY]


def test_players_are_corroborated_at_once_in_the_order_of_one_at_a_time(db, monkeypatch):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    add_claim(
        db, 2, ISAK, "doubt", created_at=NOW - timedelta(hours=2), author="a2", mention="Isak"
    )
    from app.alerts import service

    in_turn, _, _ = setup(db)
    expected = build_slot_alert(db, in_turn, REAL, "digest", 120, NOW, set())

    real = service.corroborate
    both_running = threading.Barrier(2, timeout=5)
    alone = []

    def together(engine, player, as_of, new_since=None, **kwargs):
        # breaks after 5 s unless the other player is being corroborated at the same time
        try:
            both_running.wait()
        except threading.BrokenBarrierError:
            alone.append(player.fpl_id)
        return real(engine, player, as_of, new_since, **kwargs)

    monkeypatch.setattr(service, "corroborate", together)
    at_once, _, _ = setup(db, workers=2)
    draft = build_slot_alert(db, at_once, REAL, "digest", 120, NOW, set())

    assert alone == []
    assert [r.listed.player.fpl_id for r in draft.reports] == [
        r.listed.player.fpl_id for r in expected.reports
    ]
    assert draft.message == expected.message
    assert draft.posts == expected.posts


def seed_two_players(db):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    add_claim(
        db, 2, ISAK, "doubt", created_at=NOW - timedelta(hours=2), author="a2", mention="Isak"
    )


def test_a_stop_mid_digest_sends_nothing_and_starts_no_more_players(db, monkeypatch):
    seed_two_players(db)
    runtime, channel, clock = setup(db)
    from app.alerts import service

    real = service.corroborate
    started = []

    def stopping(engine, player, as_of, new_since=None, **kwargs):
        started.append(player.fpl_id)
        runtime.stop_event.set()
        return real(engine, player, as_of, new_since, **kwargs)

    monkeypatch.setattr(service, "corroborate", stopping)

    with pytest.raises(Shutdown):
        run_slot(db, runtime, REAL, 0, clock)

    assert len(started) == 1
    assert channel.calls == []
    assert alerts(db) == []


def test_a_stop_after_the_last_player_still_sends_nothing(db, monkeypatch):
    seed_two_players(db)
    runtime, channel, clock = setup(db, workers=2)
    from app.alerts import service

    real = service.corroborate
    started = []

    def stopping_last(engine, player, as_of, new_since=None, **kwargs):
        started.append(player.fpl_id)
        if len(started) == 2:
            runtime.stop_event.set()
        return real(engine, player, as_of, new_since, **kwargs)

    monkeypatch.setattr(service, "corroborate", stopping_last)

    with pytest.raises(Shutdown):
        run_slot(db, runtime, REAL, 0, clock)

    assert sorted(started) == sorted([SAKA, ISAK])
    assert channel.calls == []
    assert alerts(db) == []


def test_a_player_failing_even_without_search_fails_the_slot_unsent(db, monkeypatch):
    seed_two_players(db)
    runtime, channel, clock = setup(db, workers=2)
    from app.alerts import service

    def broken(engine, player, as_of, new_since=None, **kwargs):
        if player.fpl_id == SAKA:
            raise RuntimeError("database gone")
        return service_real(engine, player, as_of, new_since, **kwargs)

    service_real = service.corroborate
    monkeypatch.setattr(service, "corroborate", broken)

    with pytest.raises(RuntimeError, match="database gone"):
        run_slot(db, runtime, REAL, 0, clock)

    assert channel.calls == []
    assert alerts(db) == []


SAT_KICKOFF = PREVIOUS + timedelta(days=1, hours=-4)
LATE_KICKOFF = NOW - timedelta(days=1)


def window_starts(db, as_of):
    from app.alerts.service import alert_window_start

    config = AlertConfig((120, 30), 3, Decimal("15"), None)
    with Session(db) as session:
        return {
            "real": alert_window_start(session, as_of, REAL, config),
            "rehearsal": alert_window_start(session, as_of, REHEARSAL, config),
        }


def test_alert_window_starts_after_the_previous_gameweeks_last_match(db):
    seed(db)
    add_fixture(db, 1, 5, SAT_KICKOFF)
    add_fixture(db, 2, 5, LATE_KICKOFF)
    end = LATE_KICKOFF + timedelta(hours=2)
    assert end > PREVIOUS
    assert window_starts(db, NOW) == {"real": end, "rehearsal": end}


def test_the_digest_before_a_midweek_deadline_counts_only_ended_matches(db):
    seed(db)
    add_fixture(db, 1, 5, SAT_KICKOFF)
    add_fixture(db, 2, 5, NOW - timedelta(hours=1))
    starts = window_starts(db, NOW)["real"]
    assert starts == SAT_KICKOFF + timedelta(hours=2)
    assert starts <= NOW


def test_a_rehearsal_during_matches_counts_only_ended_matches(db):
    seed(db)
    add_fixture(db, 1, 5, SAT_KICKOFF)
    add_fixture(db, 2, 5, NOW - timedelta(hours=1))
    during = window_starts(db, NOW - timedelta(minutes=30))["rehearsal"]
    assert during == SAT_KICKOFF + timedelta(hours=2)
    before_any_ended = window_starts(db, SAT_KICKOFF + timedelta(hours=1))
    assert before_any_ended == {"real": PREVIOUS, "rehearsal": PREVIOUS}


def test_the_aliases_are_loaded_once_per_alert_not_per_player(db, monkeypatch):
    import app.alerts.service as service
    from app.extraction.linking import load_aliases
    from app.retrieval import variants

    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=5), author="a1")
    add_claim(db, 2, ISAK, "out", created_at=NOW - timedelta(hours=4), author="a2")
    loads = []

    def counted():
        loads.append(1)
        return load_aliases()

    def per_player(*args, **kwargs):
        raise AssertionError("corroboration must use the aliases loaded for the alert")

    monkeypatch.setattr(service, "load_aliases", counted)
    monkeypatch.setattr(variants, "load_aliases", per_player)
    corroboration, _ = scripted_corroboration()
    runtime, _, _ = setup(db, corroboration)

    draft = build_slot_alert(db, runtime, REAL, "digest", 120, NOW, set())

    assert len(draft.reports) == 2
    assert [r.corroboration.retrieval.status for r in draft.reports] == ["ran", "ran"]
    failures = [r.corroboration.retrieval.failure or "" for r in draft.reports]
    assert not [f for f in failures if f.startswith("retrieval failed")], failures
    assert loads == [1]
