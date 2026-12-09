import pytest

from app.alerts.summary.checks import (
    CHECK_ORDER,
    CheckContext,
    check_dates,
    check_form,
    check_numbers,
    check_quotes,
    run_checks,
)


def ctx(*posts: str, flag: str = "", **overrides) -> CheckContext:
    values = {
        "post_texts": tuple(posts),
        "flag_news": flag,
        "authors": ("FabrizioRomano",),
        "player_name": "Salah",
        "club": "Liverpool",
        "clubs": frozenset({"Liverpool", "Arsenal", "Man City"}),
        "event_type": "out",
    }
    values.update(overrides)
    return CheckContext(**values)


# form


def test_form_a_short_plain_line_passes():
    assert check_form("Salah wypada na dwa tygodnie.", ctx())


def test_form_a_line_break_fails():
    assert not check_form("Salah wypada.\nDwa tygodnie.", ctx())
    assert not check_form("Salah wypada.\rDwa tygodnie.", ctx())


def test_form_exactly_160_characters_passes_and_161_fails():
    assert check_form("a" * 160, ctx())
    assert not check_form("a" * 161, ctx())


@pytest.mark.parametrize(
    "line", ["*Salah* wypada", "Salah `wypada`", "# Salah wypada", "_Salah_ wypada"]
)
def test_form_markdown_fails(line):
    assert not check_form(line, ctx())


def test_form_a_markdown_link_fails():
    assert not check_form("Salah [wypada](https://x.com/a)", ctx())


def test_form_an_underscore_inside_a_handle_passes():
    assert check_form("Według @some_reporter Salah wypada.", ctx())


@pytest.mark.parametrize("line", ["Salah wypada 🔴", "Salah wypada ⚠️", "Salah ✅ wraca"])
def test_form_emoji_fails(line):
    assert not check_form(line, ctx())


# quotes


def test_quotes_no_quotes_passes():
    assert check_quotes("Salah wypada na dwa tygodnie.", ctx("anything"))


def test_quotes_a_verbatim_quote_passes_ignoring_case_and_outer_spaces():
    context = ctx("Slot: He will be out for two weeks")
    assert check_quotes('Trener: "he will be out for two weeks ".', context)


@pytest.mark.parametrize(
    "line",
    [
        'Trener: "will be out".',
        "Trener: „will be out”.",
        "Trener: “will be out”.",
        "Trener: «will be out».",
    ],
)
def test_quotes_each_quote_style_is_checked_against_the_posts(line):
    assert check_quotes(line, ctx("He will be out for two weeks"))
    assert not check_quotes(line, ctx("He is fine"))


def test_quotes_a_translated_quote_fails():
    assert not check_quotes('Trener: "będzie pauzował dwa tygodnie".', ctx("He will be out"))


def test_quotes_an_unclosed_quote_fails():
    assert not check_quotes('Trener: "will be out.', ctx("He will be out"))
    assert not check_quotes("Trener: „will be out.", ctx("He will be out"))


# numbers


def test_numbers_a_number_in_a_post_passes():
    assert check_numbers("Wypada na 3 tygodnie.", ctx("Out for 3 weeks"))


def test_numbers_a_number_in_the_flag_news_passes():
    assert check_numbers("Szansa 75%.", ctx("Doubt", flag="75% chance of playing"))


def test_numbers_a_percentage_with_no_number_anywhere_fails():
    assert not check_numbers("Szansa 75%.", ctx("Doubt", flag="Knock"))


def test_numbers_a_range_needs_both_ends():
    assert check_numbers("Pauza 2–3 tygodnie.", ctx("Out for 2-3 weeks"))
    assert not check_numbers("Pauza 2–3 tygodnie.", ctx("Out for 2 weeks"))


def test_numbers_a_glossary_phrase_with_digits_is_still_checked():
    assert not check_numbers("Czeka go 4–8 tygodni przerwy.", ctx("Out for a few weeks"))
    assert not check_numbers("Czeka go 4–8 tygodni przerwy.", ctx("Out for 4 weeks"))
    assert check_numbers("Czeka go 4–8 tygodni przerwy.", ctx("Out for 4 to 8 weeks"))


def test_numbers_a_digit_matches_the_english_word_in_the_post():
    assert check_numbers("Wypada na 2 tygodnie.", ctx("He is out for two weeks"))


def test_numbers_the_lineup_form_needs_no_number_in_the_posts():
    assert check_numbers("Wraca w 11-tce.", ctx("He starts"))
    assert check_numbers("Wróci w 11-stce.", ctx("He starts"))


def test_numbers_a_number_found_nowhere_fails():
    assert not check_numbers("Wypada na 6 tygodni.", ctx("Out for three weeks"))


def test_numbers_a_line_without_numbers_passes():
    assert check_numbers("Wypada.", ctx())


# dates


def test_dates_a_weekday_in_a_post_passes():
    assert check_dates("Wróci w sobotę.", ctx("Back on Saturday"))


def test_dates_a_weekday_in_no_post_fails():
    assert not check_dates("Wróci w sobotę.", ctx("Back soon"))


def test_dates_a_weekday_in_the_flag_news_passes():
    assert check_dates("Wróci w sobotę.", ctx(flag="Expected back Saturday"))


def test_dates_a_month_maps_to_its_english_name():
    assert check_dates("Wróci 15 grudnia.", ctx("Back on 15 December"))
    assert not check_dates("Wróci 15 grudnia.", ctx("Back on 15 January"))


def test_dates_a_polish_name_in_a_post_passes():
    assert check_dates("Wróci w sobotę.", ctx("Wróci w sobotę"))


def test_dates_a_line_without_dates_passes():
    assert check_dates("Wypada.", ctx())


def test_dates_a_word_that_only_looks_like_a_day_passes():
    assert check_dates("Wypada na środek tabeli.", ctx())


def test_run_checks_returns_the_first_failed_name():
    assert run_checks("Wypada na 9 tygodni.", ctx("Out for three weeks")) == "numbers"
    assert run_checks("Wypada.", ctx("Out")) is None
    assert CHECK_ORDER[:4] == ("form", "quotes", "numbers", "dates")
