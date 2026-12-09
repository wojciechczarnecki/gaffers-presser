import logging
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from functools import cache
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.alerts.schemas import AlertDeadline, AlertKind, PlayerReport
from app.core.local_time import WARSAW, format_local
from app.corroboration.schemas import Citation
from app.delivery.channels.base import Message

logger = logging.getLogger(__name__)

TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "content" / "alert_email.toml"

# Groups in the order they appear in the e-mail, one per anchor event type.
GROUP_ORDER = ("out", "doubt", "benched", "available", "confirmed_starter")
# Within a group, news newer than this comes first, its age marked as new.
FRESH_WITHIN = timedelta(hours=24)
POST_TIME = "%d.%m %H:%M"
WHATSAPP_SHARE_URL = "https://wa.me/?text={text}"


@cache
def load_template() -> Mapping[str, Any]:
    return tomllib.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))


def plural_form(count: int) -> str:
    if count == 1:
        return "one"
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return "few"
    return "many"


def _local(moment: datetime, pattern: str) -> str:
    return moment.astimezone(WARSAW).strftime(pattern)


@dataclass(frozen=True)
class Source:
    account: str
    url: str
    created_at: datetime
    new: bool


@dataclass(frozen=True)
class Card:
    """One player's news with everything both e-mail parts show, computed once."""

    report: PlayerReport
    event: str
    level: str
    sources: tuple[Source, ...]
    contradicting: tuple[Source, ...]
    against: int
    details: str
    reversed: Source | None
    reversed_flag: str | None
    notes: tuple[str, ...]
    fresh: bool
    summary: str | None = None

    @property
    def accounts(self) -> int:
        return len(self.sources) + self.against


def age_text(template: Mapping[str, Any], created_at: datetime, as_of: datetime) -> str:
    """Minutes, then hours up to a day; older news by calendar day in Warsaw."""
    texts = template["age"]
    seconds = max((as_of - created_at).total_seconds(), 0)
    if seconds < 3600:
        return texts["minutes"].format(count=max(int(seconds // 60), 1))
    if seconds < 86400:
        return texts["hours"].format(count=int(seconds // 3600))
    days = (as_of.astimezone(WARSAW).date() - created_at.astimezone(WARSAW).date()).days
    return texts["day"] if days == 1 else texts["days"].format(count=days)


def _citation_source(citation: Citation, marked: frozenset[int]) -> Source:
    return Source(
        citation.original_author, citation.url, citation.created_at, citation.x_id in marked
    )


def _card(
    template: Mapping[str, Any], kind: AlertKind, report: PlayerReport, as_of: datetime
) -> Card | None:
    result = report.corroboration
    if result.anchor is None or result.grade is None:
        return None
    post = result.anchor.post
    marked = report.new_x_ids if kind == "news" else frozenset()
    sources = (
        Source(post.original_author, post.url, post.created_at, post.x_id in marked),
        *(_citation_source(c, marked) for c in result.supporting),
    )
    reversed_post = result.reversed_post
    contradicting = tuple(
        _citation_source(c, marked)
        for c in result.contradicting
        if reversed_post is None or c.x_id != reversed_post.x_id
    )
    against = len(result.contradicting)
    details = [
        template["grade"][result.grade.level],
        template["accounts"][plural_form(len(sources))].format(count=len(sources)),
    ]
    if against:
        details.append(template["accounts"]["against"].format(count=against))
    fresh = as_of - post.created_at <= FRESH_WITHIN
    age = age_text(template, post.created_at, as_of)
    details.append(template["age"]["fresh"].format(age=age) if fresh else age)
    reversed_source = _citation_source(reversed_post, marked) if reversed_post is not None else None
    reversed_flag = None
    if result.reversed_flag is not None:
        flag_note = "reversed_flag" if result.reversed_flag.news else "reversed_flag_no_news"
        reversed_flag = template["note"][flag_note].format(
            earlier=template["note"]["earlier"], news=result.reversed_flag.news
        )
    notes = []
    if report.search_failed or result.retrieval.failure is not None:
        notes.append(template["note"]["search_failed"])
    return Card(
        report=report,
        event=result.anchor.event_type,
        level=result.grade.level,
        sources=sources,
        contradicting=contradicting,
        against=against,
        details=template["grade"]["separator"].join(details),
        reversed=reversed_source,
        reversed_flag=reversed_flag,
        notes=tuple(notes),
        fresh=fresh,
        summary=(report.summary.line or None) if report.summary is not None else None,
    )


def _order_key(card: Card) -> tuple[bool, int, bool, Decimal, str]:
    percent = card.report.listed.selected_by_percent
    return (
        not card.fresh,
        -card.accounts,
        percent is None,
        -(percent or Decimal(0)),
        card.report.listed.player.web_name,
    )


def group_cards(
    template: Mapping[str, Any], kind: AlertKind, reports: Sequence[PlayerReport], as_of: datetime
) -> dict[str, list[Card]]:
    """Cards by anchor event type in GROUP_ORDER; within a group the news of the last 24 hours
    first, then older news, each part with the most independent accounts (for and against)
    first and ties broken by overall ownership. A report
    with no anchor, or with an event type the e-mail has no group for, is left out."""
    groups: dict[str, list[Card]] = {event: [] for event in GROUP_ORDER}
    for report in reports:
        card = _card(template, kind, report, as_of)
        if card is None:
            continue
        if card.event not in groups:
            logger.warning("alert card skipped: no group for event type %s", card.event)
            continue
        groups[card.event].append(card)
    for cards in groups.values():
        cards.sort(key=_order_key)
    return {event: cards for event, cards in groups.items() if cards}


def _deadline_label(template: Mapping[str, Any], deadline: AlertDeadline) -> str:
    texts = template["deadline_label"]
    if deadline.rehearsal:
        return texts["rehearsal"].format(time=format_local(deadline.deadline_at))
    return texts["gameweek"].format(gameweek=deadline.gameweek)


def _day_time(template: Mapping[str, Any], moment: datetime) -> str:
    local = moment.astimezone(WARSAW)
    return template["header"]["day_time"].format(
        weekday=template["header"]["weekdays"][local.weekday()],
        date=local.strftime("%d.%m"),
        time=local.strftime("%H:%M"),
    )


def _moment(template: Mapping[str, Any], deadline: AlertDeadline, as_of: datetime) -> str:
    same_day = as_of.astimezone(WARSAW).date() == deadline.deadline_at.astimezone(WARSAW).date()
    return template["header"]["moment"].format(
        as_of=_local(as_of, "%H:%M") if same_day else _day_time(template, as_of),
        deadline=_day_time(template, deadline.deadline_at),
    )


def _summary_items(
    template: Mapping[str, Any], groups: Mapping[str, list[Card]]
) -> list[tuple[str, int]]:
    return [(template["category"][event].lower(), len(cards)) for event, cards in groups.items()]


def _source_groups(template: Mapping[str, Any], card: Card) -> list[tuple[str, tuple[Source, ...]]]:
    """The labelled source lists of a card: its sources, then the contradicting ones if any."""
    groups = [(template["sources"]["one" if len(card.sources) == 1 else "many"], card.sources)]
    if card.contradicting:
        groups.append((template["sources"]["contradicting"], card.contradicting))
    return groups


def _reversal_lines(template: Mapping[str, Any], card: Card) -> list[str]:
    if card.reversed is not None:
        source = card.reversed
        return [
            template["note"]["reversed_post"].format(
                earlier=template["note"]["earlier"],
                account=source.account,
                time=_day_time(template, source.created_at),
                url=source.url,
                marker=template["sources"]["new_marker"] if source.new else "",
            )
        ]
    return [card.reversed_flag] if card.reversed_flag is not None else []


def _render_text(
    template: Mapping[str, Any],
    section: str,
    headline: str,
    moment: str,
    groups: Mapping[str, list[Card]],
) -> str:
    """The plain-text layout of the alert; `section` picks its line formats (the e-mail's
    plain-text part or the WhatsApp share text)."""
    texts = template[section]
    lines = [texts["headline"].format(headline=headline), moment]
    if groups:
        lines.append(
            template["summary"]["separator"].join(
                f"{label} {count}" for label, count in _summary_items(template, groups)
            )
        )
    else:
        lines.extend(["", template["digest"]["empty"]])
    for event, cards in groups.items():
        lines.extend(["", texts["group"].format(heading=template["category"][event])])
        for card in cards:
            player = card.report.listed.player
            club = texts["club"].format(club=player.team_name) if player.team_name else ""
            lines.append("")
            lines.append(
                texts["player"].format(
                    name=player.web_name,
                    club=club,
                    event=template["category"][event],
                )
            )
            if card.summary:
                lines.append(texts["card_summary"].format(line=card.summary))
            lines.append(card.details)
            lines.extend(_reversal_lines(template, card))
            lines.extend(card.notes)
            for label, sources in _source_groups(template, card):
                lines.append(texts["sources"].format(label=label))
                lines.extend(
                    texts["source"].format(
                        marker=template["sources"]["new_marker"] if source.new else "",
                        account=source.account,
                        time=_local(source.created_at, POST_TIME),
                        url=source.url,
                    )
                    for source in sources
                )
    return "\n".join(lines)


def _links(template: Mapping[str, Any], sources: Sequence[Source]) -> str:
    """Linked accounts; the first carries its post's time."""
    html = template["html"]
    links = [
        html["source_link"].format(
            weight=html["new_weight"] if source.new else "",
            url=escape(source.url),
            account=escape(source.account),
        )
        for source in sources
    ]
    links[0] = html["source_first"].format(
        link=links[0], time=escape(_local(sources[0].created_at, POST_TIME))
    )
    return html["source_separator"].join(links)


def _reversal_html(template: Mapping[str, Any], card: Card) -> str:
    html = template["html"]
    if card.reversed is not None:
        source = card.reversed
        return html["reversed_post"].format(
            earlier=escape(template["note"]["earlier"]),
            link=html["source_link"].format(
                weight=html["new_weight"] if source.new else "",
                url=escape(source.url),
                account=escape(source.account),
            ),
            time=escape(_day_time(template, source.created_at)),
        )
    if card.reversed_flag is not None:
        return html["note"].format(text=escape(card.reversed_flag))
    return ""


def _render_card(template: Mapping[str, Any], card: Card) -> str:
    html = template["html"]
    palette = template["palette"][card.event]
    player = card.report.listed.player
    sources = html["line_break"].join(
        html["sources"].format(label=escape(label), links=_links(template, items))
        for label, items in _source_groups(template, card)
    )
    return html["card"].format(
        border="dashed" if card.level == "low" else "solid",
        accent=palette["accent"],
        background=palette["background"],
        text_color=template["palette"]["base"]["text"],
        detail_color=palette["heading"],
        name=escape(player.web_name),
        club=escape(player.team_name or ""),
        event=escape(template["category"][card.event]),
        card_summary=(
            html["card_summary"].format(
                line=escape(card.summary), text_color=template["palette"]["base"]["text"]
            )
            if card.summary
            else ""
        ),
        details=escape(card.details),
        notes=_reversal_html(template, card)
        + "".join(html["note"].format(text=escape(note)) for note in card.notes),
        sources=sources,
    )


def _share(template: Mapping[str, Any], text: str) -> str:
    url = WHATSAPP_SHARE_URL.format(text=quote(text, safe=""))
    return template["html"]["share"].format(
        url=escape(url), label=escape(template["whatsapp"]["button"])
    )


def _render_html(
    template: Mapping[str, Any],
    kind: AlertKind,
    title: str,
    headline: str,
    moment: str,
    groups: Mapping[str, list[Card]],
    share_text: str | None,
) -> str:
    html = template["html"]
    body = []
    if groups:
        summary = template["summary"]["separator"].join(
            html["summary_item"].format(label=escape(label), count=count)
            for label, count in _summary_items(template, groups)
        )
        body.append(
            html["summary"].format(summary=summary, legend=escape(template["grade"]["legend"]))
        )
        for event, cards in groups.items():
            body.append(
                html["group"].format(
                    color=template["palette"][event]["heading"],
                    heading=escape(template["category"][event]),
                )
            )
            body.extend(_render_card(template, card) for card in cards)
        body.append(html["spacer"])
    else:
        body.append(html["empty"].format(text=escape(template["digest"]["empty"])))
    return html["document"].format(
        title=escape(title),
        kind=escape(template["kind"][kind]),
        headline=escape(headline),
        moment=escape(moment),
        body="\n".join(body),
        share=_share(template, share_text) if share_text is not None else "",
        footer=escape(template["footer"]["text"]),
    )


def render_alert(
    kind: AlertKind,
    deadline: AlertDeadline,
    as_of: datetime,
    reports: Sequence[PlayerReport],
    template: Mapping[str, Any] | None = None,
) -> Message:
    template = template if template is not None else load_template()
    groups = group_cards(template, kind, reports, as_of)
    deadline_label = _deadline_label(template, deadline)
    # the title names only the players the body shows
    names = ", ".join(
        card.report.listed.player.web_name for cards in groups.values() for card in cards
    )
    title = template["title"][kind].format(deadline_label=deadline_label, players=names)
    headline = template["header"]["headline"].format(deadline_label=deadline_label)
    moment = _moment(template, deadline, as_of)
    # an empty digest has nothing worth sharing; the shared text leads with the title, which
    # tells a breaking or news alert apart from the digest
    share_text = _render_text(template, "whatsapp", title, moment, groups) if groups else None
    return Message(
        title=title,
        text=_render_text(template, "text", headline, moment, groups),
        html=_render_html(template, kind, title, headline, moment, groups, share_text),
    )
