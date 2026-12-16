from datetime import datetime

from sqlalchemy import BigInteger, Column, ForeignKey, ForeignKeyConstraint, Index, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.fpl.models.columns import utc_column


class Alert(SQLModel, table=True):
    __tablename__ = "alert"
    __table_args__ = (
        UniqueConstraint("key", name="uq_alert_key"),
        Index("ix_alert_deadline_key_recorded_at", "deadline_key", "recorded_at"),
    )

    id: int | None = Field(default=None, primary_key=True)
    key: str
    deadline_key: str
    deadline_at: datetime = Field(sa_column=utc_column())
    kind: str  # digest | news | breaking
    slot_minutes: int | None = None
    trigger_x_id: int | None = Field(
        default=None, sa_column=Column(BigInteger, ForeignKey("tweet.x_id"), nullable=True)
    )
    as_of: datetime = Field(sa_column=utc_column())
    status: str  # sent | failed | skipped
    delivery_log_id: int | None = Field(default=None, foreign_key="delivery_log.id")
    recorded_at: datetime = Field(sa_column=utc_column())


class AlertPost(SQLModel, table=True):
    __tablename__ = "alert_post"
    __table_args__ = (
        ForeignKeyConstraint(
            ["player_season", "player_fpl_id"], ["player.season", "player.fpl_id"]
        ),
        Index("ix_alert_post_tweet_x_id", "tweet_x_id"),
    )

    alert_id: int = Field(foreign_key="alert.id", primary_key=True)
    player_season: str = Field(primary_key=True)
    player_fpl_id: int = Field(primary_key=True)
    tweet_x_id: int = Field(
        sa_column=Column(
            BigInteger, ForeignKey("tweet.x_id"), primary_key=True, autoincrement=False
        )
    )
    freshness: str  # new | context


class AlertSummary(SQLModel, table=True):
    __tablename__ = "alert_summary"
    __table_args__ = (
        ForeignKeyConstraint(
            ["player_season", "player_fpl_id"], ["player.season", "player.fpl_id"]
        ),
        Index("ix_alert_summary_alert_id", "alert_id"),
    )

    id: int | None = Field(default=None, primary_key=True)
    alert_id: int = Field(foreign_key="alert.id")
    player_season: str
    player_fpl_id: int
    attempt: int
    line: str | None = None
    outcome: str  # generated | empty | rejected | failed | timeout
    failed_check: str | None = None
    model: str
    prompt_version: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    latency_seconds: float | None = None
    trace_id: str | None = None
    created_at: datetime = Field(sa_column=utc_column())


class AlertCard(SQLModel, table=True):
    __tablename__ = "alert_card"
    __table_args__ = (
        ForeignKeyConstraint(
            ["player_season", "player_fpl_id"], ["player.season", "player.fpl_id"]
        ),
    )

    alert_id: int = Field(foreign_key="alert.id", primary_key=True)
    player_season: str = Field(primary_key=True)
    player_fpl_id: int = Field(primary_key=True)
    event_type: str  # out | doubt | benched | available | confirmed_starter
    grade: str  # high | medium | low
    anchor_x_id: int = Field(sa_column=Column(BigInteger, ForeignKey("tweet.x_id"), nullable=False))
