from dataclasses import replace

import pytest

from app.alerts.cards import load_category_labels, parse_cards
from app.alerts.render import render_alert
from app.alerts.schemas import CardSummary
from tests.alerts.helpers import AS_OF, SAKA, corroboration, deadline, full_report, listed, report

LABELS = load_category_labels()
OLD_REVERSAL = "⚠️ Wcześniej pisano co innego — doniesienia się odwracają"
SOURCE = "  @anchoracct, 09.10 14:00: https://x.com/anchoracct/status/{x}"


def source(x_id: int) -> str:
    return SOURCE.format(x=x_id)


LAYOUT_2026_10_07 = "\n".join(
    [
        "Przed deadline'em GW6",
        "Stan na pt 09.10, 20:00",
        "",
        "Wypada ze składu",
        "",
        "Isak (Newcastle) — Wypada ze składu",
        "●●● potwierdzone · 2 konta · 3 godz. temu",
        OLD_REVERSAL,
        "Źródła:",
        source(10),
        source(11),
        "",
        "Gakpo (Liverpool) — Zaczyna na ławce",
        "●○○ plotka · 1 konto · wczoraj",
        "Źródło:",
        source(20),
    ]
)

LAYOUT_2026_10_31 = "\n".join(
    [
        "Gotowy do gry",
        "",
        "Kane (Tottenham) — Gotowy do gry",
        "●●○ prawdopodobne · 2 konta · 1 godz. temu",
        "Źródła:",
        source(30),
        "Zaprzecza:",
        source(31),
    ]
)

LAYOUT_2026_11_01 = "\n".join(
    [
        "🔴 Nie zagra",
        "",
        "Isak (Newcastle) — 🔴 Nie zagra",
        "●●○ prawdopodobne · 2 konta · 🆕 1 godz. temu",
        "⚠️ Wcześniej: @earlier, pt 09.10, 12:00: https://x.com/earlier/status/40",
        "Źródła:",
        source(41),
        source(42),
        "",
        "Gakpo (Liverpool) — 🟠 Wątpliwy",
        "●○○ plotka · 1 konto · 3 dni temu",
        "⚠️ Wcześniej: flaga FPL — 75% chance",
        "Źródło:",
        source(50),
    ]
)

LAYOUT_2026_12_11 = "\n".join(
    [
        "🟠 Wątpliwy",
        "",
        "Isak (Newcastle) — 🟠 Wątpliwy",
        "Trener mówi: nie wiadomo — ocena po treningu.",
        "●●● potwierdzone · 3 konta · 5 min temu",
        "Źródła:",
        source(60),
        "",
        "Gakpo (Liverpool) — 🟡 Na ławce",
        "Rotacja po meczu w środku tygodnia.",
        "●●○ prawdopodobne · 2 konta · 2 godz. temu",
        "Źródła:",
        source(70),
        source(71),
    ]
)


def shape(card):
    return (card.name, LABELS[card.label], card.grade, card.sources[0].x_id)


def test_the_layout_of_2026_10_07_has_old_labels_and_a_general_reversal_line():
    first, second = parse_cards(LAYOUT_2026_10_07)

    assert shape(first) == ("Isak", "out", "high", 10)
    assert first.reversal and first.reversed_source is None and not first.flag
    assert [s.x_id for s in first.sources] == [10, 11]
    assert shape(second) == ("Gakpo", "benched", "low", 20)
    assert not second.reversal


def test_the_layout_of_2026_10_31_has_available_with_its_old_label():
    (card,) = parse_cards(LAYOUT_2026_10_31)

    assert shape(card) == ("Kane", "available", "medium", 30)
    assert [s.x_id for s in card.contradicting] == [31]


def test_the_layout_of_2026_11_01_has_colour_labels_and_both_reversals():
    first, second = parse_cards(LAYOUT_2026_11_01)

    assert shape(first) == ("Isak", "out", "medium", 41)
    assert first.reversed_source is not None and first.reversed_source.x_id == 40
    assert shape(second) == ("Gakpo", "doubt", "low", 50)
    assert second.flag and second.flag_news == "75% chance"


def test_the_layout_of_2026_12_11_has_a_summary_line_before_the_grade():
    first, second = parse_cards(LAYOUT_2026_12_11)

    assert shape(first) == ("Isak", "doubt", "high", 60)
    assert shape(second) == ("Gakpo", "benched", "medium", 70)
    assert [s.x_id for s in second.sources] == [70, 71]


def test_a_summary_with_a_dash_is_not_taken_for_a_player_line():
    body = "\n".join(
        [
            "Isak (Newcastle) — 🟠 Wątpliwy",
            "Kontuzja — wróci za tydzień.",
            "●●○ prawdopodobne · 2 konta · 1 godz. temu",
            "Źródła:",
            source(80),
        ]
    )

    (card,) = parse_cards(body)

    assert card.name == "Isak" and card.grade == "medium"


@pytest.mark.parametrize(
    ("level", "grade"), [("high", "high"), ("medium", "medium"), ("low", "low")]
)
def test_every_grade_is_read_from_the_current_template(level, grade):
    value = corroboration(SAKA, level=level)
    message = render_alert("digest", deadline(), AS_OF, [report(listed(SAKA), value)])

    (card,) = parse_cards(message.text)

    assert card.grade == grade


@pytest.mark.parametrize("line", [None, "Saka wypada — kontuzja kolana."])
def test_the_current_template_parses_with_and_without_a_summary(line):
    original = full_report()
    shown = replace(original, summary=CardSummary(line, ())) if line else original
    message = render_alert("digest", deadline(), AS_OF, [shown])

    (card,) = parse_cards(message.text)

    assert shape(card) == ("Saka", "out", "medium", 100)
    assert [s.x_id for s in card.contradicting] == [103]
    assert card.reversed_source is not None and card.reversed_source.x_id == 104


def test_lines_that_are_not_cards_are_ignored():
    assert parse_cards("Przed deadline'em GW6\nBrak wiadomości — Trener śpi spokojnie.") == []
