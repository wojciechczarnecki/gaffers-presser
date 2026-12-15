import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import MetaData, Table, inspect
from sqlalchemy import text as sa_text
from sqlmodel import Session, SQLModel
from testcontainers.postgres import PostgresContainer

import app.alerts.models  # noqa: F401
import app.delivery.models  # noqa: F401
import app.extraction.models  # noqa: F401
import app.fpl.models  # noqa: F401
import app.presser.models  # noqa: F401
import app.retrieval.models  # noqa: F401
import app.tweets.models  # noqa: F401
import app.worker.models  # noqa: F401
from app.db.engine import make_engine
from app.db.upsert import upsert as live_upsert
from app.fpl.reference import apply_bootstrap
from app.fpl.schemas import Bootstrap
from app.retrieval.evaluation.dataset import CorpusPost
from app.retrieval.evaluation.schema import EVAL_SCHEMA, load_eval_corpus
from tests.conftest import BACKEND_DIR, run_alembic
from tests.fpl.fakes import DEFAULT_EXCLUDE, table_contents
from tests.fpl.payloads import load

NOW = datetime(2026, 9, 26, tzinfo=UTC)
OFF_LIST_COLUMNS = {"embedded", "quoted_x_id"}
BEFORE_GAMEWEEK_RANK = {"gameweek_rank"}
MATCH_STATS_COLUMNS = {"live_stats"}
MATCH_CHECK_COLUMNS = {"for_next_pl_match"}
BEFORE_OWNERSHIP = (
    DEFAULT_EXCLUDE
    | {"selected_by_percent"}
    | OFF_LIST_COLUMNS
    | BEFORE_GAMEWEEK_RANK
    | MATCH_STATS_COLUMNS
    | MATCH_CHECK_COLUMNS
)
BEFORE_MATCH_STATS = (
    DEFAULT_EXCLUDE
    | {"search_vector"}
    | OFF_LIST_COLUMNS
    | BEFORE_GAMEWEEK_RANK
    | MATCH_STATS_COLUMNS
    | MATCH_CHECK_COLUMNS
)
ALERT_TABLES = {"alert", "alert_post"}
PRE_0010_TABLES = set(SQLModel.metadata.tables.keys()) - {
    "list_membership",
    "presser",
    "player_fixture_stat",
    "alert_summary",
    "alert_card",
}


def _apply_bootstrap_at_revision(session: Session) -> None:
    def upsert_live_columns(session, model, rows, conflict_cols):
        table = Table(model.__tablename__, MetaData(), autoload_with=session.connection())
        names = {column.name for column in table.columns}
        live_upsert(
            session,
            SimpleNamespace(__table__=table),
            [{key: value for key, value in row.items() if key in names} for row in rows],
            conflict_cols,
        )

    with patch("app.fpl.reference.upsert", upsert_live_columns):
        apply_bootstrap(session, Bootstrap.model_validate(load("bootstrap-static")), NOW)


@pytest.fixture(scope="module")
def migration_url():
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        yield container.get_connection_url()


def test_upgrade_downgrade_upgrade(migration_url):
    engine = make_engine(migration_url)

    run_alembic(migration_url, "upgrade", "head")
    with engine.connect() as conn:
        tables = set(inspect(conn).get_table_names())
    assert tables == set(SQLModel.metadata.tables.keys()) | {"alembic_version"}

    run_alembic(migration_url, "downgrade", "base")
    with engine.connect() as conn:
        tables = set(inspect(conn).get_table_names())
    assert tables == {"alembic_version"}

    run_alembic(migration_url, "upgrade", "head")
    with engine.connect() as conn:
        tables = set(inspect(conn).get_table_names())
    assert tables == set(SQLModel.metadata.tables.keys()) | {"alembic_version"}


def test_models_match_migration(migration_url):
    run_alembic(migration_url, "upgrade", "head")
    engine = make_engine(migration_url)
    with engine.connect() as conn:
        context = MigrationContext.configure(conn)
        diff = compare_metadata(context, SQLModel.metadata)
    assert diff == []


def test_job_run_migration_keeps_collector_data():
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0001")
        engine = make_engine(url)

        with Session(engine) as session:
            _apply_bootstrap_at_revision(session)
            session.commit()

        collector_tables = (
            PRE_0010_TABLES
            - ALERT_TABLES
            - {
                "job_run",
                "tweet",
                "tweet_poll",
                "extraction",
                "extraction_event",
                "post_embedding",
                "delivery_log",
            }
        )
        with Session(engine) as session:
            before = table_contents(session, exclude=BEFORE_OWNERSHIP, tables=collector_tables)

        run_alembic(url, "upgrade", "0002")
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
        assert "job_run" in tables
        with Session(engine) as session:
            assert (
                table_contents(session, exclude=BEFORE_OWNERSHIP, tables=collector_tables) == before
            )

        run_alembic(url, "downgrade", "-1")
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
        assert "job_run" not in tables
        with Session(engine) as session:
            assert (
                table_contents(session, exclude=BEFORE_OWNERSHIP, tables=collector_tables) == before
            )


def test_tweet_migration_adds_only_new_tables():
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0002")
        engine = make_engine(url)

        with Session(engine) as session:
            _apply_bootstrap_at_revision(session)
            session.commit()
        with engine.begin() as conn:
            conn.execute(
                sa_text(
                    "INSERT INTO job_run (job, season, gameweek_fpl_id, started_at,"
                    " finished_at, outcome) VALUES ('reference_sync', NULL, NULL,"
                    " :now, :now, 'succeeded')"
                ),
                {"now": NOW},
            )

        other_tables = (
            PRE_0010_TABLES
            - ALERT_TABLES
            - {
                "tweet",
                "tweet_poll",
                "extraction",
                "extraction_event",
                "post_embedding",
                "delivery_log",
            }
        )
        with Session(engine) as session:
            before = table_contents(session, exclude=BEFORE_OWNERSHIP, tables=other_tables)

        run_alembic(url, "upgrade", "0003")
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
        assert {"tweet", "tweet_poll"} <= tables
        with Session(engine) as session:
            assert table_contents(session, exclude=BEFORE_OWNERSHIP, tables=other_tables) == before

        run_alembic(url, "downgrade", "-1")
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
        assert "tweet" not in tables
        assert "tweet_poll" not in tables
        assert "job_run" in tables
        with Session(engine) as session:
            assert table_contents(session, exclude=BEFORE_OWNERSHIP, tables=other_tables) == before


def test_extraction_migration_adds_only_new_tables():
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0003")
        engine = make_engine(url)

        with Session(engine) as session:
            _apply_bootstrap_at_revision(session)
            session.commit()
        with engine.begin() as conn:
            conn.execute(
                sa_text(
                    "INSERT INTO job_run (job, season, gameweek_fpl_id, started_at,"
                    " finished_at, outcome) VALUES ('reference_sync', NULL, NULL,"
                    " :now, :now, 'succeeded')"
                ),
                {"now": NOW},
            )
            conn.execute(
                sa_text(
                    "INSERT INTO tweet (x_id, author_handle, text, created_at,"
                    " first_fetched_at, source, is_repost, is_reply, raw) VALUES"
                    " (1, 'reporter', 'some text', :now, :now, 'list', false, false, '{}')"
                ),
                {"now": NOW},
            )

        other_tables = (
            PRE_0010_TABLES
            - ALERT_TABLES
            - {
                "extraction",
                "extraction_event",
                "post_embedding",
                "delivery_log",
            }
        )
        excluded = BEFORE_OWNERSHIP | {"search_vector", "reposted_author_handle"}
        with Session(engine) as session:
            before = table_contents(session, exclude=excluded, tables=other_tables)

        run_alembic(url, "upgrade", "0004")
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
        assert {"extraction", "extraction_event"} <= tables
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before

        run_alembic(url, "downgrade", "-1")
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
        assert "extraction" not in tables
        assert "extraction_event" not in tables
        assert "tweet" in tables
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before


EVAL_POST = CorpusPost(
    x_id=2,
    author_handle="reporter",
    text="Saka injury",
    created_at=NOW,
    is_repost=False,
    is_reply=False,
)


def test_retrieval_migration_keeps_data_and_downgrades():
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0004")
        engine = make_engine(url)

        with engine.begin() as conn:
            conn.execute(
                sa_text(
                    "INSERT INTO job_run (job, season, gameweek_fpl_id, started_at,"
                    " finished_at, outcome) VALUES ('reference_sync', NULL, NULL,"
                    " :now, :now, 'succeeded')"
                ),
                {"now": NOW},
            )
            conn.execute(
                sa_text(
                    "INSERT INTO tweet (x_id, author_handle, text, created_at,"
                    " first_fetched_at, source, is_repost, is_reply, raw) VALUES"
                    " (1, 'reporter', 'Ødegaard injury', :now, :now, 'list', false, false, '{}')"
                ),
                {"now": NOW},
            )

        other_tables = PRE_0010_TABLES - ALERT_TABLES - {"post_embedding", "delivery_log"}
        excluded = BEFORE_OWNERSHIP | {"search_vector", "reposted_author_handle"}
        with Session(engine) as session:
            before = table_contents(session, exclude=excluded, tables=other_tables)

        run_alembic(url, "upgrade", "0005")
        with engine.connect() as conn:
            assert "post_embedding" in set(inspect(conn).get_table_names())
            vector = conn.execute(sa_text("SELECT search_vector::text FROM tweet")).scalar_one()
        assert "'odegaard'" in vector
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before

        load_eval_corpus(engine, [EVAL_POST])  # what prelabel and evaluate leave behind

        run_alembic(url, "downgrade", "-1")
        with engine.connect() as conn:
            schemas = set(inspect(conn).get_schema_names())
            tables = set(inspect(conn).get_table_names())
            columns = {column["name"] for column in inspect(conn).get_columns("tweet")}
            configs = conn.execute(
                sa_text("SELECT cfgname FROM pg_ts_config WHERE cfgname = 'english_unaccent'")
            ).all()
            extensions = set(
                conn.execute(sa_text("SELECT extname FROM pg_extension")).scalars().all()
            )
        assert EVAL_SCHEMA not in schemas
        assert "post_embedding" not in tables
        assert "search_vector" not in columns
        assert configs == []
        assert not {"vector", "unaccent"} & extensions
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before


def test_alembic_cli_runs_from_backend(migration_url):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    alembic = str(Path(sys.executable).parent / "alembic")
    result = subprocess.run(
        [alembic, "-x", f"url={migration_url}", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_repost_author_migration_backfills_and_downgrades():
    def insert(conn, x_id: int, is_repost: bool, raw: dict) -> None:
        conn.execute(
            sa_text(
                "INSERT INTO tweet (x_id, author_handle, text, created_at, first_fetched_at,"
                " source, is_repost, is_reply, raw) VALUES (:x_id, 'lister', 'text', :now, :now,"
                " 'list', :is_repost, false, CAST(:raw AS jsonb))"
            ),
            {"x_id": x_id, "now": NOW, "is_repost": is_repost, "raw": json.dumps(raw)},
        )

    def originals(conn) -> dict[int, str | None]:
        rows = conn.execute(sa_text("SELECT x_id, reposted_author_handle FROM tweet ORDER BY x_id"))
        return {row[0]: row[1] for row in rows}

    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0005")
        engine = make_engine(url)
        with engine.begin() as conn:
            insert(conn, 1, True, {"retweetedTweet": {"user": {"username": "TwscrapeOrigin"}}})
            insert(conn, 2, True, {"retweeted_tweet": {"author": {"userName": "ApiIoOrigin"}}})
            insert(conn, 3, True, {"retweeted_author": {"username": "XApiOrigin"}})
            insert(conn, 4, False, {"text": "an original post"})
            insert(conn, 5, True, {})
            insert(conn, 6, False, {"retweetedTweet": {"user": {"username": "NotARepost"}}})

        other_tables = PRE_0010_TABLES - ALERT_TABLES - {"tweet", "delivery_log"}
        with Session(engine) as session:
            before = table_contents(session, exclude=BEFORE_OWNERSHIP, tables=other_tables)

        run_alembic(url, "upgrade", "0006")
        with engine.connect() as conn:
            assert originals(conn) == {
                1: "TwscrapeOrigin",
                2: "ApiIoOrigin",
                3: "XApiOrigin",
                4: None,
                5: None,
                6: None,
            }
        with Session(engine) as session:
            assert table_contents(session, exclude=BEFORE_OWNERSHIP, tables=other_tables) == before

        run_alembic(url, "downgrade", "-1")
        with engine.connect() as conn:
            columns = {column["name"] for column in inspect(conn).get_columns("tweet")}
            assert conn.execute(sa_text("SELECT count(*) FROM tweet")).scalar_one() == 6
        assert "reposted_author_handle" not in columns
        with Session(engine) as session:
            assert table_contents(session, exclude=BEFORE_OWNERSHIP, tables=other_tables) == before

        run_alembic(url, "upgrade", "0006")
        with engine.connect() as conn:
            assert originals(conn)[1] == "TwscrapeOrigin"


def test_delivery_migration_adds_only_new_table():
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0006")
        engine = make_engine(url)

        with engine.begin() as conn:
            conn.execute(
                sa_text(
                    "INSERT INTO job_run (job, season, gameweek_fpl_id, started_at,"
                    " finished_at, outcome) VALUES ('reference_sync', NULL, NULL,"
                    " :now, :now, 'succeeded')"
                ),
                {"now": NOW},
            )
            conn.execute(
                sa_text(
                    "INSERT INTO tweet (x_id, author_handle, text, created_at,"
                    " first_fetched_at, source, is_repost, is_reply, raw) VALUES"
                    " (1, 'reporter', 'some text', :now, :now, 'list', false, false, '{}')"
                ),
                {"now": NOW},
            )

        other_tables = PRE_0010_TABLES - ALERT_TABLES - {"delivery_log"}
        excluded = BEFORE_OWNERSHIP | {"search_vector"}
        with Session(engine) as session:
            before = table_contents(session, exclude=excluded, tables=other_tables)

        run_alembic(url, "upgrade", "0007")
        with engine.connect() as conn:
            inspector = inspect(conn)
            assert "delivery_log" in inspector.get_table_names()
            unique = {
                tuple(index["column_names"])
                for index in inspector.get_indexes("delivery_log")
                if index["unique"]
            } | {
                tuple(constraint["column_names"])
                for constraint in inspector.get_unique_constraints("delivery_log")
            }
            assert ("idempotency_key",) in unique
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before

        run_alembic(url, "downgrade", "-1")
        with engine.connect() as conn:
            assert "delivery_log" not in inspect(conn).get_table_names()
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before


def test_ownership_migration_keeps_rows_and_downgrades():
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0007")
        engine = make_engine(url)

        with Session(engine) as session:
            _apply_bootstrap_at_revision(session)
            session.commit()
        with Session(engine) as session:
            before = table_contents(
                session, exclude=BEFORE_OWNERSHIP, tables=PRE_0010_TABLES - ALERT_TABLES
            )
            players = session.execute(sa_text("SELECT count(*) FROM player")).scalar_one()
        assert players > 0

        run_alembic(url, "upgrade", "0008")
        with engine.connect() as conn:
            columns = {column["name"]: column for column in inspect(conn).get_columns("player")}
            assert "selected_by_percent" in columns
            filled = conn.execute(
                sa_text("SELECT count(*) FROM player WHERE selected_by_percent IS NOT NULL")
            ).scalar_one()
        assert columns["selected_by_percent"]["nullable"] is True
        assert filled == 0
        with Session(engine) as session:
            assert (
                table_contents(
                    session, exclude=BEFORE_OWNERSHIP, tables=PRE_0010_TABLES - ALERT_TABLES
                )
                == before
            )

        run_alembic(url, "downgrade", "-1")
        with engine.connect() as conn:
            columns = {column["name"] for column in inspect(conn).get_columns("player")}
        assert "selected_by_percent" not in columns
        with Session(engine) as session:
            assert (
                table_contents(
                    session, exclude=BEFORE_OWNERSHIP, tables=PRE_0010_TABLES - ALERT_TABLES
                )
                == before
            )


def test_alert_log_migration_adds_only_new_tables():
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0008")
        engine = make_engine(url)

        with engine.begin() as conn:
            conn.execute(
                sa_text(
                    "INSERT INTO job_run (job, season, gameweek_fpl_id, started_at,"
                    " finished_at, outcome) VALUES ('reference_sync', NULL, NULL,"
                    " :now, :now, 'succeeded')"
                ),
                {"now": NOW},
            )
            conn.execute(
                sa_text(
                    "INSERT INTO tweet (x_id, author_handle, text, created_at,"
                    " first_fetched_at, source, is_repost, is_reply, raw) VALUES"
                    " (1, 'reporter', 'some text', :now, :now, 'list', false, false, '{}')"
                ),
                {"now": NOW},
            )
            conn.execute(
                sa_text(
                    "INSERT INTO delivery_log (idempotency_key, kind, channel, title, text_body,"
                    " status, attempts, requested_at) VALUES ('k', 'test', 'resend', 't', 'b',"
                    " 'sent', 1, :now)"
                ),
                {"now": NOW},
            )

        other_tables = PRE_0010_TABLES - ALERT_TABLES
        excluded = (
            DEFAULT_EXCLUDE
            | {"search_vector"}
            | OFF_LIST_COLUMNS
            | BEFORE_GAMEWEEK_RANK
            | MATCH_STATS_COLUMNS
            | MATCH_CHECK_COLUMNS
        )
        with Session(engine) as session:
            before = table_contents(session, exclude=excluded, tables=other_tables)

        run_alembic(url, "upgrade", "0009")
        with engine.connect() as conn:
            inspector = inspect(conn)
            assert ALERT_TABLES <= set(inspector.get_table_names())
            unique = {
                tuple(constraint["column_names"])
                for constraint in inspector.get_unique_constraints("alert")
            }
            assert ("key",) in unique
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before

        run_alembic(url, "downgrade", "-1")
        with engine.connect() as conn:
            assert not ALERT_TABLES & set(inspect(conn).get_table_names())
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before


def test_quote_migration_backfills_and_downgrades():
    def insert(conn, x_id: int, raw: dict) -> None:
        conn.execute(
            sa_text(
                "INSERT INTO tweet (x_id, author_handle, text, created_at, first_fetched_at,"
                " source, is_repost, is_reply, raw) VALUES (:x_id, 'lister', 'text', :now, :now,"
                " 'list', false, false, CAST(:raw AS jsonb))"
            ),
            {"x_id": x_id, "now": NOW, "raw": json.dumps(raw)},
        )

    def quotes(conn) -> dict[int, tuple[int | None, bool]]:
        rows = conn.execute(sa_text("SELECT x_id, quoted_x_id, embedded FROM tweet ORDER BY x_id"))
        return {row[0]: (row[1], row[2]) for row in rows}

    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0009")
        engine = make_engine(url)
        with engine.begin() as conn:
            insert(conn, 1, {"quotedTweet": {"id": 77}})
            insert(conn, 2, {"text": "no quote"})
            insert(conn, 3, {"quotedTweet": {"id": "not-a-number"}})

        other_tables = PRE_0010_TABLES - {"tweet"}
        excluded = (
            DEFAULT_EXCLUDE
            | {"search_vector"}
            | OFF_LIST_COLUMNS
            | BEFORE_GAMEWEEK_RANK
            | MATCH_STATS_COLUMNS
            | MATCH_CHECK_COLUMNS
        )
        with Session(engine) as session:
            before = table_contents(session, exclude=excluded, tables=other_tables)

        run_alembic(url, "upgrade", "0010")
        with engine.connect() as conn:
            assert quotes(conn) == {1: (77, False), 2: (None, False), 3: (None, False)}
            assert "list_membership" in inspect(conn).get_table_names()
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before

        run_alembic(url, "downgrade", "-1")
        with engine.connect() as conn:
            inspector = inspect(conn)
            columns = {column["name"] for column in inspector.get_columns("tweet")}
            assert conn.execute(sa_text("SELECT count(*) FROM tweet")).scalar_one() == 3
            assert "list_membership" not in inspector.get_table_names()
        assert not OFF_LIST_COLUMNS & columns
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before

        run_alembic(url, "upgrade", "0010")
        with engine.connect() as conn:
            assert quotes(conn)[1] == (77, False)


def test_presser_migration_adds_only_new_table():
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0010")
        engine = make_engine(url)
        with Session(engine) as session:
            _apply_bootstrap_at_revision(session)

        other_tables = PRE_0010_TABLES | {"list_membership"}
        excluded = (
            DEFAULT_EXCLUDE
            | {"search_vector"}
            | OFF_LIST_COLUMNS
            | BEFORE_GAMEWEEK_RANK
            | MATCH_STATS_COLUMNS
            | MATCH_CHECK_COLUMNS
        )
        with Session(engine) as session:
            before = table_contents(session, exclude=excluded, tables=other_tables)

        run_alembic(url, "upgrade", "0011")
        with engine.connect() as conn:
            assert "presser" in inspect(conn).get_table_names()
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before

        run_alembic(url, "downgrade", "0010")
        with engine.connect() as conn:
            assert "presser" not in inspect(conn).get_table_names()
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before


def test_gameweek_rank_migration_adds_empty_column_and_downgrades():
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0011")
        engine = make_engine(url)
        with Session(engine) as session:
            _apply_bootstrap_at_revision(session)
            session.commit()
        with engine.begin() as conn:
            season = conn.execute(sa_text("SELECT label FROM season")).scalar_one()
            gameweek = conn.execute(
                sa_text("SELECT min(fpl_id) FROM gameweek WHERE season = :s"), {"s": season}
            ).scalar_one()
            conn.execute(
                sa_text(
                    "INSERT INTO manager (season, entry_id, team_name, manager_name)"
                    " VALUES (:s, 1, 't', 'm')"
                ),
                {"s": season},
            )
            for has_team, points in ((True, 50), (False, None)):
                conn.execute(
                    sa_text(
                        "INSERT INTO manager_gameweek (season, entry_id, gameweek_fpl_id,"
                        " has_team, points, overall_rank) VALUES (:s, 1, :gw, :ht, :p, 123456)"
                    ),
                    {
                        "s": season,
                        "gw": gameweek + (0 if has_team else 1),
                        "ht": has_team,
                        "p": points,
                    },
                )

        tables = set(SQLModel.metadata.tables.keys()) - {
            "presser",
            "player_fixture_stat",
            "alert_summary",
            "alert_card",
        }
        excluded = (
            DEFAULT_EXCLUDE
            | {"search_vector"}
            | OFF_LIST_COLUMNS
            | BEFORE_GAMEWEEK_RANK
            | MATCH_STATS_COLUMNS
            | MATCH_CHECK_COLUMNS
        )
        with Session(engine) as session:
            before = table_contents(session, exclude=excluded, tables=tables)

        run_alembic(url, "upgrade", "0012")
        with engine.connect() as conn:
            column = next(
                c
                for c in inspect(conn).get_columns("manager_gameweek")
                if c["name"] == "gameweek_rank"
            )
            assert column["nullable"]
            ranks = (
                conn.execute(sa_text("SELECT gameweek_rank FROM manager_gameweek")).scalars().all()
            )
            assert ranks == [None, None]
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=tables) == before

        run_alembic(url, "downgrade", "0011")
        with engine.connect() as conn:
            columns = {c["name"] for c in inspect(conn).get_columns("manager_gameweek")}
        assert "gameweek_rank" not in columns
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=tables) == before


def test_match_stats_migration_backfills_from_the_latest_payload_and_downgrades():
    season_label = [""]
    players = [0, 0]
    fixture_ids = (9001, 9002, 9003)

    def payload(conn, endpoint: str, gameweek: int, fetched_at: datetime, body) -> None:
        conn.execute(
            sa_text(
                "INSERT INTO raw_payload (season, endpoint, gameweek_fpl_id, fetched_at, payload)"
                " VALUES (:s, :e, :gw, :at, CAST(:p AS jsonb))"
            ),
            {
                "s": season_label[0],
                "e": endpoint,
                "gw": gameweek,
                "at": fetched_at,
                "p": json.dumps(body),
            },
        )

    def live_body(bps: int, xg: str) -> dict:
        return {
            "elements": [
                {"id": players[0], "stats": {"bps": bps, "expected_goals": xg}, "explain": []},
                {"id": players[1], "stats": {"bps": 5, "expected_goals": "0.00"}, "explain": []},
                {"id": 999999, "stats": {"bps": 1}, "explain": []},
            ]
        }

    def fixtures_body(bps: int) -> list:
        stats = [
            {
                "identifier": "bps",
                "h": [{"element": players[0], "value": bps}],
                "a": [{"element": players[1], "value": 7}, {"element": 999999, "value": 3}],
            },
            {"identifier": "yellow_cards", "h": [], "a": [{"element": players[1], "value": 1}]},
        ]
        return [
            {"id": fixture_ids[0], "event": 1, "stats": stats},
            {"id": fixture_ids[1], "event": 1, "stats": []},
            {"id": fixture_ids[2], "event": 2, "stats": stats},
        ]

    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0012")
        engine = make_engine(url)
        with Session(engine) as session:
            _apply_bootstrap_at_revision(session)
            session.commit()
        with engine.begin() as conn:
            season = conn.execute(sa_text("SELECT label FROM season")).scalar_one()
            season_label[0] = season
            teams = (
                conn.execute(
                    sa_text("SELECT fpl_id FROM team WHERE season = :s ORDER BY fpl_id LIMIT 2"),
                    {"s": season},
                )
                .scalars()
                .all()
            )
            players[:] = (
                conn.execute(
                    sa_text("SELECT fpl_id FROM player WHERE season = :s ORDER BY fpl_id LIMIT 2"),
                    {"s": season},
                )
                .scalars()
                .all()
            )
            for fixture_id, gameweek in zip(fixture_ids, (1, 1, 2), strict=True):
                conn.execute(
                    sa_text(
                        "INSERT INTO fixture (season, fpl_id, gameweek_fpl_id, team_h_fpl_id,"
                        " team_a_fpl_id, finished) VALUES (:s, :f, :gw, :h, :a, true)"
                    ),
                    {"s": season, "f": fixture_id, "gw": gameweek, "h": teams[0], "a": teams[1]},
                )
            for player in players:
                for gameweek in (1, 2):
                    conn.execute(
                        sa_text(
                            "INSERT INTO player_gameweek_result (season, player_fpl_id,"
                            " gameweek_fpl_id, starts, minutes, total_points, explain)"
                            " VALUES (:s, :p, :gw, 1, 90, 2, '[]')"
                        ),
                        {"s": season, "p": player, "gw": gameweek},
                    )
            early = datetime(2026, 9, 1, tzinfo=UTC)
            late = datetime(2026, 9, 2, tzinfo=UTC)
            # the later fetch is inserted first: a lower id, so only fetched_at picks it
            payload(conn, "event/1/live", 1, late, live_body(12, "0.80"))
            payload(conn, "event/1/live", 1, early, live_body(10, "0.10"))
            payload(conn, "fixtures", 1, late, fixtures_body(12))
            payload(conn, "fixtures", 1, early, fixtures_body(10))

        tables = set(SQLModel.metadata.tables.keys()) - {
            "player_fixture_stat",
            "alert_summary",
            "alert_card",
        }
        excluded = DEFAULT_EXCLUDE | {"search_vector"} | MATCH_STATS_COLUMNS | MATCH_CHECK_COLUMNS
        with Session(engine) as session:
            before = table_contents(session, exclude=excluded, tables=tables)

        run_alembic(url, "upgrade", "0013")
        with engine.connect() as conn:
            lives = {
                (row[0], row[1]): row[2]
                for row in conn.execute(
                    sa_text(
                        "SELECT gameweek_fpl_id, player_fpl_id, live_stats"
                        " FROM player_gameweek_result"
                    )
                )
            }
            rows = conn.execute(
                sa_text(
                    "SELECT fixture_fpl_id, player_fpl_id, identifier, side, value"
                    " FROM player_fixture_stat"
                )
            ).all()
        assert lives[(1, players[0])] == {"bps": 12, "expected_goals": "0.80"}
        assert lives[(1, players[1])] == {"bps": 5, "expected_goals": "0.00"}
        assert lives[(2, players[0])] is None
        assert lives[(2, players[1])] is None
        assert sorted(rows) == sorted(
            [
                (fixture_ids[0], players[0], "bps", "h", 12),
                (fixture_ids[0], players[1], "bps", "a", 7),
                (fixture_ids[0], players[1], "yellow_cards", "a", 1),
            ]
        )
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=tables) == before

        run_alembic(url, "downgrade", "-1")
        with engine.connect() as conn:
            inspector = inspect(conn)
            columns = {c["name"] for c in inspector.get_columns("player_gameweek_result")}
            assert "player_fixture_stat" not in inspector.get_table_names()
        assert "live_stats" not in columns
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=tables) == before


def test_match_check_migration_leaves_existing_events_null():
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0013")
        engine = make_engine(url)
        with engine.begin() as conn:
            conn.execute(
                sa_text(
                    "INSERT INTO tweet (x_id, author_handle, text, created_at, first_fetched_at,"
                    " source, is_repost, is_reply, raw) VALUES (1, 'reporter', 'Post 1', :now,"
                    " :now, 'list', false, false, '{}')"
                ),
                {"now": NOW},
            )
            conn.execute(
                sa_text(
                    "INSERT INTO extraction (id, tweet_x_id, status, provider, model,"
                    " prompt_version, started_at, finished_at, attempts) VALUES (1, 1,"
                    " 'extracted', 'p', 'm', 'v', :now, :now, 1)"
                ),
                {"now": NOW},
            )
            conn.execute(
                sa_text(
                    "INSERT INTO extraction_event (id, extraction_id, mention, event_type,"
                    " certainty) VALUES (1, 1, 'Haaland', 'benched', 'likely')"
                )
            )

        run_alembic(url, "upgrade", "0014")
        with engine.connect() as conn:
            columns = {c["name"] for c in inspect(conn).get_columns("extraction_event")}
            answers = conn.execute(
                sa_text("SELECT for_next_pl_match FROM extraction_event")
            ).fetchall()
        assert "for_next_pl_match" in columns
        assert answers == [(None,)]

        run_alembic(url, "downgrade", "0013")
        with engine.connect() as conn:
            columns = {c["name"] for c in inspect(conn).get_columns("extraction_event")}
            remaining = conn.execute(sa_text("SELECT count(*) FROM extraction_event")).scalar()
        assert "for_next_pl_match" not in columns
        assert remaining == 1


def test_alert_summary_migration_adds_only_new_table():
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0014")
        engine = make_engine(url)
        with Session(engine) as session:
            _apply_bootstrap_at_revision(session)

        other_tables = set(SQLModel.metadata.tables.keys()) - {
            "alert_summary",
            "alert_card",
        }
        excluded = DEFAULT_EXCLUDE | {"search_vector"}
        with Session(engine) as session:
            before = table_contents(session, exclude=excluded, tables=other_tables)

        run_alembic(url, "upgrade", "0015")
        with engine.connect() as conn:
            inspector = inspect(conn)
            assert "alert_summary" in inspector.get_table_names()
            columns = {c["name"] for c in inspector.get_columns("alert_summary")}
        assert {
            "id",
            "alert_id",
            "player_season",
            "player_fpl_id",
            "attempt",
            "line",
            "outcome",
            "failed_check",
            "model",
            "prompt_version",
            "input_tokens",
            "output_tokens",
            "cost_usd",
            "latency_seconds",
            "trace_id",
            "created_at",
        } == columns
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before

        run_alembic(url, "downgrade", "0014")
        with engine.connect() as conn:
            assert "alert_summary" not in inspect(conn).get_table_names()
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before


def test_alert_card_migration_adds_only_new_table():
    with PostgresContainer("pgvector/pgvector:pg16", driver="psycopg") as container:
        url = container.get_connection_url()
        run_alembic(url, "upgrade", "0015")
        engine = make_engine(url)
        with Session(engine) as session:
            _apply_bootstrap_at_revision(session)

        other_tables = set(SQLModel.metadata.tables.keys()) - {"alert_card"}
        excluded = DEFAULT_EXCLUDE | {"search_vector"}
        with Session(engine) as session:
            before = table_contents(session, exclude=excluded, tables=other_tables)

        run_alembic(url, "upgrade", "0016")
        with engine.connect() as conn:
            inspector = inspect(conn)
            assert "alert_card" in inspector.get_table_names()
            columns = {c["name"]: c["nullable"] for c in inspector.get_columns("alert_card")}
            primary_key = inspector.get_pk_constraint("alert_card")["constrained_columns"]
        assert columns == {
            "alert_id": False,
            "player_season": False,
            "player_fpl_id": False,
            "event_type": False,
            "grade": False,
            "anchor_x_id": False,
        }
        assert primary_key == ["alert_id", "player_season", "player_fpl_id"]
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before

        run_alembic(url, "downgrade", "0015")
        with engine.connect() as conn:
            assert "alert_card" not in inspect(conn).get_table_names()
        with Session(engine) as session:
            assert table_contents(session, exclude=excluded, tables=other_tables) == before
