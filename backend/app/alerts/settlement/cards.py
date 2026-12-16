from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import text
from sqlmodel import Session


@dataclass(frozen=True)
class LastCard:
    gameweek: int
    player_fpl_id: int
    alert_id: int
    as_of: datetime
    event_type: str
    grade: str
    anchor_x_id: int


@dataclass(frozen=True)
class NotStored:
    gameweek: int
    player_fpl_id: int
    alert_id: int


@dataclass
class LastCards:
    cards: list[LastCard] = field(default_factory=list)
    not_stored: list[NotStored] = field(default_factory=list)
    pairs_without_card: int = 0


def last_cards(session: Session, season: str, gameweeks: list[int]) -> LastCards:
    """Per gameweek and player, the card of the last sent alert that has him. When that alert
    has posts for him and no stored card he is `not_stored`: an older card is not used."""
    rows = session.execute(
        text(
            "SELECT a.id, a.as_of,"
            " CAST(substring(a.deadline_key FROM '[0-9]+$') AS int) AS gameweek,"
            " pair.player_fpl_id, c.event_type, c.grade, c.anchor_x_id"
            " FROM alert a"
            " JOIN (SELECT alert_id, player_season, player_fpl_id FROM alert_post"
            "       UNION SELECT alert_id, player_season, player_fpl_id FROM alert_card) pair"
            "   ON pair.alert_id = a.id"
            " LEFT JOIN alert_card c ON c.alert_id = a.id"
            "   AND c.player_season = pair.player_season AND c.player_fpl_id = pair.player_fpl_id"
            " WHERE a.status = 'sent' AND a.deadline_key LIKE :pattern"
            "   AND pair.player_season = :season"
            " ORDER BY a.as_of, a.id"
        ),
        {"pattern": f"{season}:gw%", "season": season},
    ).all()
    wanted = set(gameweeks)
    last: dict[tuple[int, int], object] = {}
    result = LastCards()
    for row in rows:
        if row.gameweek not in wanted:
            continue
        if row.event_type is None:
            result.pairs_without_card += 1
        last[(row.gameweek, row.player_fpl_id)] = row
    for (gameweek, player), row in sorted(last.items()):
        if row.event_type is None:
            result.not_stored.append(NotStored(gameweek, player, row.id))
        else:
            result.cards.append(
                LastCard(
                    gameweek, player, row.id, row.as_of, row.event_type, row.grade, row.anchor_x_id
                )
            )
    return result
