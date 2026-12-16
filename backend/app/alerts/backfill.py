from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import Engine, text

from app.alerts.cards import ParsedCard, load_category_labels, parse_cards


@dataclass
class BackfillResult:
    added: int = 0
    existing: int = 0
    skipped: Counter = field(default_factory=Counter)


@dataclass(frozen=True)
class _Pair:
    alert_id: int
    season: str
    fpl_id: int
    web_name: str
    x_ids: frozenset[int]
    body: str | None


def _pairs(conn) -> list[_Pair]:
    rows = conn.execute(
        text(
            "SELECT a.id AS alert_id, ap.player_season, ap.player_fpl_id, p.web_name,"
            " array_agg(ap.tweet_x_id) AS x_ids, d.text_body"
            " FROM alert a"
            " JOIN alert_post ap ON ap.alert_id = a.id"
            " JOIN player p ON p.season = ap.player_season AND p.fpl_id = ap.player_fpl_id"
            " LEFT JOIN delivery_log d ON d.id = a.delivery_log_id"
            " WHERE a.status = 'sent'"
            " GROUP BY a.id, ap.player_season, ap.player_fpl_id, p.web_name, d.text_body"
            " ORDER BY a.id, ap.player_season, ap.player_fpl_id"
        )
    ).all()
    return [
        _Pair(
            r.alert_id,
            r.player_season,
            r.player_fpl_id,
            r.web_name,
            frozenset(r.x_ids),
            r.text_body,
        )
        for r in rows
    ]


def _fits(card: ParsedCard, pair: _Pair) -> bool:
    return card.name == pair.web_name and bool(card.sources) and card.sources[0].x_id in pair.x_ids


def backfill_cards(engine: Engine) -> BackfillResult:
    """Fills `alert_card` for sent alerts from their e-mail text; a stored card is never touched."""
    labels = load_category_labels()
    result = BackfillResult()
    with engine.begin() as conn:
        stored = {
            (r.alert_id, r.player_season, r.player_fpl_id)
            for r in conn.execute(
                text("SELECT alert_id, player_season, player_fpl_id FROM alert_card")
            )
        }
        pairs = _pairs(conn)
        parsed: dict[int, list[ParsedCard]] = {}
        by_alert: dict[int, list[_Pair]] = {}
        for pair in pairs:
            by_alert.setdefault(pair.alert_id, []).append(pair)
        for pair in pairs:
            if (pair.alert_id, pair.season, pair.fpl_id) in stored:
                result.existing += 1
                continue
            if pair.body is None:
                result.skipped["no_email"] += 1
                continue
            if pair.alert_id not in parsed:
                parsed[pair.alert_id] = parse_cards(pair.body)
            matching = [card for card in parsed[pair.alert_id] if _fits(card, pair)]
            if not matching:
                result.skipped["no_card_in_text"] += 1
                continue
            namesakes = [
                other
                for other in by_alert[pair.alert_id]
                if other is not pair and _fits(matching[0], other)
            ]
            if len(matching) > 1 or namesakes:
                result.skipped["ambiguous"] += 1
                continue
            card = matching[0]
            event_type = labels.get(card.label)
            if event_type is None:
                result.skipped["unknown_category"] += 1
                continue
            inserted = conn.execute(
                text(
                    "INSERT INTO alert_card (alert_id, player_season, player_fpl_id, event_type,"
                    " grade, anchor_x_id) VALUES (:alert_id, :season, :fpl_id, :event_type,"
                    " :grade, :anchor) ON CONFLICT DO NOTHING"
                ),
                {
                    "alert_id": pair.alert_id,
                    "season": pair.season,
                    "fpl_id": pair.fpl_id,
                    "event_type": event_type,
                    "grade": card.grade,
                    "anchor": card.sources[0].x_id,
                },
            )
            result.added += inserted.rowcount
    return result
