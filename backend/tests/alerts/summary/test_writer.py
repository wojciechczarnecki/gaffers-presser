from app.alerts.summary.card import SummaryInput, SummaryPost
from app.alerts.summary.writer import (
    PROMPT_VERSION,
    SUMMARY_PROMPT,
    SummaryDraft,
    build_summary_writer,
    human_message,
)
from app.llm.pricing import Price
from app.llm.structured import StructuredCaller
from tests.extraction.fakes import FakeChatModel
from tests.retrieval.helpers import FixedClock

PRICES = {"fake/model": Price(input_per_million=1.0, output_per_million=2.0, checked="x")}


def item() -> SummaryInput:
    return SummaryInput(
        "Saka",
        "Arsenal",
        "🔴 Nie zagra",
        "out",
        (SummaryPost("anchor", "reporter", "2026-10-04 14:30", "Saka is out for two weeks"),),
        None,
    )


def _writer(*responses):
    fake = FakeChatModel(responses=list(responses), response_model="fake/model")
    caller = StructuredCaller(fake, "fake/model", PRICES, FixedClock(), attempts=1)
    return build_summary_writer(caller), fake


def test_prompt_has_a_version_and_the_input_holds_the_glossary():
    assert SUMMARY_PROMPT.version >= 1
    assert PROMPT_VERSION == f"alert_summary@{SUMMARY_PROMPT.version}"
    message = human_message(item())
    assert "# Glossary" in message and "hamstring" in message
    assert "Saka is out for two weeks" in message


def test_the_writer_returns_the_parsed_line_with_usage():
    writer, fake = _writer(SummaryDraft(line="  Saka wypada na dwa tygodnie.  "))
    reply = writer.run(item())
    assert reply.parsed.line == "Saka wypada na dwa tygodnie."
    assert reply.usage.input_tokens == 10
    system, human = fake.received_messages[0]
    assert system.content == SUMMARY_PROMPT.text
    assert "# Card" in human.content


def test_an_empty_line_is_allowed():
    writer, _ = _writer(SummaryDraft(line=""))
    assert writer.run(item()).parsed.line == ""
