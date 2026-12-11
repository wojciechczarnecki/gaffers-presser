import ast
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from app.alerts.render import age_text, load_template, plural_form, render_alert
from app.alerts.schemas import ManagerRef
from app.core.local_time import WARSAW
from app.corroboration.schemas import Claim, Corroboration, FlagState, RetrievalReport
from tests.alerts.helpers import (
    AS_OF,
    POST_TIME,
    SAKA,
    citation,
    corroboration,
    deadline,
    full_report,
    listed,
    player_ref,
    post_ref,
    report,
)

TEMPLATE = load_template()
MARKER = TEMPLATE["sources"]["new_marker"]
ISAK = player_ref(2, "Isak", "Newcastle")
PALMER = player_ref(3, "Palmer", "Chelsea")
HALL = player_ref(4, "Hall", "Newcastle")
KANE = player_ref(5, "Kane", "Tottenham")


def reversed_line(account, x_id, created_at=POST_TIME, new=False):
    local = created_at.astimezone(WARSAW)
    return TEMPLATE["note"]["reversed_post"].format(
        earlier=TEMPLATE["note"]["earlier"],
        account=account,
        time=TEMPLATE["header"]["day_time"].format(
            weekday=TEMPLATE["header"]["weekdays"][local.weekday()],
            date=local.strftime("%d.%m"),
            time=local.strftime("%H:%M"),
        ),
        url=f"https://x.com/{account}/status/{x_id}",
        marker=MARKER if new else "",
    )


def player_report(player, event_type="doubt", supporters=0, percent="10", level="medium", **kw):
    supporting = [citation(500 + player.fpl_id * 10 + i, f"s{i}") for i in range(supporters)]
    return report(
        listed(player, percent=percent, claims=(player.fpl_id * 100,)),
        corroboration(
            player,
            anchor_x_id=player.fpl_id * 100,
            supporting=supporting,
            event_type=event_type,
            level=level,
            **kw,
        ),
    )


def test_card_shows_the_news_grade_accounts_age_and_sources():
    message = render_alert("digest", deadline(), AS_OF, [full_report()])
    text = message.text

    assert "Saka (Arsenal) — " + TEMPLATE["category"]["out"] in text
    assert TEMPLATE["grade"]["medium"] in text
    details = TEMPLATE["grade"]["separator"].join(
        (
            TEMPLATE["grade"]["medium"],
            TEMPLATE["accounts"]["few"].format(count=3),  # the anchor and 2 supporting
            TEMPLATE["accounts"]["against"].format(count=1),
            TEMPLATE["age"]["fresh"].format(  # the anchor is 90 minutes old
                age=TEMPLATE["age"]["hours"].format(count=1)
            ),
        )
    )
    assert details in text and details in message.html
    assert reversed_line("earlier", 104) in text
    assert TEMPLATE["note"]["search_failed"] in text
    assert TEMPLATE["sources"]["contradicting"] in text
    for url in (
        "https://x.com/anchoracct/status/100",
        "https://x.com/second/status/101",
        "https://x.com/third/status/102",
        "https://x.com/doubter/status/103",
    ):
        assert url in text and url in message.html
    # a repost names the original author, linked through the repost
    assert "@origin" in text and "@third" not in text


def _reversal_report(contradicting, reversed_index=0, **kw):
    cited = [citation(103 + i, name, label="contradicts") for i, name in enumerate(contradicting)]
    return report(
        listed(SAKA, claims=(100,)),
        corroboration(
            SAKA,
            event_type="available",
            contradicting=cited,
            reversed_post=cited[reversed_index],
            **kw,
        ),
    )


def test_reversal_line_names_the_post_and_it_is_not_listed_again():
    reports = [_reversal_report(["doubter", "other"])]
    message = render_alert("digest", deadline(), AS_OF, reports)
    line = reversed_line("doubter", 103)
    whatsapp = share_text(message.html)
    for part in (message.text, whatsapp):
        assert line in part
        assert part.index(line) < part.index(TEMPLATE["sources"]["one"] + ":")
        listed_under = part[part.index(TEMPLATE["sources"]["contradicting"]) :]
        assert "https://x.com/other/status/104" in listed_under
        assert "https://x.com/doubter/status/103" not in listed_under
    assert message.text.count("https://x.com/doubter/status/103") == 1
    assert TEMPLATE["accounts"]["against"].format(count=2) in message.text
    assert message.html.count("https://x.com/doubter/status/103") == 1
    assert 'href="https://x.com/doubter/status/103"' in message.html
    assert TEMPLATE["note"]["earlier"] in message.html


def test_reversal_line_shows_the_day_and_time_of_the_reversed_post():
    message = render_alert("digest", deadline(), AS_OF, [_reversal_report(["doubter"])])
    # POST_TIME is Sunday 4 October, 14:30 in Warsaw
    assert "@doubter, nd 04.10, 14:30: https://x.com/doubter/status/103" in message.text
    assert "nd 04.10, 14:30" in message.html


def test_a_new_reversed_post_is_marked_new_only_in_a_news_alert():
    reports = [replace(_reversal_report(["doubter"]), new_x_ids=frozenset({103}))]
    news = render_alert("news", deadline(), AS_OF, reports)
    assert reversed_line("doubter", 103, new=True) in news.text
    assert reversed_line("doubter", 103, new=True) in share_text(news.html)
    new_link = (
        'href="https://x.com/doubter/status/103" style="color:#37003c;'
        + TEMPLATE["html"]["new_weight"]
    )
    assert new_link in news.html
    digest = render_alert("digest", deadline(), AS_OF, reports)
    assert reversed_line("doubter", 103) in digest.text
    assert MARKER not in digest.text


def test_a_card_whose_only_contradicting_post_is_the_reversed_one_has_no_zaprzecza():
    message = render_alert("digest", deadline(), AS_OF, [_reversal_report(["doubter"])])
    assert reversed_line("doubter", 103) in message.text
    assert TEMPLATE["accounts"]["against"].format(count=1) in message.text
    assert TEMPLATE["sources"]["contradicting"] not in message.text
    assert TEMPLATE["sources"]["contradicting"] not in message.html


def test_flag_reversal_line_shows_the_flag_news():
    flagged = FlagState("d", "Hip injury - 75% chance of playing", AS_OF)
    bare = FlagState("d", "", AS_OF)
    for state, expected in (
        (
            flagged,
            TEMPLATE["note"]["reversed_flag"].format(
                earlier=TEMPLATE["note"]["earlier"], news=flagged.news
            ),
        ),
        (
            bare,
            TEMPLATE["note"]["reversed_flag_no_news"].format(earlier=TEMPLATE["note"]["earlier"]),
        ),
    ):
        one = report(
            listed(SAKA, claims=(100,)),
            corroboration(SAKA, event_type="available", reversed_flag=state),
        )
        message = render_alert("digest", deadline(), AS_OF, [one])
        assert expected in message.text
        assert expected in message.html
        assert expected in share_text(message.html)
        assert TEMPLATE["sources"]["contradicting"] not in message.text


def test_no_ownership_managers_certainty_or_new_marker_in_a_digest():
    message = render_alert("digest", deadline(), AS_OF, [full_report()])
    for part in (message.text, message.html):
        for hidden in ("Jan Kowalski", "Kowalski FC", "Nowak XI", "23.4", MARKER):
            assert hidden not in part
    assert "czas warszawski" not in message.text


def test_notes_only_when_flagged():
    plain = report(
        listed(SAKA, managers=(ManagerRef("Jan Kowalski", "Kowalski FC"),)),
        corroboration(SAKA),
    )
    text = render_alert("news", deadline(), AS_OF, [plain]).text
    assert TEMPLATE["note"]["earlier"] not in text
    assert TEMPLATE["note"]["search_failed"] not in text
    failed = report(listed(SAKA), corroboration(SAKA), search_failed=True)
    assert (
        TEMPLATE["note"]["search_failed"] in render_alert("news", deadline(), AS_OF, [failed]).text
    )


def test_new_sources_are_marked_only_in_news():
    news = render_alert("news", deadline(), AS_OF, [full_report()])
    marked = [line for line in news.text.splitlines() if MARKER in line]
    assert len(marked) == 2
    assert {"status/100" in line or "status/102" in line for line in marked} == {True}
    bold = f'style="color:#37003c;{TEMPLATE["html"]["new_weight"]}"'
    assert news.html.count(bold) == 2
    for kind in ("digest", "breaking"):
        other = render_alert(kind, deadline(), AS_OF, [full_report()])
        assert MARKER not in other.text
        assert bold not in other.html


def test_groups_follow_the_event_order_with_a_summary():
    reports = [
        player_report(SAKA, "confirmed_starter"),
        player_report(ISAK, "doubt"),
        player_report(PALMER, "out"),
        player_report(HALL, "doubt"),
        player_report(KANE, "available"),
    ]
    message = render_alert("digest", deadline(), AS_OF, reports)
    text = message.text

    headings = [
        TEMPLATE["category"][event] for event in ("out", "doubt", "available", "confirmed_starter")
    ]
    positions = [text.index(heading) for heading in headings]
    assert positions == sorted(positions)
    assert TEMPLATE["category"]["benched"] not in text
    assert text.index("Palmer") < text.index("Isak") < text.index("Kane") < text.index("Saka")
    assert f"{TEMPLATE['category']['doubt'].lower()} 2" in text
    assert TEMPLATE["category"]["benched"].lower() not in text
    for heading in headings:
        assert heading in message.html


def test_available_group_comes_before_zagra_with_its_counter():
    reports = [
        player_report(SAKA, "confirmed_starter"),
        player_report(ISAK, "available"),
        player_report(PALMER, "out"),
        player_report(HALL, "benched"),
    ]
    message = render_alert("digest", deadline(), AS_OF, reports)
    text = message.text

    headings = [
        TEMPLATE["category"][event]
        for event in ("out", "benched", "available", "confirmed_starter")
    ]
    positions = [text.index(heading) for heading in headings]
    assert positions == sorted(positions)
    assert f"{TEMPLATE['category']['available'].lower()} 1" in text
    assert "Isak (Newcastle) — " + TEMPLATE["category"]["available"] in text


AC1_CATEGORIES = {
    "out": "🔴 Nie zagra",
    "doubt": "🟠 Wątpliwy",
    "benched": "🟡 Na ławce",
    "available": "🟢 Gotowy do gry",
    "confirmed_starter": "🟢 Zagra",
}


def test_one_category_name_in_header_counter_and_card():
    assert dict(TEMPLATE["category"]) == AC1_CATEGORIES
    for event, name in AC1_CATEGORIES.items():
        reports = [player_report(SAKA, event)]
        message = render_alert("digest", deadline(), AS_OF, reports)
        whatsapp = share_text(message.html)
        for part in (message.text, message.html, whatsapp):
            assert part is not None
            assert name in part
            counter = f"{name.lower()} <b>1</b>" if part is message.html else f"{name.lower()} 1"
            assert counter in part
            assert "✅" not in part
        assert "Saka (Arsenal) — " + name in message.text
        assert "*Saka* (Arsenal) — " + name in whatsapp
        assert name in message.html and message.html.count(name) >= 2


def test_gotowy_and_zagra_accents_differ_and_are_not_blue():
    available = TEMPLATE["palette"]["available"]["accent"]
    zagra = TEMPLATE["palette"]["confirmed_starter"]["accent"]
    assert available != zagra
    assert "#2e90fa" not in (available, zagra)
    html = render_alert("digest", deadline(), AS_OF, [player_report(ISAK, "available")]).html
    assert available in html
    assert TEMPLATE["palette"]["available"]["heading"] in html


def test_within_a_group_most_accounts_first_then_overall_ownership():
    disputed = report(
        listed(PALMER, percent="1", claims=(300,)),
        corroboration(
            PALMER, anchor_x_id=300, contradicting=[citation(301, "x"), citation(302, "y")]
        ),
    )
    reports = [
        player_report(SAKA, supporters=0, percent="60"),
        player_report(ISAK, supporters=1, percent="5"),
        disputed,  # 1 for, 2 against: the most accounts in total
        player_report(HALL, supporters=0, percent="20"),
    ]
    text = render_alert("digest", deadline(), AS_OF, reports).text
    order = sorted(("Saka", "Isak", "Palmer", "Hall"), key=text.index)
    assert order == ["Palmer", "Isak", "Saka", "Hall"]


def test_unknown_event_type_is_left_out_and_the_rest_still_renders():
    odd = player_report(ISAK, "fit")
    message = render_alert("breaking", deadline(), AS_OF, [odd, player_report(SAKA)])
    assert "Isak" not in message.text and "Isak" not in message.title
    assert "Saka" in message.text and "Saka" in message.title


def test_a_report_without_an_anchor_is_left_out():
    empty = Corroboration(
        player=ISAK,
        as_of=AS_OF,
        window_start=AS_OF - timedelta(days=3),
        new_since=AS_OF - timedelta(days=3),
        anchor=None,
        retrieval=RetrievalReport("skipped", "no claim in the window"),
    )
    message = render_alert("breaking", deadline(), AS_OF, [report(listed(ISAK), empty)])
    assert "Isak" not in message.text and "Isak" not in message.title
    assert TEMPLATE["digest"]["empty"] in message.text


def test_empty_digest_says_so():
    message = render_alert("digest", deadline(), AS_OF, [])
    assert TEMPLATE["digest"]["empty"] in message.text
    assert TEMPLATE["digest"]["empty"] in message.html
    with_news = render_alert("digest", deadline(), AS_OF, [full_report()]).text
    assert TEMPLATE["digest"]["empty"] not in with_news


def test_low_grade_card_is_dashed():
    low = render_alert("digest", deadline(), AS_OF, [player_report(SAKA, level="low")]).html
    assert "5px dashed" in low and "5px solid" not in low
    medium = render_alert("digest", deadline(), AS_OF, [player_report(SAKA)]).html
    assert "5px solid" in medium


def test_age_of_news_from_the_last_24_hours_is_marked_new():
    mark = TEMPLATE["age"]["fresh"].format(age="")
    fresh = render_alert("digest", deadline(), AS_OF, [player_report(SAKA)])  # 90 minutes old
    assert mark + TEMPLATE["age"]["hours"].format(count=1) in fresh.text
    assert mark in fresh.html
    day_old = render_alert(
        "digest", deadline(), AS_OF + timedelta(hours=22, minutes=30), [player_report(SAKA)]
    )
    assert mark in day_old.text  # 24 hours old
    older = render_alert("digest", deadline(), AS_OF + timedelta(hours=23), [player_report(SAKA)])
    assert mark not in older.text and mark not in older.html


def test_news_of_the_last_24_hours_comes_first_within_a_group():
    old_but_backed = report(
        listed(ISAK, percent="60", claims=(200,)),
        replace(
            corroboration(ISAK, 200, supporting=[citation(201, "a"), citation(202, "b")]),
            anchor=Claim(
                post_ref(200, "anchoracct", AS_OF - timedelta(hours=30)), "doubt", "likely"
            ),
        ),
    )
    fresh_single = player_report(SAKA, percent="1")  # the anchor is 90 minutes old
    text = render_alert("digest", deadline(), AS_OF, [old_but_backed, fresh_single]).text
    assert text.index("Saka") < text.index("Isak")


def test_age_text():
    def age(delta: timedelta) -> str:
        return age_text(TEMPLATE, AS_OF - delta, AS_OF)

    assert age(timedelta(seconds=10)) == TEMPLATE["age"]["minutes"].format(count=1)
    assert age(timedelta(minutes=42)) == TEMPLATE["age"]["minutes"].format(count=42)
    assert age(timedelta(hours=5, minutes=50)) == TEMPLATE["age"]["hours"].format(count=5)
    # AS_OF is Sunday 16:00 in Warsaw; older news counts calendar days
    assert age(timedelta(hours=30)) == TEMPLATE["age"]["day"]  # Saturday 10:00
    assert age(timedelta(hours=41)) == TEMPLATE["age"]["days"].format(count=2)  # Friday 23:00
    assert age(timedelta(days=8, hours=3)) == TEMPLATE["age"]["days"].format(count=8)
    assert age(-timedelta(minutes=5)) == TEMPLATE["age"]["minutes"].format(count=1)


def test_accounts_use_the_matching_plural_form():
    def text(supporters: int) -> str:
        return render_alert(
            "digest", deadline(), AS_OF, [player_report(SAKA, supporters=supporters)]
        ).text

    assert TEMPLATE["accounts"]["one"] in text(0)
    assert TEMPLATE["accounts"]["few"].format(count=3) in text(2)
    assert TEMPLATE["accounts"]["many"].format(count=5) in text(4)


def test_html_escapes_values():
    odd = player_ref(9, "O'Brien <b>", "A&B")
    html = render_alert("digest", deadline(), AS_OF, [player_report(odd)]).html
    assert "O&#x27;Brien &lt;b&gt;" in html and "A&amp;B" in html
    assert "<b>" not in html.replace("<b>1</b>", "")


def share_text(html: str) -> str | None:
    match = re.search(r'href="(https://wa\.me/[^"]*)"', html)
    if match is None:
        return None
    url = urlsplit(unescape(match.group(1)))
    assert (url.netloc, url.path) == ("wa.me", "/")
    return parse_qs(url.query)["text"][0]


def test_share_button_carries_the_alert_as_whatsapp_text():
    message = render_alert("digest", deadline(), AS_OF, [full_report()])
    text = share_text(message.html)

    assert text is not None
    assert TEMPLATE["whatsapp"]["button"] in message.html
    whatsapp = TEMPLATE["whatsapp"]
    assert text.startswith(whatsapp["headline"].format(headline=message.title) + "\n")
    assert whatsapp["group"].format(heading=TEMPLATE["category"]["out"]) in text
    club = whatsapp["club"].format(club="Arsenal")
    assert (
        whatsapp["player"].format(name="Saka", club=club, event=TEMPLATE["category"]["out"]) in text
    )
    assert reversed_line("earlier", 104) in text
    for url in (
        "https://x.com/anchoracct/status/100",
        "https://x.com/doubter/status/103",
    ):
        assert url in text
    # the e-mail's own plain-text part keeps its own layout
    assert text not in message.text


def test_share_text_survives_encoding_of_polish_letters_emoji_and_markup():
    odd = player_ref(9, "Świderski <b>", "A&B #1 ?x=1")
    message = render_alert("digest", deadline(), AS_OF, [player_report(odd)])
    text = share_text(message.html)

    assert text is not None
    whatsapp = TEMPLATE["whatsapp"]
    club = whatsapp["club"].format(club="A&B #1 ?x=1")
    event = TEMPLATE["category"]["doubt"]
    assert whatsapp["player"].format(name="Świderski <b>", club=club, event=event) in text
    assert TEMPLATE["category"]["doubt"].split()[0] in text  # the emoji of the group
    assert "<b>" not in message.html.replace("<b>1</b>", "")


def test_news_share_text_marks_new_sources():
    reports = [replace(full_report(), new_x_ids=frozenset({101}))]
    text = share_text(render_alert("news", deadline(), AS_OF, reports).html)
    assert text is not None
    assert f"https://x.com/second/status/101{MARKER}" in text


def test_breaking_share_text_leads_with_the_breaking_title():
    message = render_alert("breaking", deadline(), AS_OF, [player_report(SAKA)])
    text = share_text(message.html)
    assert text is not None
    assert message.title.startswith(TEMPLATE["title"]["breaking"].split("{")[0])
    assert text.startswith(TEMPLATE["whatsapp"]["headline"].format(headline=message.title))


def test_empty_digest_has_no_share_button():
    html = render_alert("digest", deadline(), AS_OF, []).html
    assert share_text(html) is None
    assert TEMPLATE["whatsapp"]["button"] not in html


def test_plural_forms_follow_polish_rules():
    forms = {count: plural_form(count) for count in (1, 2, 3, 4, 5, 11, 12, 14, 21, 22, 25, 104)}
    assert forms == {
        1: "one",
        2: "few",
        3: "few",
        4: "few",
        5: "many",
        11: "many",
        12: "many",
        14: "many",
        21: "many",
        22: "few",
        25: "many",
        104: "few",
    }


def day_time(weekday: int, date: str, time: str) -> str:
    return TEMPLATE["header"]["day_time"].format(
        weekday=TEMPLATE["header"]["weekdays"][weekday], date=date, time=time
    )


def test_times_are_warsaw():
    as_of = datetime(2026, 10, 4, 14, 0, tzinfo=UTC)
    message = render_alert("digest", deadline(), as_of, [full_report()])
    moment = TEMPLATE["header"]["moment"].format(
        as_of="16:00", deadline=day_time(6, "04.10", "18:00")
    )
    assert moment in message.text and moment in message.html  # the deadline is 16:00 UTC
    assert POST_TIME.hour == 12 and "04.10 14:30" in message.text  # a post at 12:30 UTC


def test_alert_moment_on_another_day_than_the_deadline_shows_its_day():
    as_of = datetime(2026, 10, 3, 20, 30, tzinfo=UTC)  # Saturday 22:30 in Warsaw
    text = render_alert("digest", deadline(), as_of, []).text
    moment = TEMPLATE["header"]["moment"].format(
        as_of=day_time(5, "03.10", "22:30"), deadline=day_time(6, "04.10", "18:00")
    )
    assert moment in text


def test_rehearsal_title_names_the_rehearsal_moment():
    title = render_alert("digest", deadline(rehearsal=True), AS_OF, []).title
    assert "2026-10-04 18:00" in title
    assert "GW" not in title


def test_breaking_title_lists_the_players():
    title = render_alert("breaking", deadline(), AS_OF, [player_report(SAKA)]).title
    assert "GW6" in title and "Saka" in title


def test_alerts_code_has_no_polish_literals():
    polish = set("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ")
    root = Path(__file__).resolve().parents[2] / "app" / "alerts"
    files = list(root.rglob("*.py"))
    assert files
    for path in files:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert not polish & set(node.value), f"{path.name}: {node.value!r}"


SUMMARY_LINE = "Saka ma uraz kostki i pauzuje dwa tygodnie."


def _with_summary(base, line, outcome="generated"):
    from app.alerts.schemas import CardSummary, SummaryAttempt

    attempt = SummaryAttempt(
        "2026/27", base.listed.player.fpl_id, 1, line, outcome, None, "m", "p", 1, 1, 0.0, 0.1, None
    )
    return replace(base, summary=CardSummary(line if outcome == "generated" else None, (attempt,)))


def test_summary_line_sits_under_the_player_line_in_all_three_parts():
    base = full_report()
    message = render_alert("digest", deadline(), AS_OF, [_with_summary(base, SUMMARY_LINE)])
    plain = render_alert("digest", deadline(), AS_OF, [base])

    lines = message.text.split("\n")
    player_index = next(i for i, line in enumerate(lines) if line.startswith("Saka (Arsenal) —"))
    assert lines[player_index + 1] == SUMMARY_LINE
    assert lines[player_index + 2] == plain.text.split("\n")[player_index + 1]

    shared = share_text(message.html).split("\n")
    player_index = next(i for i, line in enumerate(shared) if line.startswith("*Saka*"))
    assert shared[player_index + 1] == SUMMARY_LINE
    assert shared[player_index + 2] == share_text(plain.html).split("\n")[player_index + 1]

    html = message.html
    event = escape_html(TEMPLATE["category"]["out"])
    start = html.index(f">{event}</div>")
    details = html.index(escape_html(plain_details(plain)), start)
    between = html[start:details]
    assert escape_html(SUMMARY_LINE) in between
    assert between.count("<div") == 2  # the summary and the details


def escape_html(value: str) -> str:
    from html import escape

    return escape(value)


def plain_details(message) -> str:
    return next(line for line in message.text.split("\n") if TEMPLATE["grade"]["medium"] in line)


def test_summary_line_is_escaped_in_html():
    message = render_alert(
        "digest", deadline(), AS_OF, [_with_summary(full_report(), "Saka <b>&</b> uraz")]
    )
    assert "Saka &lt;b&gt;&amp;&lt;/b&gt; uraz" in message.html


def test_rejected_failed_or_empty_summary_renders_as_without_summary():
    base = full_report()
    expected = render_alert("digest", deadline(), AS_OF, [base])
    for outcome in ("empty", "rejected", "failed", "timeout"):
        message = render_alert(
            "digest", deadline(), AS_OF, [_with_summary(base, "ignored line", outcome)]
        )
        assert (message.title, message.text, message.html) == (
            expected.title,
            expected.text,
            expected.html,
        )


def test_empty_summary_shows_no_line():
    from app.alerts.schemas import CardSummary

    base = full_report()
    expected = render_alert("digest", deadline(), AS_OF, [base])
    for summary in (None, CardSummary(None, ()), CardSummary("", ())):
        message = render_alert("digest", deadline(), AS_OF, [replace(base, summary=summary)])
        assert message.text == expected.text and message.html == expected.html
