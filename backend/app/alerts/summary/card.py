import tomllib
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Literal

from sqlalchemy import text
from sqlmodel import Session

from app.alerts.schemas import PlayerReport
from app.alerts.summary.checks import CheckContext
from app.content import PROMPTS_DIR
from app.core.local_time import WARSAW

Role = Literal["anchor", "supporting", "contradicting", "reversed"]
POST_TIME = "%Y-%m-%d %H:%M"
GLOSSARY_PATH = PROMPTS_DIR.parent / "alert_glossary.toml"


@dataclass(frozen=True)
class SummaryPost:
    role: Role
    author: str
    time: str
    text: str


@dataclass(frozen=True)
class SummaryInput:
    player_name: str
    club: str | None
    category_label: str
    event_type: str
    posts: tuple[SummaryPost, ...]
    flag_news: str | None


def card_input(report: PlayerReport, category_label: str) -> SummaryInput | None:
    result = report.corroboration
    if result.anchor is None:
        return None
    anchor = result.anchor.post
    posts = [
        SummaryPost(
            "anchor",
            anchor.original_author,
            anchor.created_at.astimezone(WARSAW).strftime(POST_TIME),
            anchor.text,
        )
    ]
    reversed_post = result.reversed_post
    others: list[tuple[Role, object]] = [("supporting", c) for c in result.supporting]
    others += [
        ("contradicting", c)
        for c in result.contradicting
        if reversed_post is None or c.x_id != reversed_post.x_id
    ]
    if reversed_post is not None:
        others.append(("reversed", reversed_post))
    for role, citation in others:
        posts.append(
            SummaryPost(
                role,  # type: ignore[arg-type]
                citation.original_author,  # type: ignore[attr-defined]
                citation.created_at.astimezone(WARSAW).strftime(POST_TIME),  # type: ignore[attr-defined]
                citation.text,  # type: ignore[attr-defined]
            )
        )
    flag = result.reversed_flag.news if result.reversed_flag is not None else None
    player = report.listed.player
    return SummaryInput(
        player_name=player.web_name,
        club=player.team_name,
        category_label=category_label,
        event_type=result.anchor.event_type,
        posts=tuple(posts),
        flag_news=flag or None,
    )


def club_names(session: Session, season: str) -> frozenset[str]:
    rows = session.execute(
        text("SELECT name, short_name FROM team WHERE season = :season"), {"season": season}
    )
    return frozenset(name for row in rows for name in row)


@cache
def load_glossary_text() -> str:
    data = tomllib.loads(Path(GLOSSARY_PATH).read_text(encoding="utf-8"))
    return "\n".join(f"{entry['term']} — {entry['meaning']}" for entry in data["term"])


def render_input(item: SummaryInput, glossary: str | None) -> str:
    sections = [
        "\n".join(
            [
                "# Card",
                f"Player: {item.player_name}",
                f"Club: {item.club or '-'}",
                f"Category: {item.category_label} (event type: {item.event_type})",
            ]
        ),
        "# Posts\n"
        + "\n\n".join(
            f"## {post.role} — @{post.author} — {post.time}\n{post.text}" for post in item.posts
        ),
    ]
    if item.flag_news:
        sections.append(f"# FPL flag\n{item.flag_news}")
    if glossary is not None:
        sections.append(f"# Glossary\n{glossary}")
    return "\n\n".join(sections)


def check_context(item: SummaryInput, clubs: frozenset[str]) -> CheckContext:
    return CheckContext(
        post_texts=tuple(post.text for post in item.posts),
        flag_news=item.flag_news or "",
        authors=tuple(post.author for post in item.posts),
        player_name=item.player_name,
        club=item.club,
        clubs=clubs,
        event_type=item.event_type,
    )
