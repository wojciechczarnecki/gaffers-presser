from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from app.corroboration.schemas import Corroboration, PlayerRef

AlertKind = Literal["digest", "news", "breaking"]
SummaryOutcome = Literal["generated", "empty", "rejected", "failed", "timeout"]


@dataclass(frozen=True)
class ManagerRef:
    manager_name: str
    team_name: str


@dataclass(frozen=True)
class ListedPlayer:
    player: PlayerRef
    selected_by_percent: Decimal | None
    managers: tuple[ManagerRef, ...]
    widely_owned: bool
    trending_accounts: int | None
    claim_x_ids: tuple[int, ...]


@dataclass(frozen=True)
class SummaryAttempt:
    player_season: str
    player_fpl_id: int
    attempt: int
    line: str | None
    outcome: SummaryOutcome
    failed_check: str | None
    model: str
    prompt_version: str
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    latency_seconds: float | None
    trace_id: str | None


@dataclass(frozen=True)
class CardSummary:
    line: str | None
    attempts: tuple[SummaryAttempt, ...]


@dataclass(frozen=True)
class PlayerReport:
    listed: ListedPlayer
    corroboration: Corroboration
    new_x_ids: frozenset[int]
    search_failed: bool
    summary: CardSummary | None = None


@dataclass(frozen=True)
class AlertDeadline:
    key: str
    deadline_at: datetime
    rehearsal: bool
    season: str | None
    gameweek: int | None
