import re
import threading
from dataclasses import replace
from datetime import timedelta

from sqlmodel import Session, select

from app.alerts.breaking import run_breaking
from app.alerts.models import Alert, AlertSummary
from app.alerts.render import load_template
from app.alerts.service import build_slot_alert, run_slot
from app.corroboration.runtime import sql_only_runtime
from app.corroboration.tracing import LangfuseCorroborationTracer
from tests.alerts.summary.fakes import (
    FakeSummaryWriter,
    RecordingTracer,
)
from tests.alerts.summary.fakes import (
    runtime as summary_runtime,
)
from tests.alerts.test_breaking import NEWS_AT, add_late, minutes, world
from tests.alerts.test_slots import DIGEST_KEY, REAL, seed, setup
from tests.corroboration.fakes import FakeLangfuseClient
from tests.corroboration.helpers import ISAK, NOW, SAKA, add_claim

LINE = "Uraz kostki, przerwa na kilka tygodni."
TEMPLATE = load_template()
OTHER_CLUB = {"Arsenal": "Newcastle", "Newcastle": "Arsenal"}


def other_club_line(item):
    # names a season club that is not the player's, which only the season's club list allows
    return f"Uraz kostki przed meczem z {OTHER_CLUB[item.club]}."


def summary_rows(db):
    with Session(db) as session:
        return list(session.exec(select(AlertSummary).order_by(AlertSummary.id)).all())


def slot_world(db, writer, tracer=None, workers=1, corroboration=None):
    seed(db)
    add_claim(db, 1, SAKA, "out", created_at=NOW - timedelta(hours=3), author="a1")
    add_claim(
        db, 2, ISAK, "doubt", created_at=NOW - timedelta(hours=3), author="a2", mention="Isak"
    )
    runtime, channel, clock = setup(db, corroboration=corroboration, workers=workers)
    runtime = replace(runtime, summary=summary_runtime(writer, tracer))
    return runtime, channel, clock


def draft(db, runtime, clock):
    return build_slot_alert(db, runtime, REAL, "digest", 120, clock.now(), set())


def test_summary_on_and_off_give_the_same_alert_but_the_line(db):
    runtime, channel, clock = slot_world(db, FakeSummaryWriter(LINE, LINE))
    with_summary = draft(db, runtime, clock)
    without = draft(db, replace(runtime, summary=None), clock)

    assert LINE in with_summary.message.text
    assert [r.listed.player.fpl_id for r in with_summary.reports] == [
        r.listed.player.fpl_id for r in without.reports
    ]
    for on, off in zip(with_summary.reports, without.reports, strict=True):
        assert on.corroboration == off.corroboration
        assert on.new_x_ids == off.new_x_ids
    assert with_summary.posts == without.posts
    assert with_summary.message.title == without.message.title
    stripped = "\n".join(line for line in with_summary.message.text.split("\n") if line != LINE)
    assert stripped == without.message.text
    html_without_lines = re.sub(
        rf"<div[^>]*>{re.escape(LINE)}</div>\n", "", with_summary.message.html
    )
    share = r'href="https://wa\.me/[^"]*"'  # the share link carries the text, line included
    assert re.sub(share, "", html_without_lines) == re.sub(share, "", without.message.html)


def test_slot_summary_runs_in_the_pool_thread_after_corroboration(db):
    writer = FakeSummaryWriter(LINE, LINE)
    runtime, channel, clock = slot_world(db, writer, workers=2)

    draft(db, runtime, clock)

    assert writer.threads
    for thread in writer.threads:
        assert thread is not threading.main_thread()
        assert "ThreadPoolExecutor" in thread.name
    texts = {post.text for item in writer.calls for post in item.posts}
    assert any("post 1 about Saka" in text for text in texts)  # the corroborated anchor


def test_slot_alert_records_one_row_per_attempt_with_the_alert_id(db):
    tracer = RecordingTracer()
    writer = FakeSummaryWriter("Uraz kostki, przerwa 9 tygodni.", LINE, LINE)
    corroboration = sql_only_runtime(
        "test", LangfuseCorroborationTracer(FakeLangfuseClient(trace_id="corr-trace"))
    )
    runtime, channel, clock = slot_world(db, writer, tracer, corroboration=corroboration)

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"

    rows = summary_rows(db)
    with Session(db) as session:
        alert = session.exec(select(Alert).where(Alert.key == DIGEST_KEY)).one()
    assert {row.alert_id for row in rows} == {alert.id}
    by_player = {}
    for row in rows:
        by_player.setdefault(row.player_fpl_id, []).append((row.attempt, row.outcome))
    assert sorted(map(sorted, by_player.values())) == [
        [(1, "generated")],
        [(1, "rejected"), (2, "generated")],
    ]
    assert len(rows) == 3
    rejected = next(row for row in rows if row.outcome == "rejected")
    assert rejected.failed_check == "numbers" and rejected.model == "fake/model"
    assert rejected.prompt_version.startswith("alert_summary@")
    assert rejected.input_tokens == 10 and rejected.cost_usd == 0.001
    assert channel.calls[0].text.count(LINE) == 2
    # every attempt joins its player's corroboration trace
    assert {row.trace_id for row in rows} == {"corr-trace"}
    assert {score[0] for score in tracer.scores} == {"corr-trace"}


def test_a_slot_line_may_name_another_club_of_the_season(db):
    writer = FakeSummaryWriter(other_club_line, other_club_line)
    runtime, channel, clock = slot_world(db, writer)

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"

    assert [row.outcome for row in summary_rows(db)] == ["generated", "generated"]
    assert "przed meczem z Newcastle." in channel.calls[0].text
    assert "przed meczem z Arsenal." in channel.calls[0].text


def test_failing_summaries_still_send_the_alert(db):
    writer = FakeSummaryWriter(*[RuntimeError("down")] * 6)
    runtime, channel, clock = slot_world(db, writer)

    assert run_slot(db, runtime, REAL, 0, clock) == "sent"

    assert channel.keys == [DIGEST_KEY]
    assert "Saka" in channel.calls[0].text and LINE not in channel.calls[0].text
    assert {row.outcome for row in summary_rows(db)} == {"failed"}


def test_a_skipped_news_slot_writes_no_summary_rows(db):
    runtime, channel, clock = slot_world(db, FakeSummaryWriter(LINE, LINE))
    run_slot(db, runtime, REAL, 0, clock)
    before = len(summary_rows(db))
    clock.advance(timedelta(minutes=90))

    assert run_slot(db, runtime, REAL, 1, clock) == "skipped"

    assert len(summary_rows(db)) == before


def test_breaking_alert_shows_the_summary_line(db):
    runtime, channel, clock = world(db)
    writer = FakeSummaryWriter(LINE)
    tracer = RecordingTracer()
    runtime = replace(runtime, summary=summary_runtime(writer, tracer))
    add_late(db, 2, at=95, finished=97)
    clock.advance(minutes(8))

    assert run_breaking(db, runtime, REAL, NEWS_AT, clock) == 1

    assert LINE in channel.calls[0].text
    assert LINE in channel.calls[0].html
    (row,) = summary_rows(db)
    assert (row.outcome, row.attempt, row.line) == ("generated", 1, LINE)
    assert row.trace_id == "span-trace"
    assert [span["name"] for span in tracer.spans] == ["breaking-alert-summary"]


def test_a_breaking_line_may_name_another_club_of_the_season(db):
    runtime, channel, clock = world(db)
    runtime = replace(runtime, summary=summary_runtime(FakeSummaryWriter(other_club_line)))
    add_late(db, 2, at=95, finished=97)
    clock.advance(minutes(8))

    assert run_breaking(db, runtime, REAL, NEWS_AT, clock) == 1

    assert [row.outcome for row in summary_rows(db)] == ["generated"]
    assert "przed meczem z Newcastle." in channel.calls[0].text


def test_breaking_alert_without_a_summary_runtime_is_unchanged(db):
    runtime, channel, clock = world(db)
    add_late(db, 2, at=95, finished=97)
    clock.advance(minutes(8))
    assert run_breaking(db, runtime, REAL, NEWS_AT, clock) == 1
    assert summary_rows(db) == []


def test_failing_breaking_summaries_still_send_the_alert(db):
    runtime, channel, clock = world(db)
    runtime = replace(runtime, summary=summary_runtime(FakeSummaryWriter(RuntimeError("down"))))
    add_late(db, 2, at=95, finished=97)
    clock.advance(minutes(8))

    assert run_breaking(db, runtime, REAL, NEWS_AT, clock) == 1

    assert LINE not in channel.calls[0].text
    assert [row.outcome for row in summary_rows(db)] == ["failed"]
