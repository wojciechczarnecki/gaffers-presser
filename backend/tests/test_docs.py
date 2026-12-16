import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKLOG = ROOT / "docs" / "BACKLOG.md"
REPORT = ROOT / "docs" / "reports" / "twscrape-list-replies-2026-10.md"
LATENCY_REPORT = ROOT / "docs" / "reports" / "tweet-source-latency-2026-09.md"
RETRIEVAL_REPORT = ROOT / "docs" / "reports" / "retrieval-eval-v2.md"


def _rows() -> list[str]:
    return [line for line in BACKLOG.read_text(encoding="utf-8").splitlines() if line[:1] == "|"]


def test_backlog_has_reranking_and_ann_entries():
    rows = _rows()
    reranking = [row for row in rows if "rerank" in row.lower()]
    ann = [row for row in rows if "HNSW" in row]
    assert len(reranking) == 1 and " P3 " in reranking[0]
    assert "a later retrieval evaluation" in reranking[0]
    assert len(ann) == 1 and " P3 " in ann[0]
    for row in (*reranking, *ann):
        assert row.rstrip().rstrip("|").rsplit("|", 1)[-1].strip(), "an entry needs a trigger"


def test_backlog_18_closed_and_corroboration_entries_kept():
    rows = _rows()
    assert not [row for row in rows if "query-embedding timeout" in row.lower()]
    assert not [row for row in rows if row.startswith("| 18 |")]
    for number, priority in (("19", "P2"), ("20", "P3")):
        (row,) = [row for row in rows if row.startswith(f"| {number} |")]
        assert f" {priority} " in row
        assert row.rstrip().rstrip("|").rsplit("|", 1)[-1].strip(), "an entry needs a trigger"


def test_backlog_has_delivery_webhooks_entry():
    (row,) = [row for row in _rows() if "webhook" in row.lower()]
    assert " P3 " in row
    assert row.rstrip().rstrip("|").rsplit("|", 1)[-1].strip(), "an entry needs a trigger"


def test_backlog_11_closed_and_off_list_entries_added():
    rows = _rows()
    assert not [row for row in rows if row.startswith("| 11 |")]
    (membership,) = [row for row in rows if "List membership in the `twitterapi_io`" in row]
    (quoted_text,) = [row for row in rows if "quoted post's text" in row]
    assert " P3 " in membership and " P2 " in quoted_text
    for row in (membership, quoted_text):
        assert row.rstrip().rstrip("|").rsplit("|", 1)[-1].strip(), "an entry needs a trigger"


def test_list_replies_report_exists_and_is_linked():
    report = REPORT.read_text(encoding="utf-8")
    for needle in ("2104662407054266709", "2104663688330486065", "FPL_TomHadley", "Teamnewsandtix"):
        assert needle in report
    assert "When to revisit" in report
    assert "twscrape-list-replies-2026-10.md" in LATENCY_REPORT.read_text(encoding="utf-8")


def test_decisions_and_deployment_cover_list_membership():
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    (row,) = [line for line in decisions.splitlines() if "`list_membership`" in line]
    assert "counts as the account of the quoted post" in row
    deployment = (ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
    assert "`0010`" in deployment
    assert "app.tweets members" in deployment


def test_backlog_has_deadline_day_slot_entry():
    (row,) = [row for row in _rows() if "deadline day" in row.lower()]
    assert " P2 " in row
    assert row.rstrip().rstrip("|").rsplit("|", 1)[-1].strip(), "an entry needs a trigger"


def test_decisions_cover_alert_slots():
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    (row,) = [
        line for line in decisions.splitlines() if "ALERT_SLOTS`" in line and "D-1@20:00" in line
    ]
    assert "2026-10-02" in row and "supersedes" in row.lower()


def test_backlog_32_and_35_closed_by_the_comparison_and_writer_13():
    assert not [row for row in _rows() if row.startswith(("| 32 |", "| 35 |"))]
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    (row,) = [line for line in decisions.splitlines() if "Writer prompt version 13" in line]
    for needle in ("team + owner", "BACKLOG #35", "gpt-6-sol"):
        assert needle in row, needle


def test_backlog_has_match_events_source_item():
    (row,) = [row for row in _rows() if row.startswith("| 34 | P3 |")]
    for needle in ("match-events", "VAR", "the owner misses timeline stories in the presser"):
        assert needle in row, needle


def test_decisions_cover_match_stories():
    text = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    for needle in ("Z boiska", "Chipy", "2500", "key moment", "team_name", "version 3"):
        assert needle in text, needle


def test_decisions_cover_gameweek_rank_and_overall():
    text = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    for needle in ("GW rank", "Overall", "10k"):
        assert needle in text, needle


def test_deployment_lists_migration_0012():
    text = (ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
    assert "0012" in text and "gameweek_rank" in text


def test_decisions_cover_full_match_stats():
    text = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    needles = (
        "live_stats",
        "player_fixture_stat",
        "decisive",
        "bonus_missed_by_one",
        "hat_trick",
        "keeper_wall",
        "0.70",
        "0.15",
        "ICT",
        "version 4",
        "points_modification",
        "routine stats (minutes, goals conceded)",
        "this amends the 2026-10-11 key-moment row",
        "this supersedes the fact sheet version 3, writer prompt version 5, judge prompt version 4"
        " and set v3 parts of the 2026-10-11 rows",
    )
    for needle in needles:
        assert needle in text, needle


def test_deployment_lists_migration_0013():
    text = (ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
    for needle in ("0013", "live_stats", "player_fixture_stat", "backfill"):
        assert needle in text, needle


def test_deployment_lists_migration_0014():
    text = (ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
    for needle in ("0014", "for_next_pl_match", "nullable"):
        assert needle in text, needle


def test_evaluation_md_describes_the_retrieval_procedure():
    text = (ROOT / "docs" / "EVALUATION.md").read_text(encoding="utf-8")
    for needle in (
        "build-player-slice",
        "export-judge-inputs",
        "estimate",
        "import-judge",
        "agreement",
        "review",
        "evaluate",
        "compare",
        "session_judge.sh",
        "per query",
        "scratch database",
    ):
        assert needle in text, needle


def test_backlog_window_row_and_017_018_renumbering():
    rows = _rows()
    for number in ("43", "44", "45", "48"):
        assert not [row for row in rows if row.startswith(f"| {number} |")], number
    assert not [row for row in rows if row.startswith("| 53 |")]
    assert not [row for row in rows if "last match" in row and "window_floor" in row]
    (docstrings,) = [row for row in rows if row.startswith("| 50 |")]
    assert "alerts/config.py:55" not in docstrings
    assert not [row for row in rows if row.startswith("| 46 |")]
    (row,) = [row for row in rows if row.startswith("| 49 |")]
    assert "specs 016–018" in row
    roadmap = (ROOT / "docs" / "ROADMAP.md").read_text(encoding="utf-8")
    assert "018-extraction-evaluation-v2/SPEC.md" in roadmap and "planned as 017" not in roadmap


def test_decisions_cover_retrieval_set_v2_and_results_header():
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    (v2,) = [line for line in decisions.splitlines() if "Retrieval evaluation set v2" in line]
    for needle in ("player", "free", "session judge", "supersedes"):
        assert needle in v2, needle
    (header,) = [line for line in decisions.splitlines() if "eval_results.py" in line]
    for needle in (
        "run header",
        "atomic",
        "overwrite guard",
        "app.retrieval.evaluation",
        "summary",
    ):
        assert needle in header, needle


def test_retrieval_report_v2_has_every_section():
    text = RETRIEVAL_REPORT.read_text(encoding="utf-8")
    for heading in (
        "Set",
        "Labelling",
        "Relevance",
        "Tokens and spend",
        "compare",
        "Winner",
        "Misses",
        "Reranking",
        "Stale",
        "Limits",
    ):
        assert f"## {heading}" in text or f"## The {heading.lower()}" in text, heading
    for phrase in ("69", "0.05", "claude-opus-5-5", "qwen"):
        assert phrase in text, phrase


def test_adr_0009_and_decisions_row_for_the_retrieval_winner():
    adr = (ROOT / "docs" / "adr" / "0009-default-embedding-model.md").read_text(encoding="utf-8")
    for model in (
        "openai/text-embedding-3-large",
        "openai/text-embedding-3-small",
        "google/gemini-embedding-001",
        "qwen/qwen3-embedding-8b",
    ):
        assert model in adr, model
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    (row,) = [line for line in decisions.splitlines() if "adr/0009-" in line]
    for needle in ('`QUERY_VARIANT = "names"`', '`SEARCH_MODE = "hybrid"`', "`SEARCH_LIMIT = 20`"):
        assert needle in row, needle


def test_adr_0010_weighs_alternatives_a_c_d():
    adr = (ROOT / "docs" / "adr" / "0010-extraction-match-check-and-default-model.md").read_text(
        encoding="utf-8"
    )
    for needle in ("**A:", "**B", "**C:", "**D:", "fail-open", "kept_at_read", "no model passes"):
        assert needle.lower() in adr.lower(), needle


def test_decisions_supersede_the_previous_deadline_window():
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    (row,) = [line for line in decisions.splitlines() if "previous_gameweek_end" in line]
    for needle in ("window_floor", "last match", "supersedes"):
        assert needle in row, needle


def test_readme_results_free_slice_row_and_roadmap():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "## Results" in readme
    results = readme.split("## Results", 1)[1].split("\n## ", 1)[0]
    for report in (
        "tweet-source-latency-2026-09.md",
        "extraction-eval-v3.md",
        "retrieval-eval-v2.md",
        "corroboration-eval-v2.md",
        "presser-model-comparison.md",
    ):
        assert f"docs/reports/{report}" in results, report
    (free,) = [row for row in _rows() if row.startswith("| 56 |")]
    assert " P3 " in free and "`free` slice" in free
    trigger = free.rstrip().rstrip("|").rsplit("|", 1)[-1].strip()
    assert trigger == "building the Q&A agent (after a chat channel exists)"
    roadmap = (ROOT / "docs" / "ROADMAP.md").read_text(encoding="utf-8")
    (qa,) = [line for line in roadmap.splitlines() if "Q&A agent with cited sources" in line]
    assert "#56" in qa
    item = roadmap.split("- [x] Retrieval evaluation report on the GW6 window", 1)[1]
    item = item.split("\n- [", 1)[0]
    assert "reports/retrieval-eval-v2.md" in item and "adr/0009-" in item
    evaluation = (ROOT / "docs" / "EVALUATION.md").read_text(encoding="utf-8")
    assert "2026-10-10T10:00" in evaluation and "2026-10-10T18:30" not in evaluation
    assert "not judged until the Q&A agent" in evaluation


def test_extraction_report_v2_has_every_section():
    report = (ROOT / "docs" / "reports" / "extraction-eval-v2.md").read_text(encoding="utf-8")
    for heading in (
        "## Set composition",
        "## Dev iterations",
        "## Test results",
        "## The 60 h filter alone",
        "## Choice",
        "## Total spend",
        "## Threats to validity",
        "## Re-extraction",
    ):
        assert heading in report, heading
    for needle in ("60 h", "claude-haiku-4.5", "total spend"):
        assert needle in report.lower() or needle in report, needle


def test_decisions_cover_match_check_and_set_v2():
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    rows = decisions.splitlines()
    (check,) = [line for line in rows if "for_next_pl_match" in line and "adr/0010-" in line]
    for needle in ("match check", "read time", "60 h"):
        assert needle in check, needle
    (open_,) = [line for line in rows if "fail-open" in line and "match check" in line]
    assert "null" in open_
    (set_v2,) = [line for line in rows if "Extraction evaluation set v2" in line]
    for needle in ("session", "other_match_lineup", "reviews only"):
        assert needle in set_v2, needle
    (default,) = [line for line in rows if "adr/0010-" in line and "no model passes" in line]
    assert "openai/gpt-6-luna" in default and "google/gemini-3.1-flash-lite" in default


def test_roadmap_018_ticked():
    roadmap = (ROOT / "docs" / "ROADMAP.md").read_text(encoding="utf-8")
    items = ["- [" + block for block in re.split(r"(?m)^- \[", roadmap)[1:]]
    (done,) = [line for line in items if "018-extraction-evaluation-v2/SPEC.md" in line]
    assert done.startswith("- [x]")
    assert "extraction-eval-v2.md" in roadmap and "adr/0010-" in roadmap


def test_roadmap_019_ticked():
    roadmap = (ROOT / "docs" / "ROADMAP.md").read_text(encoding="utf-8")
    items = ["- [" + block for block in re.split(r"(?m)^- \[", roadmap)[1:]]
    (done,) = [line for line in items if "019-corroboration-evaluation-v2/SPEC.md" in line]
    assert done.startswith("- [x]")
    assert "corroboration-eval-v2.md" in done and "adr/0011-" in done


def test_backlog_23_46_54_removed():
    rows = _rows()
    for number in ("23", "46", "54"):
        assert not [row for row in rows if row.startswith(f"| {number} |")], number
    (fifty_five,) = [row for row in rows if row.startswith("| 55 |")]
    assert "#54" not in fifty_five and "match check (spec 018)" in fifty_five


def test_backlog_12_and_47_removed():
    rows = _rows()
    for number in ("12", "47"):
        assert not [row for row in rows if row.startswith(f"| {number} |")], number
    text = "\n".join(rows)
    assert "corroboration-eval-v2.md" in text


def test_decisions_cover_corroboration_set_v2_threshold_and_default():
    rows = [
        line
        for line in (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8").splitlines()
        if line.startswith("| 2026-10-30 |")
    ]
    text = "\n".join(rows).lower()
    for needle in (
        "corroboration set v2",
        "accuracy at least 0.80",
        "llm_judge_model",
        "adr/0011-",
        "corroboration-eval-v2.md",
    ):
        assert needle in text, needle


def test_evaluation_has_the_corroboration_procedure():
    text = (ROOT / "docs" / "EVALUATION.md").read_text(encoding="utf-8")
    assert "## The corroboration procedure" in text
    for needle in (
        "build-scratch",
        "build-candidates",
        "export-judge-inputs",
        "import-judge",
        "agreement",
        "presser",
        "retrieval",
        "extraction",
        "corroboration",
    ):
        assert needle in text, needle
    other = text[text.index("## Other evaluations") :]
    assert "no `--no-judge`" not in other


def test_adr_0011_names_the_judge_default():
    adr = (ROOT / "docs" / "adr" / "0011-corroboration-judge-model.md").read_text(encoding="utf-8")
    for needle in (
        "qwen/qwen3.8-flash",
        "google/gemini-3.1-flash-lite",
        "owner chose",
        "LLM_JUDGE_MODEL",
        "no model passes",
        "5 PLN",
        "docs/reports/corroboration-eval-v2.md".split("/")[-1],
    ):
        assert needle.lower() in adr.lower(), needle
    readme = (ROOT / "docs" / "adr" / "README.md").read_text(encoding="utf-8")
    assert "0011-corroboration-judge-model.md" in readme


def test_corroboration_report_v2_has_every_section():
    report = (ROOT / "docs" / "reports" / "corroboration-eval-v2.md").read_text(encoding="utf-8")
    for heading in (
        "## Summary",
        "## The set",
        "## Pre-labels and the owner's agreement",
        "## Threshold",
        "## Dev iterations",
        "## Test results",
        "## The rule and the winner",
        "## Spend",
        "## Threats to validity",
        "## Recommendations",
    ):
        assert heading in report, heading
    for needle in ("claude-opus-5-5", "claude-haiku-4.5", "PLN", "vendor overlap", "SQL-context"):
        assert needle in report, needle


def test_extraction_report_v3_has_every_section():
    report = (ROOT / "docs" / "reports" / "extraction-eval-v3.md").read_text(encoding="utf-8")
    for heading in (
        "## Set composition",
        "## Dev iterations",
        "## Test results",
        "## Corroboration regression",
        "## Total spend",
        "## Threats to validity",
        "## Re-extraction",
    ):
        assert heading in report, heading
    for needle in ("review_source", "BACKLOG #24", "Total spend"):
        assert needle in report, needle


def test_extraction_report_v4_has_every_section():
    report = (ROOT / "docs" / "reports" / "extraction-eval-v4.md").read_text(encoding="utf-8")
    for heading in (
        "## Summary",
        "## Set composition",
        "## Review",
        "## Dev iterations",
        "## Test results",
        "## The FFScout rest post",
        "## Total spend",
        "## Threats to validity",
        "## Re-extraction",
    ):
        assert heading in report, heading
    for needle in ("review_source", "2116079251476611126", "Total spend", "openai/gpt-6-luna"):
        assert needle in report, needle


def test_project_fr_1_3_lists_five_types():
    text = (ROOT / "docs" / "PROJECT.md").read_text(encoding="utf-8")
    fr = text.split("- FR-1.3", 1)[1].split("- FR-1.4", 1)[0]
    for name in ("**out**", "**doubt**", "**benched**", "**confirmed starter**", "**available**"):
        assert name in fr, name


def test_decisions_cover_available_and_absence_check():
    rows = [
        line
        for line in (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8").splitlines()
        if line.startswith("| 2026-10-30")
    ]
    assert any("`available`" in r and "supersede" in r and "FR-1.3" in r for r in rows)
    assert any("match check" in r and "`doubt`" in r for r in rows)
    assert any("Extraction set v3" in r for r in rows)


def test_evaluation_md_names_set_v4():
    text = (ROOT / "docs" / "EVALUATION.md").read_text(encoding="utf-8")
    procedure = text.split("## The extraction procedure", 1)[1].split("\n## ", 1)[0]
    for needle in (
        "evals/extraction/v4",
        "--availability-keywords",
        "other_match_absence",
        "three test runs",
    ):
        assert needle in procedure, needle


def test_decisions_cover_rests_and_blind_match_check():
    rows = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8").splitlines()
    assert any("match_check` v4" in r and "no event type" in r and "supersede" in r for r in rows)
    assert any("Extraction set v4" in r and "0.837" in r for r in rows)
    (old,) = [r for r in rows if r.startswith("| 2026-10-30") and "`match_check` v2 runs" in r]
    assert "(superseded in part by" in old.split("|")[2]


def test_roadmap_022_ticked():
    roadmap = (ROOT / "docs" / "ROADMAP.md").read_text(encoding="utf-8")
    items = ["- [" + block for block in re.split(r"(?m)^- \[", roadmap)[1:]]
    (done,) = [i for i in items if "022-extraction-rests-and-blind-match-check/SPEC.md" in i]
    assert done.startswith("- [x]")


def test_backlog_63_recalibrates_adr_0010():
    (row,) = [r for r in _rows() if r.startswith("| 63 |")]
    assert " P2 " in row and "ADR 0010" in row and "set v4" in row


def test_backlog_24_removed_and_61_added():
    rows = _rows()
    assert not [row for row in rows if row.startswith("| 24 |")]
    (new,) = [row for row in rows if row.startswith("| 61 |")]
    assert " P3 " in new and "available" in new


def test_roadmap_020_ticked():
    roadmap = (ROOT / "docs" / "ROADMAP.md").read_text(encoding="utf-8")
    items = ["- [" + block for block in re.split(r"(?m)^- \[", roadmap)[1:]]
    (done,) = [line for line in items if "020-availability-and-match-check/SPEC.md" in line]
    assert done.startswith("- [x]")
    assert "extraction-eval-v3.md" in done and "#24" in done


def test_roadmap_021_ticked():
    roadmap = (ROOT / "docs" / "ROADMAP.md").read_text(encoding="utf-8")
    items = ["- [" + block for block in re.split(r"(?m)^- \[", roadmap)[1:]]
    (done,) = [
        line for line in items if "021-alert-categories-and-corroboration-rules/SPEC.md" in line
    ]
    assert done.startswith("- [x]")


def test_decisions_cover_alert_categories_and_rules():
    lines = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8").splitlines()
    new = [line for line in lines if line.startswith("| 2026-11-01")]
    for needle in (
        "Gotowy do gry",
        "player_flag_change",
        "Wcześniej",
        "`benched`",
        "first successful extraction",
        "●●●",
    ):
        assert any(needle in row for row in new), needle
    marked = [line for line in lines if "2026-11-01, spec 021)" in line[:160]]
    for date in ("2026-09-26", "2026-09-30", "2026-10-02", "2026-10-06", "2026-10-30"):
        assert any(row.startswith(f"| {date}") for row in marked), date
    assert len([row for row in marked if row.startswith("| 2026-09-30")]) == 2
    assert len([row for row in marked if row.startswith("| 2026-10-02")]) == 2
    assert len([row for row in marked if row.startswith("| 2026-10-30")]) == 2
    assert len(marked) == 8


def test_backlog_58_and_59_carry_the_021_notes():
    rows = _rows()
    (fifty_eight,) = [row for row in rows if row.startswith("| 58 |")]
    (fifty_nine,) = [row for row in rows if row.startswith("| 59 |")]
    assert "contradicts" in fifty_eight and "only" in fifty_eight and "spec 021" in fifty_eight
    assert "SalomonYaniv" in fifty_nine


def test_project_fr_2_2_names_the_reversal_definition():
    text = (ROOT / "docs" / "PROJECT.md").read_text(encoding="utf-8")
    fr = text.split("FR-2.2", 1)[1].split("FR-2.3", 1)[0]
    assert "newest older" in fr and "FPL flag" in fr


def test_alert_summary_report_adr_and_docs():
    report = (ROOT / "docs" / "reports" / "alert-summary-eval-v1.md").read_text(encoding="utf-8")
    for heading in ("## Summary", "## The set", "## Results", "## The judge", "## Spend"):
        assert heading in report, heading
    assert "Owner review: not done" in report
    assert "claude-opus-5-5 (Claude Code session)" in report and "Vendor overlap" in report
    adr = (ROOT / "docs" / "adr" / "0012-alert-summary-model.md").read_text(encoding="utf-8")
    assert "openai/gpt-6-sol" in adr and "ALERT_SUMMARY_MODEL" in adr
    assert "0012-alert-summary-model.md" in (ROOT / "docs" / "adr" / "README.md").read_text(
        encoding="utf-8"
    )
    for name in ("DECISIONS.md", "PROJECT.md", "DEVELOPMENT.md", "DEPLOYMENT.md"):
        assert "ALERT_SUMMARY_MODEL" in (ROOT / "docs" / name).read_text(encoding="utf-8"), name
    evaluation = (ROOT / "docs" / "EVALUATION.md").read_text(encoding="utf-8")
    assert "The alert summary procedure" in evaluation and "alert_summary" in evaluation
    from app.alerts.summary.config import DEFAULT_ALERT_SUMMARY_MODEL

    assert DEFAULT_ALERT_SUMMARY_MODEL in adr and DEFAULT_ALERT_SUMMARY_MODEL in report


def test_deployment_lists_migration_0015():
    text = (ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
    for needle in ("0015", "alert_summary", "before the worker starts"):
        assert needle in text, needle


def test_roadmap_023_ticked():
    roadmap = (ROOT / "docs" / "ROADMAP.md").read_text(encoding="utf-8")
    items = ["- [" + block for block in re.split(r"(?m)^- \[", roadmap)[1:]]
    (done,) = [i for i in items if "023-alert-player-summary/SPEC.md" in i]
    assert done.startswith("- [x]")
    assert "alert-summary-eval-v1.md" in done and "#68" in done


def test_backlog_68_is_the_summary_reuse_item():
    (row,) = [r for r in _rows() if r.startswith("| 68 |")]
    assert " P3 " in row and "stored summary" in row and "slot alerts run late" in row


def test_settlement_is_documented():
    docs = ROOT / "docs"
    deployment = (docs / "DEPLOYMENT.md").read_text(encoding="utf-8")
    for needle in ("0016", "alert_card", "before the worker starts", "backfill-cards"):
        assert needle in deployment, needle
    development = (docs / "DEVELOPMENT.md").read_text(encoding="utf-8")
    for needle in ("app.alerts settle", "backfill-cards", "--details", "Wilson", "naive"):
        assert needle in development, needle
    decisions = (docs / "DECISIONS.md").read_text(encoding="utf-8")
    (row,) = [line for line in decisions.splitlines() if "spec 024" in line]
    for needle in ("last word", "20 scored claims", "regular starter", "alert_card", "`0016`"):
        assert needle in row, needle
    roadmap = (docs / "ROADMAP.md").read_text(encoding="utf-8")
    items = ["- [" + block for block in re.split(r"(?m)^- \[", roadmap)[1:]]
    (done,) = [i for i in items if "024-leak-settlement-report/SPEC.md" in i]
    assert done.startswith("- [x]")
    (part_two,) = [i for i in items if i.startswith("- [ ] Settlement, part 2")]
    assert "Langfuse" in part_two
