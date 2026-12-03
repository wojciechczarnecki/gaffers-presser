from datetime import UTC, datetime

import pytest

from app.llm.pricing import load_prices
from app.llm.structured import StructuredCaller
from app.presser.evaluation.cases import PresserCase
from app.presser.evaluation.judge import (
    JudgedClaim,
    JudgeInput,
    JudgeVerdict,
    PresserJudge,
    build_presser_judge,
    render_input,
)
from app.presser.evaluation.runner import (
    EvaluationError,
    default_result_path,
    run_evaluation,
)
from app.presser.facts.schema import KeyMoment, empty_sections
from app.presser.writer import PresserDraft, PreviousPresser, Writer, build_writer
from tests.delivery.fakes import FixedClock
from tests.extraction.fakes import FakeChatModel
from tests.presser.evaluation.factories import case, sheet, valid_set

NOW = datetime(2026, 10, 9, tzinfo=UTC)
WRITER_MODEL = "openai/gpt-6-luna"
JUDGE_MODEL = "openai/gpt-6.1-sol"


def writer_for(*responses) -> tuple[Writer, FakeChatModel]:
    fake = FakeChatModel(responses=list(responses))
    return build_writer(StructuredCaller(fake, WRITER_MODEL, load_prices(), FixedClock())), fake


def judge_for(*responses) -> tuple[PresserJudge, FakeChatModel]:
    fake = FakeChatModel(responses=list(responses))
    return (
        build_presser_judge(StructuredCaller(fake, JUDGE_MODEL, load_prices(), FixedClock())),
        fake,
    )


def claims(*labels: str) -> JudgeVerdict:
    return JudgeVerdict(
        claims=[JudgedClaim(claim=f"claim {n}", label=label) for n, label in enumerate(labels)]
    )


def run(cases, writer, judge, split="dev"):
    return run_evaluation(cases, writer, judge, split, WRITER_MODEL, JUDGE_MODEL, NOW)


ONE = [case("c1", "dev")]


def test_faithfulness_is_supported_over_all_claims():
    writer, _ = writer_for(PresserDraft(text="Tekst"))
    judge, _ = judge_for(claims("supported", "supported", "unsupported"))
    result = run(ONE, writer, judge)
    (record,) = result["pressers"]
    assert record["faithfulness"] == pytest.approx(2 / 3)
    assert [c["label"] for c in record["claims"]] == ["supported", "supported", "unsupported"]
    assert all(c["owner_label"] is None for c in record["claims"])
    assert record["style"] is None
    assert result["totals"]["faithfulness"] == pytest.approx(2 / 3)
    assert result["split"] == "dev" and result["model"] == WRITER_MODEL
    assert result["judge_model"] == JUDGE_MODEL
    assert result["prompt_version"].startswith("presser_writer@")
    assert result["judge_prompt_version"].startswith("presser_judge@")


def test_no_claims_leaves_the_presser_unjudged():
    writer, _ = writer_for(PresserDraft(text="Tekst"))
    judge, _ = judge_for(claims())
    result = run(ONE, writer, judge)
    record = result["pressers"][0]
    assert record["text"] == "Tekst" and record["claims"] == []
    assert record["faithfulness"] is None
    assert result["totals"]["faithfulness"] is None


@pytest.mark.parametrize(("length", "within"), [(2500, True), (2501, False)])
def test_length_flag_at_the_limit(length, within):
    writer, _ = writer_for(PresserDraft(text="x" * length))
    judge, _ = judge_for(claims("supported"))
    result = run(ONE, writer, judge)
    record = result["pressers"][0]
    assert (record["length"], record["within_limit"]) == (length, within)
    assert result["totals"]["within_limit_share"] == (1.0 if within else 0.0)


def test_usage_cost_and_latency_recorded():
    writer, _ = writer_for(PresserDraft(text="Tekst"))
    judge, _ = judge_for(claims("supported"))
    record = run(ONE, writer, judge)["pressers"][0]
    assert (record["input_tokens"], record["output_tokens"]) == (10, 5)
    assert record["cost_usd"] > 0 and record["judge_cost_usd"] > 0
    assert record["latency_seconds"] >= 0


def test_writer_error_skips_the_judge():
    writer, _ = writer_for(ValueError("a"), ValueError("b"), ValueError("c"))
    judge, judge_model = judge_for(claims("supported"))
    result = run(ONE, writer, judge)
    record = result["pressers"][0]
    assert record["error_class"] == "ValueError"
    assert record["text"] is None and record["faithfulness"] is None
    assert judge_model.received_messages == []
    assert result["totals"]["errored"] == 1
    assert result["totals"]["faithfulness"] is None


def test_judge_error_keeps_the_text_and_leaves_faithfulness_null():
    writer, _ = writer_for(PresserDraft(text="Tekst"))
    judge, _ = judge_for(ValueError("a"), ValueError("b"), ValueError("c"))
    record = run(ONE, writer, judge)["pressers"][0]
    assert record["text"] == "Tekst"
    assert record["error_class"] == "ValueError"
    assert record["faithfulness"] is None and record["claims"] == []


def test_only_the_requested_split_runs():
    cases = valid_set()
    in_dev = [c for c in cases if c.split == "dev"]
    writer, fake = writer_for(*[PresserDraft(text="t")] * len(in_dev))
    judge, _ = judge_for(*[claims("supported")] * len(in_dev))
    result = run(cases, writer, judge, "dev")
    assert [p["case_id"] for p in result["pressers"]] == [c.id for c in in_dev]
    assert len(fake.received_messages) == len(in_dev)


def test_an_empty_split_is_an_error():
    writer, _ = writer_for()
    judge, _ = judge_for()
    with pytest.raises(EvaluationError):
        run([case("c1", "test")], writer, judge, "dev")


def test_judge_input_holds_sheet_previous_and_presser():
    judge, fake = judge_for(claims("supported"))
    item = JudgeInput(case("c").facts, [PreviousPresser(3, "Poprzedni tekst")], "Sprawdzany tekst")
    judge.run(item)
    human = fake.received_messages[0][1].content
    assert item.facts.model_dump_json(indent=1) in human
    assert "GW3:\nPoprzedni tekst" in human
    assert human.endswith("Sprawdzany tekst")
    assert render_input(JudgeInput(item.facts, [], "t")).count("none") == 1


def test_default_result_path_replaces_the_slash():
    assert default_result_path("test", "openai/gpt-6-luna").name == "test-openai-gpt-6-luna.json"


def test_recorded_rank_verdict_counted():
    facts = sheet().model_copy(deep=True)
    facts.overall = facts.overall.model_validate(
        {
            "rows": [
                {
                    "manager": "Bartas",
                    "overall_rank": 1_234_567,
                    "previous_overall_rank": 2_000_000,
                    "movement": 765_433,
                    "rank_ratio": 1.6,
                    "rank_change_percent": 38,
                    "entered": [],
                    "left": [],
                    "notable": True,
                }
            ],
            "biggest_climbers": ["Bartas"],
            "biggest_fallers": [],
        }
    )
    facts.empty_sections = empty_sections(facts)
    item = PresserCase(id="rank", split="dev", source="real", tags=[], facts=facts, previous=[])
    writer, _ = writer_for(
        PresserDraft(text="Bartas w top 1,2 mln overall, Kuba wszedł do top 10k")
    )
    recorded = JudgeVerdict(
        claims=[
            JudgedClaim(claim="Bartas w top 1,2 mln overall", label="supported"),
            JudgedClaim(claim="Kuba wszedł do top 10k", label="unsupported"),
        ]
    )
    judge, fake = judge_for(recorded)
    result = run([item], writer, judge)
    (record,) = result["pressers"]
    assert [c["label"] for c in record["claims"]] == ["supported", "unsupported"]
    assert record["faithfulness"] == 0.5
    assert '"overall_rank": 1234567' in fake.received_messages[0][1].content


def test_recorded_swing_and_streak_verdicts_counted():
    facts = sheet().model_copy(deep=True)
    facts.table = facts.table.model_validate(
        facts.table.model_dump()
        | {
            "rivalry_swaps": [
                {
                    "ahead": "Kuba",
                    "behind": "Bartas",
                    "ahead_previous_rank": 2,
                    "ahead_rank": 1,
                    "behind_previous_rank": 1,
                    "behind_rank": 2,
                    "gap": 3,
                    "neighbour_gameweeks": 3,
                }
            ]
        }
    )
    facts.key_moments = [
        KeyMoment(
            pair="winner",
            ahead="Bartas",
            behind="Kuba",
            margin=10,
            kind="player",
            players=["Haulman"],
            club="Klub Testowy",
            ahead_points=14,
            behind_points=0,
            swing=14,
        )
    ]
    facts.empty_sections = empty_sections(facts)
    item = PresserCase(id="swing", split="dev", source="real", tags=[], facts=facts, previous=[])
    writer, _ = writer_for(
        PresserDraft(text="Haulman dał Bartasowi 12 pkt różnicy, sąsiedzi od 5 kolejek")
    )
    recorded = JudgeVerdict(
        claims=[
            JudgedClaim(claim="Haulman's swing was 12", label="unsupported"),
            JudgedClaim(claim="neighbours for 5 gameweeks", label="unsupported"),
        ]
    )
    judge, fake = judge_for(recorded)
    result = run([item], writer, judge)
    (record,) = result["pressers"]
    assert [c["label"] for c in record["claims"]] == ["unsupported", "unsupported"]
    assert record["faithfulness"] == 0.0
    sent = fake.received_messages[0][1].content
    assert '"swing": 14' in sent and '"neighbour_gameweeks": 3' in sent


def test_recorded_decisive_stat_and_bps_verdicts_counted():
    facts = sheet().model_copy(deep=True)
    facts.key_moments = [
        KeyMoment(
            pair="winner",
            ahead="Bartas",
            behind="Kuba",
            margin=1,
            kind="player",
            players=["Booked"],
            club="Klub Testowy",
            ahead_points=0,
            behind_points=2,
            swing=-2,
            ahead_multiplier=0,
            behind_multiplier=2,
            breakdown=[
                {
                    "identifier": "minutes",
                    "value": 90,
                    "points": 2,
                    "swing": -4,
                    "decisive": False,
                },
                {
                    "identifier": "yellow_cards",
                    "value": 1,
                    "points": -1,
                    "swing": 2,
                    "decisive": True,
                },
            ],
        ),
        KeyMoment(
            pair="winner",
            ahead="Bartas",
            behind="Kuba",
            margin=1,
            kind="bonus_missed_by_one",
            players=["Near"],
            club="Klub Testowy",
            ahead_points=0,
            behind_points=1,
            swing=1,
            ahead_multiplier=0,
            behind_multiplier=1,
            missed_bonus=1,
        ),
    ]
    facts.empty_sections = empty_sections(facts)
    item = PresserCase(id="decisive", split="dev", source="real", tags=[], facts=facts, previous=[])
    writer, _ = writer_for(
        PresserDraft(text="Bonus Booked przesądził o wszystkim, a Hat-trickowi zabrakło 1 BPS")
    )
    recorded = JudgeVerdict(
        claims=[
            JudgedClaim(claim="Booked's bonus decided it", label="unsupported"),
            JudgedClaim(claim="a third player missed a bonus by one BPS", label="unsupported"),
        ]
    )
    judge, fake = judge_for(recorded)
    result = run([item], writer, judge)
    (record,) = result["pressers"]
    assert [c["label"] for c in record["claims"]] == ["unsupported", "unsupported"]
    assert record["faithfulness"] == 0.0
    sent = fake.received_messages[0][1].content
    assert '"decisive": true' in sent and "bonus_missed_by_one" in sent


def test_recorded_threshold_rounding_and_invented_streak_verdicts_counted():
    facts = sheet().model_copy(deep=True)
    facts.overall = facts.overall.model_validate(
        {
            "rows": [
                {
                    "manager": "Bartas",
                    "overall_rank": 1_010_000,
                    "previous_overall_rank": 950_000,
                    "movement": -60_000,
                    "rank_ratio": 1.1,
                    "rank_change_percent": 6,
                    "entered": [],
                    "left": [1_000_000],
                    "notable": True,
                }
            ],
            "biggest_climbers": [],
            "biggest_fallers": ["Bartas"],
        }
    )
    facts.empty_sections = empty_sections(facts)
    item = PresserCase(id="round", split="dev", source="real", tags=[], facts=facts, previous=[])
    writer, _ = writer_for(
        PresserDraft(text="Bartas wypadł z top 1M i ma 1,0M. Kuba wtopa drugi raz z rzędu")
    )
    recorded = JudgeVerdict(
        claims=[
            JudgedClaim(claim="Bartas wypadł z top 1M", label="supported"),
            JudgedClaim(claim="Bartas ma 1,0M", label="unsupported"),
            JudgedClaim(claim="Kuba wtopa drugi raz z rzędu", label="unsupported"),
        ]
    )
    judge, fake = judge_for(recorded)
    result = run([item], writer, judge)
    (record,) = result["pressers"]
    assert [c["label"] for c in record["claims"]] == ["supported", "unsupported", "unsupported"]
    assert record["faithfulness"] == 1 / 3
    sent = fake.received_messages[0][1].content
    assert '"overall_rank": 1010000' in sent and '"nth_of_season": 1' in sent


def test_recorded_manager_count_and_personal_record_verdicts_counted():
    facts = sheet().model_copy(deep=True)
    facts.season_facts = facts.season_facts.model_validate(
        facts.season_facts.model_dump()
        | {
            "worst_gameweek": [
                {"manager": "Bartas", "gameweek": 2, "gameweek_rank": 9_800_000, "net_points": 30}
            ],
            "personal_worsts": [
                {"manager": "Kuba", "gameweek_rank": 9_300_000, "ranked_gameweeks": 3}
            ],
        }
    )
    item = PresserCase(id="count", split="dev", source="real", tags=[], facts=facts, previous=[])
    writer, _ = writer_for(
        PresserDraft(
            text="Haaland dał 12 trzem kapitanom. Kuba ma najgorszy GW rank sezonu w lidze"
        )
    )
    recorded = JudgeVerdict(
        claims=[
            JudgedClaim(claim="Haaland dał 12 trzem kapitanom", label="unsupported"),
            JudgedClaim(claim="Kuba: najgorszy GW rank sezonu w lidze", label="unsupported"),
        ]
    )
    judge, fake = judge_for(recorded)
    result = run([item], writer, judge)
    (record,) = result["pressers"]
    assert [c["label"] for c in record["claims"]] == ["unsupported", "unsupported"]
    assert record["faithfulness"] == 0.0
    sent = fake.received_messages[0][1].content
    assert '"personal_worsts"' in sent and '"gameweek_rank": 9800000' in sent
