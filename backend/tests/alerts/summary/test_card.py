from datetime import UTC, datetime

from sqlmodel import Session

from app.alerts.schemas import ManagerRef
from app.alerts.summary.card import (
    card_input,
    check_context,
    club_names,
    load_glossary_text,
    render_input,
)
from app.corroboration.schemas import FlagState
from app.fpl.models.reference import Season, Team
from tests.alerts.helpers import (
    SAKA,
    citation,
    corroboration,
    listed,
    report,
)

LABEL = "🔴 Nie zagra"


def _report(reversed_flag=None, reversed_post=None, with_others=True):
    value = corroboration(
        SAKA,
        anchor_x_id=100,
        supporting=[citation(101, "second")] if with_others else [],
        contradicting=(
            [
                citation(103, "doubter", label="contradicts"),
                citation(104, "earlier", label="contradicts"),
            ]
            if with_others
            else []
        ),
        reversed_post=citation(104, "earlier", label="contradicts") if reversed_post else None,
        reversed_flag=reversed_flag,
        event_type="out",
    )
    return report(
        listed(
            SAKA,
            percent="23.4",
            managers=(ManagerRef("Jan Kowalski", "Kowalski FC"),),
            widely_owned=True,
            trending=4,
        ),
        value,
    )


def test_input_holds_only_the_card_data():
    flag = FlagState("i", "Hamstring injury - 75% chance", datetime(2026, 10, 3, tzinfo=UTC))
    item = card_input(_report(reversed_flag=flag, reversed_post=True), LABEL)
    assert item is not None
    text = render_input(item, None)
    assert "Saka" in text and "Arsenal" in text
    assert LABEL in text and "event type: out" in text
    assert "## anchor — @anchoracct — 2026-10-04 14:30" in text
    assert "## supporting — @second — " in text
    assert "## contradicting — @doubter — " in text
    assert "## reversed — @earlier — " in text
    assert "text 100" in text and "text 101" in text
    assert "# FPL flag\nHamstring injury - 75% chance" in text
    for private in ("Kowalski", "Jan", "23.4", "Nowak"):
        assert private not in text


def test_the_reversed_post_is_not_listed_twice_as_contradicting():
    item = card_input(_report(reversed_post=True), LABEL)
    roles = [post.role for post in item.posts]
    assert roles.count("reversed") == 1
    assert roles.count("contradicting") == 1
    assert [post.author for post in item.posts if post.role == "reversed"] == ["earlier"]


def test_a_card_with_no_reversal_has_no_flag_section():
    item = card_input(_report(with_others=False), LABEL)
    assert "# FPL flag" not in render_input(item, None)
    assert item.flag_news is None


def test_a_report_without_an_anchor_gives_no_input():
    empty = _report()
    value = empty.corroboration
    object.__setattr__(value, "anchor", None)
    assert card_input(empty, LABEL) is None


def test_the_glossary_is_part_of_the_rendered_input_when_given():
    item = card_input(_report(), LABEL)
    glossary = load_glossary_text()
    assert "hamstring / hammy" in glossary
    assert "# Glossary" in render_input(item, glossary)
    assert "# Glossary" not in render_input(item, None)


def test_the_check_context_carries_texts_authors_and_clubs():
    flag = FlagState("i", "75% chance", datetime(2026, 10, 3, tzinfo=UTC))
    item = card_input(_report(reversed_flag=flag), LABEL)
    context = check_context(item, frozenset({"Arsenal", "Fulham"}))
    assert "text 100" in context.post_texts
    assert context.flag_news == "75% chance"
    assert "anchoracct" in context.authors
    assert context.event_type == "out" and context.club == "Arsenal"
    assert "Fulham" in context.clubs


def test_club_names_returns_the_names_of_the_season(db):
    with Session(db) as session:
        session.add(Season(label="2026/27"))
        session.add(Season(label="2025/26"))
        session.flush()
        session.add(Team(season="2026/27", fpl_id=1, name="Man City", short_name="MCI"))
        session.add(Team(season="2025/26", fpl_id=1, name="Old Club", short_name="OLD"))
        session.commit()
        names = club_names(session, "2026/27")
    assert names == frozenset({"Man City", "MCI"})
