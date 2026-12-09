import pytest

from app.alerts.summary.checks import (
    CHECK_ORDER,
    CheckContext,
    check_category,
    check_dates,
    check_form,
    check_glossary,
    check_names,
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
    assert not check_quotes("Trener: ‘will be out.", ctx("He will be out"))


@pytest.mark.parametrize(
    "line",
    [
        "Trener: ‘will be out’.",
        "Trener: ‚will be out’.",
        "Trener: ‹will be out›.",
        "Trener: »will be out«.",
    ],
)
def test_quotes_single_and_inner_quote_styles_are_checked_against_the_posts(line):
    assert check_quotes(line, ctx("He will be out for two weeks"))
    assert not check_quotes(line, ctx("He is fine"))


def test_quotes_a_translated_quote_in_single_marks_fails():
    context = ctx("Arteta: Saka will miss a month")
    assert not check_quotes("Arteta: ‘Saka nie zagra przez miesiąc’.", context)


def test_quotes_an_empty_quoted_span_fails():
    assert not check_quotes('Trener: "".', ctx("He will be out"))
    assert not check_quotes("Trener: „ ”.", ctx("He will be out"))


def test_quotes_an_apostrophe_inside_a_word_is_not_a_quote():
    assert check_quotes("Pauza Kane’a potwierdzona.", ctx("Kane is out"))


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


def test_numbers_a_polish_number_word_needs_the_number_in_a_post():
    assert not check_numbers("Saka wypada na cztery tygodnie.", ctx("Out for 2-3 weeks"))
    assert check_numbers("Saka wypada na dwa-trzy tygodnie.", ctx("Out for 2-3 weeks"))
    assert check_numbers("Saka wypada na trzy tygodnie.", ctx("Out for three weeks"))
    assert check_numbers("Pauza dwóch tygodni.", ctx("He misses 2 games"))
    assert not check_numbers("Pauza dwóch tygodni.", ctx("He misses a few games"))


def test_numbers_a_polish_number_word_in_a_polish_post_passes():
    assert check_numbers("Wypada na pięć tygodni.", ctx("Wypada na pięć tygodni"))


def test_numbers_a_word_containing_a_number_word_is_not_a_number():
    assert check_numbers("Wraca do pierwszej jedenastki.", ctx("He starts"))
    assert check_numbers("Porro jest jednym ze znaków zapytania.", ctx("Porro a doubt"))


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


def test_dates_an_abbreviated_english_name_passes():
    assert check_dates("Pauza do 21 listopada.", ctx(flag="Suspended until 21 Nov"))
    assert check_dates("Wróci w piątek.", ctx("Back on Fri"))
    assert not check_dates("Pauza do 21 grudnia.", ctx(flag="Suspended until 21 Nov"))


def test_dates_a_polish_name_in_a_post_passes():
    assert check_dates("Wróci w sobotę.", ctx("Wróci w sobotę"))


def test_dates_a_line_without_dates_passes():
    assert check_dates("Wypada.", ctx())


def test_dates_a_word_that_only_looks_like_a_day_passes():
    assert check_dates("Wypada na środek tabeli.", ctx())


def test_run_checks_returns_the_first_failed_name():
    assert run_checks("Wypada na 9 tygodni.", ctx("Out for three weeks")) == "numbers"
    assert run_checks("Wypada.", ctx("Out")) is None


# names


def test_names_the_first_word_and_the_first_word_of_a_sentence_are_not_checked():
    assert check_names("Kowalski wypada. Nowak też.", ctx("Out"))


def test_names_a_word_after_a_colon_is_checked():
    assert not check_names("Trener: Nowak potwierdził.", ctx("Out"))
    assert not check_names("Arteta: Rice też wypada.", ctx("Arteta: Salah is out"))
    assert check_names("Arteta: Salah wypada.", ctx("Arteta: Salah is out"))


def test_names_a_name_in_a_post_passes_with_a_polish_ending():
    assert check_names("Według Salaha wypada.", ctx("Salah is out"))
    assert check_names("Pauza po słowach Artety.", ctx("Arteta said he is out"))


def test_names_the_players_club_and_another_season_club_pass():
    assert check_names("Pauza po meczu z Arsenalem.", ctx("Out"))
    assert check_names("Pauza w Liverpoolu.", ctx("Out"))
    assert check_names("Wypada przed meczem z Man City.", ctx("Out"))


def test_names_the_full_name_of_an_abbreviated_club_passes_with_a_polish_ending():
    clubs = frozenset({"Liverpool", "Man Utd", "Spurs"})
    assert check_names("Pauza przed meczem Manchesteru United.", ctx("Out", clubs=clubs))
    assert check_names("Pauza po meczu z Tottenhamem Hotspur.", ctx("Out", clubs=clubs))


def test_names_the_full_name_of_a_club_outside_the_season_fails():
    assert not check_names("Pauza po meczu z Tottenhamem.", ctx("Out"))
    assert not check_names("Pauza po meczu z Leicester.", ctx("Out"))


def test_names_a_competition_name_passes():
    assert check_names("Pauza po meczu w Lidze Mistrzów.", ctx("Out"))


def test_names_a_name_matches_with_or_without_accents():
    assert check_names("Pauza, mówi Régis Le Bris.", ctx("Regis Le Bris says he is out"))
    assert check_names("Pauza, mówi Regis.", ctx("Régis says he is out"))
    assert not check_names("Pauza, mówi Rodri.", ctx("Régis says he is out"))


def test_names_the_polish_instrumental_passes():
    assert check_names("Pauza, wraca z Calafiorim.", ctx("Calafiori is out"))
    assert check_names("Pauza, mówi o Ezego.", ctx("Eze is out"))


def test_names_a_nation_passes_only_when_a_post_names_it():
    assert check_names("Pauza po meczu kadry Anglii.", ctx("Hurt on England duty"))
    assert check_names("Wycofany z kadry, Niemiec nie powoła.", ctx("Germany withdrew him"))
    assert check_names("Pauza po meczu Brazylii.", ctx("Hurt for Brazil"))
    assert not check_names("Saka wycofany z kadry, Brazylia go nie powoła.", ctx("Out"))
    assert not check_names("Pauza po meczu kadry Anglii.", ctx("Out"))


def test_names_a_polish_genitive_with_an_apostrophe_passes():
    assert check_names("Pauza Kane'a potwierdzona.", ctx("Kane is out"))
    assert check_names("Pauza Kane’a potwierdzona.", ctx("Kane's ankle"))
    assert not check_names("Pauza Kane'a potwierdzona.", ctx("Salah is out"))


def test_names_a_stem_alternation_before_the_locative_ending_passes():
    assert check_names("Mówi się o Sace.", ctx("Saka is out"))
    assert check_names("Pisano o Artecie.", ctx("Arteta said"))
    assert check_names("Pisano o Oldze.", ctx("Olga said"))
    assert not check_names("Pisano o Sace.", ctx("Salah is out"))


def test_names_the_player_name_passes():
    assert check_names("Pauza. Mówi o tym Salah.", ctx("Out"))


def test_names_an_always_allowed_name_passes():
    assert check_names("Pauza i flaga w FPL.", ctx("Out"))


def test_names_a_name_found_nowhere_fails():
    assert not check_names("Pauza po faulu Rodriego.", ctx("Salah is out"))


def test_names_a_handle_passes_only_for_an_author():
    assert check_names("Pauza, pisze @FabrizioRomano.", ctx("Out"))
    assert not check_names("Pauza, pisze @someoneelse.", ctx("Out"))


def test_names_lowercase_words_are_not_checked():
    assert check_names("Pauza po uderzeniu w kostkę.", ctx("Out"))


# category

CATEGORY_CASES = [
    ("out", "Zagra od pierwszej minuty."),
    ("doubt", "Na pewno zagra."),
    ("benched", "Wyjdzie w podstawie."),
    ("available", "Nie zagra w weekend."),
    ("confirmed_starter", "Nie zagra w weekend."),
]


@pytest.mark.parametrize(("event", "line"), CATEGORY_CASES)
def test_category_a_contradicting_phrase_fails(event, line):
    assert not check_category(line, ctx(event_type=event))


def test_category_the_same_phrase_passes_on_a_category_it_does_not_contradict():
    assert check_category("Zagra od pierwszej minuty.", ctx(event_type="confirmed_starter"))
    assert check_category("Nie zagra w weekend.", ctx(event_type="out"))


def test_category_ignores_case_and_matches_whole_words():
    assert not check_category("ZAGRA OD PIERWSZEJ MINUTY.", ctx(event_type="out"))
    assert check_category("Wypada na dwa tygodnie.", ctx(event_type="out"))


@pytest.mark.parametrize("space", ["\u00a0", "  ", "\t"])
def test_category_matches_across_any_whitespace(space):
    line = f"Saka gotowy{space}do gry."
    assert not check_category(line, ctx(event_type="out"))


@pytest.mark.parametrize(
    ("event", "line"),
    [
        ("out", "Saka nie będzie gotowy do gry."),
        ("out", "Saka nie wraca do składu."),
        ("out", "Saka nie zagra od pierwszej minuty."),
        ("available", "Saka nie jest wykluczony."),
        ("doubt", "Saka nie jest zdrowy."),
    ],
)
def test_category_a_negated_phrase_agrees_with_the_card(event, line):
    assert check_category(line, ctx(event_type=event))


def test_category_a_negation_far_before_the_phrase_does_not_count():
    assert not check_category("Nie pauzuje i wraca, już gotowy do gry.", ctx(event_type="out"))
    assert not check_category("Saka na pewno nie zagra.", ctx(event_type="available"))


# glossary


def test_glossary_a_rejected_term_fails():
    assert not check_glossary("Salah fit na weekend.", ctx())
    assert not check_glossary("Salah out of favour.", ctx())
    assert not check_glossary("Kolejna autozmiana.", ctx())


def test_glossary_matches_whole_words_and_ignores_case():
    assert check_glossary("Salah wraca po fitness test.", ctx())
    assert check_glossary("Salah i profit.", ctx())
    assert not check_glossary("Salah FIT.", ctx())


def test_run_checks_runs_every_check_in_order():
    assert CHECK_ORDER == ("form", "quotes", "numbers", "dates", "names", "category", "glossary")
    assert run_checks("Salah wypada.\nDwa.", ctx()) == "form"
    assert run_checks("Pauza po faulu Rodriego.", ctx("Out")) == "names"
    assert run_checks("Zagra od pierwszej minuty.", ctx("Out")) == "category"
    assert run_checks("Pauza, ale fit.", ctx("Out")) == "glossary"
