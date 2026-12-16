# PLAN 024 — Leak settlement report

## Owner summary

- **Approach:** Every alert card (player, category, grade, anchor post) is stored in a new table
  `alert_card` in the same transaction as the alert. `python -m app.alerts backfill-cards` fills it
  once from the e-mails already sent. `python -m app.alerts settle` then compares the accounts'
  last claims and the alerts' last cards with each player's first match after the deadline, and
  prints the accuracy, the naive rule and the misses. It is computed on demand in a read-only
  transaction, with no LLM call.
- **Main risks:** the worker must not run the new code before migration `0016`, because it would
  send an alert and then fail to record it; the e-mail parser misses cards that carry the summary
  line added on 2026-12-11, which step 1 fixes; a post naming a player is found by his surname, so
  the "to check" group can hold posts about a namesake.
- **A reading of the SPEC to know about:** when a double gameweek leaves it unknown whether a player
  started the first match, he still has minutes in it, so an `out` claim or card is counted as wrong;
  only the other types are unsettled (AC2 speaks of the start, AC7 judges `out` by minutes). No
  gameweek settled so far is affected unless it is a double one.
- **New dependency:** no
- **Data migration:** yes — migration `0016` adds the table `alert_card`, and the backfill command
  fills it from `delivery_log`; existing rows do not change. Accepted in SPEC → "Owner decisions"
  (2026-12-15); the owner runs both on the Compose database.
- **Manual scenarios for the owner:** 2 — migrate and backfill the Compose database, then check 5
  wrong cards and 5 missed players against the real line-ups.

## Approach

Read for this plan:

- `specs/024-leak-settlement-report/SPEC.md`, `docs/CONVENTIONS.md`, `.claude/workflow.json` —
  read in full.
- `docs/DECISIONS.md` — searched for "alert window", "quoted post", "categories", "read time",
  "ground truth", "settle"; the search gave the rows of 2026-10-06, 2026-10-07, 2026-10-22,
  2026-10-24, 2026-10-30 and 2026-11-01, read in their opening part.
- `docs/ROADMAP.md` — searched for "Stage 4"; read that section.
- `docs/PROJECT.md` — searched for "FR-4", "FR-0.4"; nothing there needs a change.
- `docs/DEVELOPMENT.md` — read "Alerts". `docs/DEPLOYMENT.md` — searched for "0014", "0015",
  "0009"; read the alerts step. `docs/EVALUATION.md` and
  `docs/reports/alert-summary-eval-v1.md` — searched for "category_labels", "alert_summary/v1".
- Code read in full: `app/alerts/` (`service.py`, `breaking.py`, `store.py`, `models.py`,
  `schemas.py`, `render.py`, `players.py`, `config.py`, `schedule.py`, `cli.py`,
  `evaluation/building.py`), `app/content/alert_email.toml`, `app/corroboration/` (`rules.py`,
  `sources.py`, `schemas.py`), `app/extraction/` (`store.py`, `lineups.py`, `linking.py`),
  `app/fpl/` (`results.py`, `calendar.py`, `deadlines.py`, `models/`), `app/tweets/classes.py`.
- Tests read for patterns: `tests/conftest.py`, `tests/alerts/helpers.py`, `test_store.py`,
  `evaluation/test_building.py`, `tests/corroboration/helpers.py`,
  `tests/test_module_boundaries.py`, parts of `tests/db/test_migrations.py`, `tests/test_docs.py`.
- Git history of `alert_email.toml` and `render.py` (5 template versions since 2026-10-07), and the
  recorded payloads `tests/fpl/payloads/event-{1,2,3}-live.json.gz`: every player has an `explain`
  entry per fixture with a `minutes` stat, also with 0 minutes.

### Where the code lives

`app/alerts/settlement/`, a package beside `app/alerts/evaluation/`, with commands in
`app/alerts/cli.py`. A top-level `app/settlement` was considered and rejected: part 2 shows the
accuracy inside alerts, so `alerts` would import `settlement` while `settlement` imports `alerts`,
a cycle that `tests/test_module_boundaries.py` forbids. No new module edge is needed.

| File | Content |
|---|---|
| `app/alerts/cards.py` | `ParsedSource`, `ParsedCard`, `parse_cards`, `load_layouts` (moved from `evaluation/building.py`) |
| `app/content/alert_card_layouts.toml` | labels → event types, layout markers, grade markers → levels |
| `app/alerts/backfill.py` | the card backfill |
| `app/alerts/settlement/matches.py` | settled gameweeks, the matches of each player, the start rule |
| `app/alerts/settlement/scoring.py` | verdicts, the naive rule, the Wilson interval, score totals |
| `app/alerts/settlement/claims.py` | the alert window of a past deadline, the last claim per account |
| `app/alerts/settlement/cards.py` | the last card per player, cards not stored |
| `app/alerts/settlement/misses.py` | the players checked, the three outcomes, the three groups |
| `app/alerts/settlement/report.py` | `build_report` (data) and `format_report` (lines of text) |

### The card text parser (shared)

`parse_cards` moves to `app/alerts/cards.py`, because the Docker image has no `evals/` directory and
a production command must not read from it. `evals/alert_summary/v1/category_labels.toml` and
`layout.toml` are merged into `app/content/alert_card_layouts.toml` and deleted; `building.py`
imports the parser and the labels.

The SPEC says the parser reads every layout since 2026-10-07. It does not read the newest one:
since 2026-12-11 a summary line can stand between the player line and the grade line, and the
parser expects the grade right after the player. The fix: line `i` is a card head when it matches
the player pattern and the grade marker starts line `i+1`, or line `i+1` is not blank and the grade
marker starts line `i+2`. The scan goes top down and skips a parsed block, so a summary that itself
contains " — " is never taken for a player. `ParsedCard` gains `grade: GradeLevel`.

### Storing cards

`alert_card`: primary key (`alert_id`, `player_season`, `player_fpl_id`); `event_type` text;
`grade` text (`high` | `medium` | `low`); `anchor_x_id` bigint → `tweet.x_id`; foreign keys to
`alert` and `player` as in `alert_post`; all columns not null.

`store.py` gains `IncludedCard(player_season, player_fpl_id, event_type, grade, anchor_x_id)` and
`record_alert(..., cards: Sequence[IncludedCard] = ())`, written inside the existing
`engine.begin()` block. `service.py` gains `card_rows(reports)` with the conditions of
`render._card` and `group_cards`: an anchor, a grade, and an event type in `GROUP_ORDER`. `run_slot`
and `run_breaking` pass it. A test compares the stored cards with `parse_cards(message.text)`, so
the stored cards cannot drift from the shown ones.

### The backfill

`backfill_cards(engine) -> BackfillResult(added, existing, skipped: Counter)`. It goes over the
(alert, player) pairs of `alert_post` for alerts with status `sent` (rehearsals too: harmless, as
they are never settled). Going by pair and not by parsed card gives each missing card exactly one
reason, and makes the number match AC17. For a pair without a card: find the parsed cards whose
name equals the player's `web_name` and whose first source (the anchor) is one of his posts in that
alert. Exactly one → insert with `ON CONFLICT DO NOTHING`. Otherwise one skip reason:

- `no_email` — no `delivery_log` row;
- `no_card_in_text` — no card matches;
- `ambiguous` — more than one card matches, or the matching card also fits another player of the
  alert with the same name and post;
- `unknown_category` — the label is not in the content file.

### The ground truth

`load_season_results(session, season)` reads all `player_gameweek_result` rows of the season with
the fixtures and gives `SeasonResults`:

- `PlayerMatch(fixture_id, gameweek, kickoff_at, minutes: int | None, started: bool | None)`, one
  per `explain` entry whose fixture has a kickoff. The fixtures come from `explain` and not from
  the player's club, so a transfer between clubs does not change his past.
- Minutes of a match: the `minutes` stat of its `explain` entry (missing = 0); with one match in the
  gameweek, the row's `minutes`.
- `started` for match `m` of a gameweek with `n` matches, in this order: `starts == 0` → False;
  `starts == n` → True; 0 minutes in `m` → False; minutes only in `m` and `starts == 1` → True;
  otherwise None. `n` counts the `explain` entries.
- `settle_match(player, gameweek, deadline_at)` → the earliest match of that gameweek with a kickoff
  after the deadline, or the reason `no_result` (no row) or `no_match` (no such match).
- `matches_before(player, moment)` → his matches with an earlier kickoff, newest first. For a
  gameweek with no result rows at all, the fixtures of his current club count as matches with
  unknown minutes and start, so a gap in the data is never read as "the match before that".

`settled_gameweeks(session)` → current season, `finished`, `data_checked`, with at least one result
row; each with its `AlertDeadline` (`deadline_key(season, gw)`).

**A double gameweek and `out`.** AC2 leaves the *start* unsettled in "any other case". A player in
that case has minutes in the first match, and AC7 judges `out` by minutes alone. So an `out` item
is settled there (wrong), while `benched`, `confirmed_starter`, `doubt` and `available` items are
unsettled with the reason `start_unknown`. Dropping `out` items there would remove only wrong ones
and raise the accuracy.

### Scoring

- `verdict(event_type, match) -> bool | None`: `out` → 0 minutes; `benched` → not started;
  `confirmed_starter` → started; None = start unknown.
- Naive rule: the same player's last match before the settled one. It is right when "played"
  (for `out`) or "started" (for the other two) is the same in both matches. No previous match, or an
  unknown value in it → left out of the naive figure and counted as `naive_missing`.
- `wilson(right, total) -> tuple[float, float]` with `z = NormalDist().inv_cdf(0.975)` and the result
  clipped to 0–1.
- `Score`: right, total, posts (distinct `x_id`), gameweeks, naive right, naive total, naive missing.
  Every accuracy in the report is a `Score`, so the naive figure always stands beside it.
- `doubt` and `available` go to `Descriptive(settled, started, played)` and never to a `Score`.

### Claims

The window of a past deadline: `alert_window_start(session, deadline_at - 1 µs, deadline, config)`.
The microsecond matters: `previous_gameweek_end` takes the latest gameweek with a deadline at or
before the moment, so the deadline itself would select the same gameweek. Claims come from
`current_extractions(created_from=start, created_until=deadline_at, sources_only=True,
fresh_lineups_only=True)`; per post and player the first event counts, as in `sql_claims`; the
account is `counted_account(post, "supports")` with `quoted_authors`, as in `players._claims`. The
newest by (`created_at`, `x_id`) per account, player and gameweek stays, whatever its type; only
then are the unscored types set aside (AC6).

Accounts with enough data are ordered by the lower end of the interval, then by handle; the others
follow, by number of claims.

### Cards and misses

- Last word of the alerts: per gameweek and player, the last `sent` alert (by `as_of`, `id`) that has
  him in `alert_post` or `alert_card`. If that alert has no card for him, he is `card_not_stored`:
  not scored, not missed, and an older card is not used in its place.
- The number named in AC17 is the number of (sent alert, player) pairs with posts and no card in the
  gameweeks of the report.
- Players checked (AC18): `manager_pick` positions 1–15 of the members of the configured leagues in
  the latest gameweek before N with picks, plus `deadline_snapshot_player.selected_by_percent >=
  config.widely_owned_percent` for N. The query does not join `manager`. A regular starter: at least
  2 of `matches_before(player, deadline_at)[:3]` have `started` True or None.
- With no snapshot for a gameweek the report says that widely owned players were not checked.
- A player whose start is unsettled is counted under its reason and joins no group.
- Groups of a missed player (AC20), from the window's posts: all current extractions read with
  `sources_only=False, fresh_lineups_only=False`, and the source posts (`source_post_sql`).
  1. `missed_leak`: any post with an `out`, `doubt` or `benched` event for him. Each such post is
     marked `kept` (its event is also in the filtered read of the claims), `dropped by the read-time
     filters`, or `not a source post` (its author has left the List since).
  2. `to_check`: a source post with another event for him, or whose text names him.
  3. `rotation`: none of these.
- "Names him": the text, `normalise`d and with every non-word character turned into a space,
  contains one of his names as whole words: `web_name` without a leading initial, the last word of
  `second_name`, first name + last word, and his aliases from `load_aliases`. Names shorter than 3
  characters are skipped. A namesake can match; that moves a player to "to check", never hides one.

### The command

```
uv run python -m app.alerts settle [--gameweeks 6-10] [--details]
uv run python -m app.alerts backfill-cards
```

`settle` opens one session whose first statement is
`SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY`, so it cannot write and the worker's
writes do not change the data between two queries. Gameweek numbers outside `settled_gameweeks` →
`error: gameweek(s) 16 cannot be settled: ...`, exit code 1. No settled gameweek at all and no
option → a message and exit code 0. `--gameweeks` accepts `8` or `6-10`. The league IDs come from
`deps.league_ids_raw` through `parse_league_ids`, as in `preview`, and are read only once there is a
gameweek to settle: a missing or invalid `FPL_LEAGUE_IDS` is then an error with exit code 1 that
does not repeat the value.

Sections in order: gameweeks covered and gaps; accounts (enough data, then too little); all accounts
per type; `doubt`/`available`; alerts in total, per scored category, per grade, then
the `doubt` and `available` cards described in the same way as the claims (settled, started, played);
misses per gameweek and per
group; unsettled items by reason; cards not stored with the backfill command; the note of AC11.
Under each table of accuracies stands the number of its items left out of the naive figure because
the previous match is not known (AC12).
A row of the account table:

```
account           right        95%       naive       claims  posts  GWs
somereporter      16/20 80%    58-92%    12/19 63%       20     14    6
  out             10/12 83%    55-95%     8/12 67%       12      9    5
```

`--details` adds the wrong claims, the wrong cards and the missed players, each with the gameweek,
the player, what was claimed, what happened, post links and Warsaw times (`format_local`).

## AC → steps matrix

Test paths are relative to `backend/tests/`.

| AC | Steps | Proving test |
|----|-------|--------------|
| AC1 | 5 | `alerts/settlement/test_matches.py::test_the_first_match_after_the_deadline_is_settled` |
| AC2 | 5 | `alerts/settlement/test_matches.py::test_double_gameweek_start` (one case per rule) |
| AC3 | 5, 10 | `alerts/settlement/test_matches.py::test_unsettled_reasons`, `alerts/settlement/test_report.py::test_unsettled_items_are_counted_and_not_scored` |
| AC4 | 5, 10 | `alerts/settlement/test_matches.py::test_settled_gameweeks`, `alerts/settlement/test_cli.py::test_an_unsettled_gameweek_is_an_error` |
| AC5 | 7 | `alerts/settlement/test_claims.py::test_claims_are_those_alerts_read`, `::test_the_window_of_a_past_deadline` |
| AC6 | 7 | `alerts/settlement/test_claims.py::test_the_last_word_counts` |
| AC7 | 6 | `alerts/settlement/test_scoring.py::test_verdict` |
| AC8 | 6, 10 | `alerts/settlement/test_scoring.py::test_descriptive_types_never_enter_a_score`, `alerts/settlement/test_report.py::test_doubt_and_available_are_described` |
| AC9 | 6, 10 | `alerts/settlement/test_scoring.py::test_wilson_interval`, `alerts/settlement/test_report.py::test_account_rows` |
| AC10 | 10 | `alerts/settlement/test_report.py::test_too_little_data` |
| AC11 | 10 | `alerts/settlement/test_report.py::test_the_report_warns_about_posts` |
| AC12 | 6, 10 | `alerts/settlement/test_scoring.py::test_naive_rule`, `alerts/settlement/test_report.py::test_account_rows`, `::test_alert_scores` |
| AC13 | 2, 3 | `alerts/test_stored_cards.py`, `alerts/test_store.py::test_cards_are_written_with_the_alert`; existing `alerts/test_render.py`, `test_slots.py`, `test_breaking.py` stay unchanged and green |
| AC14 | 1, 4 | `alerts/test_cards.py`, `alerts/test_backfill.py` |
| AC15 | 8 | `alerts/settlement/test_cards.py::test_the_last_sent_card_counts` |
| AC16 | 8, 10 | `alerts/settlement/test_report.py::test_alert_scores` |
| AC17 | 8, 10 | `alerts/settlement/test_cards.py::test_a_card_that_is_not_stored`, `alerts/settlement/test_report.py::test_cards_not_stored_name_the_backfill` |
| AC18 | 9 | `alerts/settlement/test_misses.py::test_players_checked`, `::test_regular_starter` |
| AC19 | 9 | `alerts/settlement/test_misses.py::test_warned_reassured_missed` |
| AC20 | 9 | `alerts/settlement/test_misses.py::test_groups_of_a_missed_player` |
| AC21 | 9, 10 | `alerts/settlement/test_misses.py::test_a_gameweek_without_alerts_is_a_gap` |
| AC22 | 10 | `alerts/settlement/test_cli.py::test_range`, `::test_details_list_links_and_warsaw_times` |
| AC23 | 10 | `alerts/settlement/test_cli.py::test_the_report_only_reads`, `::test_no_llm_and_no_private_name` |
| AC24 | 10 | `alerts/settlement/test_cli.py::test_nothing_to_settle`, `::test_nothing_scored` |
| AC25 | 11 | `test_docs.py::test_settlement_is_documented` |
| AC26 | — | manual |

## Steps

All commands run from `backend/`. In every step the named tests are written and run (red) before the
product code. Run one command per shell call: the pipeline guard refuses long compound commands.

- [x] 1. Move the card parser to `app/alerts/cards.py` and the layouts to the content file, add the
      grade and the summary line — files: `app/alerts/cards.py`,
      `app/content/alert_card_layouts.toml`, `app/alerts/evaluation/building.py`,
      `app/alerts/evaluation/cases.py` (drop `CATEGORY_LABELS_PATH`),
      `evals/alert_summary/v1/category_labels.toml` and `layout.toml` (deleted),
      `tests/alerts/test_cards.py`, `tests/alerts/evaluation/test_building.py` (imports only),
      `docs/EVALUATION.md` (line ~371) and `docs/reports/alert-summary-eval-v1.md` (line ~37): the
      new place of the labels.
      Tests: one body per layout — 2026-10-07 (old labels, general reversal line), 2026-10-31
      (`available` with its old label), 2026-11-01 (colour labels, a reversal with a link and one
      with a flag), 2026-12-11 (a summary line, and a summary with " — " in it); each asserts name,
      label → event type, grade and anchor; all three grades; the current template through
      `render_alert` with and without a summary.
      Automatic verification: `uv run pytest -q tests/alerts/test_cards.py tests/alerts/evaluation tests/alerts/test_no_polish_literals.py tests/test_docs.py` `iterations: 0`
- [x] 2. Migration `0016_alert_card.py` and the model `AlertCard` — files:
      `migrations/versions/0016_alert_card.py`, `app/alerts/models.py`,
      `tests/db/test_migrations.py`. New test `test_alert_card_migration_adds_only_new_table` in the
      pattern of the `0015` test (upgrade, unchanged other tables, downgrade). Add `"alert_card"`
      wherever the older tests subtract `"alert_summary"` from the metadata tables (lines ~62, ~697,
      ~829, ~929). Only test containers are migrated, never the Compose database.
      Automatic verification: `uv run pytest -q -n auto tests/db/test_migrations.py` `iterations: 0`
- [x] 3. Store the cards with the alert — files: `app/alerts/store.py`, `app/alerts/service.py`,
      `app/alerts/breaking.py`, `tests/alerts/test_store.py`, `tests/alerts/test_stored_cards.py`.
      Tests: a digest, a news and a breaking alert store exactly the cards `parse_cards` finds in the
      sent text; a failed delivery stores them too; a skipped slot stores none; a report with no
      anchor stores none; a duplicate key adds nothing; an error while writing cards leaves no
      `alert` row (one transaction).
      Automatic verification: `uv run pytest -q -n auto tests/alerts` `iterations: 1`
- [x] 4. The backfill and its command — files: `app/alerts/backfill.py`, `app/alerts/cli.py`,
      `tests/alerts/test_backfill.py`. Tests: an alert of each layout gives its cards; a second run
      adds 0 and reports them as already stored; a stored card that differs from the text stays as it
      is; one test per skip reason, with two namesakes sharing an anchor post for `ambiguous`; failed
      and skipped alerts are left alone; the command prints added, already stored and skipped by
      reason.
      Automatic verification: `uv run pytest -q -n auto tests/alerts/test_backfill.py tests/alerts/test_cli.py` `iterations: 0`
- [x] 5. The ground truth — files: `app/alerts/settlement/__init__.py`,
      `app/alerts/settlement/matches.py`, `tests/alerts/settlement/__init__.py`,
      `tests/alerts/settlement/helpers.py` (seeds gameweeks, fixtures, results with `explain`, on
      top of `tests/corroboration/helpers.py`), `tests/alerts/settlement/test_matches.py`. Tests:
      single gameweek; each double gameweek rule, with `starts` 0, 1 and 2; a match before the
      deadline is not the settled one; both unsettled reasons; a player whose club changed keeps his
      past matches; a gameweek with no result rows gives unknown matches; a player with no row in a
      gameweek that has rows gets none; unfinished, unchecked, result-less and last-season gameweeks
      are not settled.
      Automatic verification: `uv run pytest -q -n auto tests/alerts/settlement/test_matches.py` `iterations: 0`
- [x] 6. Scoring — files: `app/alerts/settlement/scoring.py`,
      `tests/alerts/settlement/test_scoring.py`. Pure functions, no database. Tests: every verdict
      both ways, with an `out` player who came on (wrong) and a `benched` one with 0 minutes (right);
      an unknown start leaves `out` wrong and the other types unsettled; Wilson 16/20 → 58–92% and
      3/3 → 44–100%; the naive rule right, wrong and missing for "played" and for "started".
      Automatic verification: `uv run pytest -q tests/alerts/settlement/test_scoring.py` `iterations: 1`
- [x] 7. Claims per account — files: `app/alerts/settlement/claims.py`,
      `tests/alerts/settlement/test_claims.py`. Tests: an off-list post, a stale line-up, an event
      with `for_next_pl_match = false`, an unlinked event, a post before the window and one at the
      deadline are left out; a repost counts for its author and a quote for the quoted account; the
      window starts at the end of the previous gameweek and not of the same one; `out` then
      `confirmed_starter` scores the second; `out` then `doubt` scores nothing.
      Automatic verification: `uv run pytest -q -n auto tests/alerts/settlement/test_claims.py` `iterations: 0`
- [x] 8. The last card per player — files: `app/alerts/settlement/cards.py`,
      `tests/alerts/settlement/test_cards.py`. Tests: a digest card followed by a news card and a
      breaking card; a later failed alert and a rehearsal are ignored; a last alert with posts and no
      card gives `card_not_stored` even when an older card exists; the pair count of AC17.
      Automatic verification: `uv run pytest -q -n auto tests/alerts/settlement/test_cards.py` `iterations: 1`
- [x] 9. Misses — files: `app/alerts/settlement/misses.py`,
      `tests/alerts/settlement/test_misses.py`. Tests: league picks of gameweek N are not used, only
      the latest before N; a player of another league is not checked; ownership at and below the
      threshold, from the snapshot and not from `player`; 2 of 3 and 1 of 3 starts, an unknown start
      counted as started; each last card type → warned or reassured; `card_not_stored` is not missed;
      the three groups, with a kept leak, a dropped one, one from an author no longer on the List, an
      `available` event, a name in the text with and without an initial, accents and a hashtag, and
      a name inside a longer word that must not match; a gameweek with no sent alert gives a gap.
      Automatic verification: `uv run pytest -q -n auto tests/alerts/settlement/test_misses.py` `iterations: 0`
- [x] 10. The report and the `settle` command — files: `app/alerts/settlement/report.py`,
      `app/alerts/cli.py`, `app/alerts/schedule.py` (`parse_gameweek_range`, used by
      `app/alerts/evaluation/cli.py` too), `tests/alerts/settlement/test_report.py`,
      `tests/alerts/settlement/test_cli.py`, `tests/alerts/settlement/test_end_to_end.py` (scenario 1
      of "End-to-end verification"). Tests: those of the matrix; `doubt` and `available` cards are
      described and enter no accuracy; the number of items with no known previous match is printed; a
      missing `FPL_LEAGUE_IDS` is an error; 19/20 claims and 4/5
      gameweeks at the threshold; per-type rows add up to the total; `test_the_report_only_reads`
      records the statements (pattern: `test_the_build_reads_only`) and expects the read-only
      transaction first and no write; `test_no_llm_and_no_private_name` passes a `make_runtime` and
      `make_summary` that raise, seeds a league with the ID 987654 and made-up names, and expects none
      of them in the output with `--details`.
      Automatic verification: `uv run pytest -q -n auto tests/alerts tests/test_module_boundaries.py` `iterations: 1`
- [x] 11. Documents — files: `docs/DECISIONS.md` (one row: what is scored, the last word as the unit,
      20 claims from 5 gameweeks, the definition of a miss and its groups, stored alert cards, `out`
      settled by minutes in a double gameweek), `docs/DEVELOPMENT.md` (a subsection "Leak settlement"
      under "Alerts" with both commands and how to read the report), `docs/DEPLOYMENT.md` (migration
      `0016`, run before the worker starts on this version, then the backfill once),
      `docs/ROADMAP.md` (the first Stage 4 item becomes two: `[x]` part 1 with the SPEC link, `[ ]`
      part 2 with what is left), `tests/test_docs.py`.
      Automatic verification: `uv run pytest -q tests/test_docs.py tests/test_readme.py tests/test_deployment.py` `iterations: 0`
- [x] 12. The end-to-end run described below, the result recorded in "Definition of Done" — files:
      `specs/024-leak-settlement-report/PLAN.md`.
      Automatic verification: `uv run ruff check . && uv run ruff format --check . && uv run pytest -q -n auto` `iterations: 0`

## Risks and traps

- **The order of the migration and the worker.** The worker writes `alert_card` with every alert. On
  the old schema the e-mail goes out and recording it fails. DEPLOYMENT and the manual steps say:
  stop the worker, migrate, start.
- **`backend/.env` points at the Compose database, which is production.** Never run `settle`,
  `backfill-cards` or `alembic` from this step list without an explicit `DATABASE_URL` of a throwaway
  container; an environment variable wins over `.env`.
- **The parser is shared with evaluation set v1.** `cases.jsonl` and `meta.json` must not change; the
  set is not rebuilt.
- **`test_no_polish_literals.py` covers `app/alerts/`**: markers and labels stay in the content file.
- **`test_current_extraction_sql_lives_once`**: use `current_extractions`, do not copy its SQL.
- **Season-wide data.** `SeasonResults` loads about 10 000 rows once; do not query per player.
- **Kickoff times are today's.** A previous gameweek's match moved after the alert was sent shifts the
  window slightly. Accepted: the schedule history is not stored.
- **The List is today's.** `source_post_sql` uses the latest List membership, so the claims of an
  account that has left the List are not in the account table, although past alerts used them.
  Accepted: AC5 asks for the claims alerts read, and the cards keep their own stored anchors.
- **A send that was not recorded.** If recording fails after the e-mail went out, the next pass
  builds a new draft, delivery answers `already_sent`, and the posts and cards of the new draft are
  recorded; they can differ from the e-mail. `alert_post` already behaves this way; not changed here.
- **Time zones:** comparisons in UTC, Warsaw only in `format_report`.

## End-to-end verification

### Automatic (performed by /pipeline:implement)

1. `tests/alerts/settlement/test_end_to_end.py` (written in step 10, part of the full suite): through
   the real `run_slot` with a fake channel, send a digest for a seeded gameweek, delete its
   `alert_card` rows, run `backfill-cards`, add fixtures and results, run `settle --details`. Expected:
   the same cards as before the deletion, one right and one wrong card, one missed player with a post
   link, exit code 0.
2. On a throwaway container, one command per call:
   - `docker run --rm -d --name gp-024 -e POSTGRES_PASSWORD=x -p 127.0.0.1:55432:5432 pgvector/pgvector:pg16`
   - `docker exec gp-024 pg_isready -U postgres -h 127.0.0.1`, repeated until it accepts connections
   - `DATABASE_URL=postgresql://postgres:x@127.0.0.1:55432/postgres uv run alembic upgrade head` → ends
     at `0016`
   - `DATABASE_URL=postgresql://postgres:x@127.0.0.1:55432/postgres uv run python -m app.alerts backfill-cards`
     → 0 added, exit code 0
   - `DATABASE_URL=postgresql://postgres:x@127.0.0.1:55432/postgres uv run python -m app.alerts settle`
     → says there is no settled gameweek, exit code 0
   - the same with `--gameweeks 6` → an error naming gameweek 6, exit code 1
   - `docker stop gp-024`
3. The full verification of step 12 is green.

### Manual (performed by the owner)

- After the merge: stop the worker, then in `backend/` run `uv run alembic upgrade head`,
  `uv run python -m app.alerts backfill-cards` and start the worker again.
  Pass when: `uv run alembic current` shows `0016 (head)`, and a second
  `uv run python -m app.alerts backfill-cards` adds 0 cards.
- Run `uv run python -m app.alerts settle --details` and check 5 wrong cards and 5 missed players
  against the real line-ups.
  Pass when: in `settle --details`, what the report says happened (started, minutes) agrees with the
  match page for all 10, and the linked posts are about these players.

## Definition of Done

- [x] all steps ticked
- [x] `cd backend && uv run ruff check . && uv run ruff format --check . && uv run pytest -q -n auto` fully green
- [x] end-to-end verification (automatic) performed, result recorded here
- [x] `docs/ROADMAP.md` updated; `docs/DECISIONS.md`, `docs/DEVELOPMENT.md` and `docs/DEPLOYMENT.md`
      updated
- [x] spec status: `implemented`

## End-to-end result

Performed 2026-12-15:

1. `tests/alerts/settlement/test_end_to_end.py` passes (part of the full suite): a digest sent through
   the real `run_slot`, its `alert_card` rows deleted, `backfill-cards` restores the same 2 cards, and
   `settle --gameweeks 6 --details` shows 1/2 cards right, the wrong Saka card and the missed player
   with the link of the dropped post.
2. Throwaway container `pgvector/pgvector:pg16` on 127.0.0.1:55432: `alembic upgrade head` ended at
   `0016`; `backfill-cards` printed 0 added, 0 stored, 0 skipped (exit 0); `settle` said there is no
   settled gameweek (exit 0); `settle --gameweeks 6` gave `error: gameweek(s) 6 cannot be settled`
   (exit 1). The container was stopped.
3. `cd backend && uv run ruff check . && uv run ruff format --check . && uv run pytest -q -n auto`:
   3014 passed.

## Owner decisions

_(appended by /pipeline:ship or a stage on escalation, one entry per line: `- YYYY-MM-DD — <stage> — `<kind>` — <question> — <decision>`, with the kind `decision`, `permission` or `tooling`; a final-review gate entry has the kind `gate` and ends with `accepted`: F1, F2; `rejected`: F3, `none` for an empty list)_

- 2026-12-15 — final-review — `gate` — Which final review findings should be fixed? — `accepted`: F1, F2, F3, F4, F5, F6, F7, F8, F9, F10, F11, F12, F13, F14; `rejected`: none
- 2026-12-16 — final-review — `tooling` — `backend-audit` is red on PR #58 for four `orjson` advisories with no fixed release (PYSEC-2026-4403 to 4406); how to handle it? — wait for the Dependabot PR that bumps the packages; no exception in the audit; after its merge this branch takes `origin/main` and CI is repeated

## Review log

2026-12-15 — plan review.

Findings:

- `major` — The plan settles an `out` item as wrong in a double gameweek whose start is unknown, while
  AC2 says "any other case is unsettled". The reading holds (AC2 defines the start, AC7 judges `out`
  by minutes, and the minutes are known), but the owner could not see it: added to "Owner summary".
- `minor` — `test_end_to_end.py` was said to be written in step 10 but was missing from that step's
  files and tests: added.
- `minor` — The report's sections did not say where `doubt` and `available` cards are shown (AC15,
  AC8) or where the items with no known previous match are counted (AC12): both added, with tests.
- `minor` — The source of the league IDs for AC18 and the behaviour without `FPL_LEAGUE_IDS` were not
  defined, and an early check would break AC24: defined, with a test.
- `minor` — Two effects were passed over: accounts that left the List disappear from the account
  table, and an `already_sent` retry records the cards of a new draft. Both added to the risks as
  accepted.
- `minor` — The end-to-end run migrated the container right after `docker run`, before PostgreSQL
  accepts connections: a readiness check added.

Checked and found correct:

- Every AC has steps and a proving test, AC26 is manual; no step depends on a later one.
- The window of a past deadline: `previous_gameweek_end` selects by `deadline_at <= as_of`, so the
  microsecond is needed, and it is enough.
- The recorded GW1-GW3 payloads: all 1890 players have an `explain` entry with a `minutes` stat. They
  hold no double gameweek, so those rules rest on synthetic tests.
- The template history since 2026-10-07: a group heading is followed by a blank line and has no
  " — ", so the two-line look-ahead of the parser finds no false card; the summary line is the only
  layout the current parser misses. The labels and grade markers cover all versions.
- The conditions of `card_rows` against `_card` and `group_cards`; `record_alert` is one transaction.
- The places in `test_migrations.py` that need `alert_card`, and the two users of the moved files
  (`cases.py`, `building.py`); the Docker image has no `evals/`.
- Module edges: `alerts` may import everything the new package uses.
- The Wilson examples (16/20, 3/3, 10/12); the read-only transaction as the first statement.
- No new dependency. The migration and the backfill are accepted in SPEC, "Owner decisions".

Decision: the plan is ready, because every AC is covered, no blocker was found, and the only
migration is already accepted by the owner.

## Deviations

_(filled in by /pipeline:implement — one entry per deviation, with its rationale: `- `minor` — …` or `- `major` — …`)_

- `minor` — `tests/alerts/test_slots.py::test_lost_record_after_send_is_recovered_without_resend` also deletes the `alert_card` rows before the `alert` rows, because the new foreign key blocks the delete (step 3).
- `minor` — an extra test helper `tests/alerts/settlement/scenario.py` (one seeded world for the report, CLI and detail tests) that the plan does not list (step 10).

## Final review

2026-12-15 — report mode. Three independent perspectives (compliance, quality, tests) ran as separate
subagents; every reported finding was then checked in the code by reading. The compliance perspective
ran the full verification: 3014 passed, ruff clean. Result: no blocker, 9 `worth-fixing`, 5 `nit`.

Paths: `S/` = `backend/app/alerts/settlement/`, `T/` = `backend/tests/alerts/settlement/`.

### AC → evidence

| AC | Code | Test | Status |
|----|------|------|--------|
| AC1 | `S/matches.py` `settle_match` | `T/test_matches.py::test_the_first_match_after_the_deadline_is_settled` | met |
| AC2 | `S/matches.py` `_started` | `::test_double_gameweek_start` | met for scored types; F3 for `doubt`/`available` |
| AC3 | `settle_match`, `_unsettled_lines` | `::test_unsettled_reasons`, `T/test_report.py::test_unsettled_items_are_counted_and_not_scored` | met except F3; test gap F6 |
| AC4 | `settled_gameweeks`, `cli.settle` | `::test_settled_gameweeks`, `T/test_cli.py::test_an_unsettled_gameweek_is_an_error` | met |
| AC5 | `S/claims.py` | `T/test_claims.py` | partly: F1 (the account of a contradicting quote), F5 (today's List) |
| AC6 | `last_claims` | `::test_the_last_word_counts` | partly: F2 (a repost of an old claim) |
| AC7 | `S/scoring.py` `verdict` | `T/test_scoring.py::test_verdict` | met |
| AC8 | `Descriptive`, `_described` | `::test_descriptive_types_never_enter_a_score`, `test_report.py::test_doubt_and_available_are_described` | met except F3; cards untested, F6 |
| AC9 | `wilson`, `_account_lines` | `::test_wilson_interval`, `test_report.py::test_account_rows` | met; the counts are not asserted, F9 |
| AC10 | `AccountScores.enough` | `test_report.py::test_too_little_data` | met |
| AC11 | `format_report` | `::test_the_report_warns_about_posts` | met |
| AC12 | `naive_verdict`, `_table` | `::test_naive_rule`, `test_report.py::test_alert_scores` | met; test gap F7 |
| AC13 | `service.card_rows`, `store.record_alert`, `breaking.py` | `tests/alerts/test_stored_cards.py`, `test_store.py` | met; F10 on a retry |
| AC14 | `app/alerts/backfill.py`, `cards.py` | `tests/alerts/test_backfill.py`, `test_cards.py` | met; test gaps F14 |
| AC15 | `S/cards.py` | `T/test_cards.py::test_the_last_sent_card_counts` | met |
| AC16 | `_alert_lines` | `test_report.py::test_alert_scores` | met; test gap F9 |
| AC17 | `pairs_without_card`, `NotStored` | `T/test_cards.py::test_a_card_that_is_not_stored`, `test_report.py::test_cards_not_stored_name_the_backfill` | met |
| AC18 | `owned_players`, `is_regular_starter` | `T/test_misses.py::test_players_checked`, `::test_regular_starter` | met; test gap F8 |
| AC19 | `gameweek_misses` | `::test_warned_reassured_missed` | met; test gap F8 |
| AC20 | `classify_missed` | `::test_groups_of_a_missed_player` | partly: F4 (a surname that is not recognised); test gap F8 |
| AC21 | `has_sent_alert` | `::test_a_gameweek_without_alerts_is_a_gap` | met |
| AC22 | `cli.settle`, `_detail_lines` | `T/test_cli.py::test_range`, `::test_details_list_links_and_warsaw_times` | met; F11, F13 |
| AC23 | read-only transaction in `cli.settle` | `::test_the_report_only_reads`, `::test_no_llm_and_no_private_name` | met |
| AC24 | `cli.settle`, `has_scores` | `::test_nothing_to_settle`, `::test_nothing_scored` | met |
| AC25 | the four documents | `tests/test_docs.py::test_settlement_is_documented` | met |
| AC26 | — | — | manual, after the merge (owner) |

All 12 steps are done; step 10 is ticked although its test of `doubt` and `available` cards is missing
(F6). Both recorded deviations are justified; F3 is a third one that was not recorded. Nothing outside
the scope entered the branch.

### Findings

- **F1** `worth-fixing` — backend/app/alerts/settlement/claims.py:59 — B quotes A's "Saka starts" with "No, he is out" → B's `out` is credited to A, replaces A's own claim, and A is scored wrong while B is not scored; corroboration credits a contradicting quote to the quoter — compare the quote's event with the quoted post's event for the player (`label_claim`) and pass `contradicts` when they conflict; add a test (the plan prescribes "supports", so the plan has the same flaw)
- **F2** `worth-fixing` — backend/app/alerts/settlement/claims.py:73 — A posts "Saka out" on Wednesday and "Saka starts" on Friday, then B reposts the Wednesday post → the repost is credited to A with the repost's time, so the withdrawn claim becomes A's last word and is scored wrong — order a repost by its original (`reposted_x_id`; X IDs are ordered by time); add a test
- **F3** `worth-fixing` — backend/app/alerts/settlement/report.py:169 and :223 — double gameweek, one start, minutes in both matches, last claim or card `doubt` or `available` → counted as settled, missing from `start_unknown`, and the "started" share uses a smaller denominator than the number printed; AC2, the plan and the DECISIONS row say unsettled, and it is not in "Deviations" — count `start_unknown` and skip `Descriptive`, drop `start_known`
- **F4** `worth-fixing` — backend/app/alerts/settlement/misses.py:139 — FPL's "Bruno G." / "Guimarães Rodriguez Moura", a source post says "Guimarães not in the squad" and extraction found no event → no name form matches, so he lands in "rotation with no leak" instead of "to check", hiding the extraction error — use every surname part except particles, as `_player_keys` in `app/extraction/linking.py` does
- **F5** `worth-fixing` — backend/app/alerts/settlement/claims.py:40 — an account leaves the X List after GW10 → `settle --gameweeks 6-10` no longer shows its claims and the all-accounts figure changes, so dropping a bad source removes its errors; accepted in the plan's risks but said neither in the report nor in DEVELOPMENT.md — state the limit in both (filtering by the List snapshot of the deadline is a larger change, for the backlog)
- **F6** `worth-fixing` — backend/tests/alerts/settlement/test_report.py:99 — no test describes a `doubt` or `available` card (required by step 10), and none takes an unknown double-gameweek start or an unsettled card through `build_report` or the misses → such a player could be counted as missed, or such cards vanish, with a green suite — add both cards and a double gameweek with a claim, a card and a checked player
- **F7** `worth-fixing` — backend/tests/alerts/settlement/test_report.py:144 — every scored player did the same in GW5 and GW6 → a naive rule that compares the settled match with itself would pass — give one scored player a different previous match, and test `matches_before` at exactly the kickoff
- **F8** `worth-fixing` — backend/tests/alerts/settlement/test_misses.py:139, :167, :214 — not tested: a last card `benched` is warned, a `benched` event is a missed leak, picks older than the latest gameweek are ignored, and an `available` event of a non-source author or a naming post before the window gives rotation → breaking any of these rules passes — add one player per rule
- **F9** `worth-fixing` — backend/tests/alerts/settlement/test_report.py:41 and :94 — the numbers of claims, posts and gameweeks (AC9) and the figures of the grade rows (AC16) are never asserted → a swapped column or the total printed on every grade row passes — assert `20 14 6`, `4/5 80%` and `1/3 33%` on their rows
- **F10** `nit` — backend/app/alerts/service.py:338 and backend/app/alerts/breaking.py:191 — the e-mail goes out, recording fails, the retry gets `already_sent` → the cards of the new draft are stored and scored although the owner saw others; rare, and accepted in the plan's risks — store no cards on `already_sent` and let `backfill-cards` read them from the e-mail, or move it to the backlog
- **F11** `nit` — backend/app/alerts/settlement/report.py:484 — `--details` on a missed leak → prints `kept`, `dropped` or `not_source` but not whether the post said `out`, `doubt` or `benched` — print both
- **F12** `nit` — backend/app/alerts/settlement/report.py:372 and :425 — a grade or claim type whose only items have an unknown start → an empty row `- 0-100% - 0 0 0` — require `.total`, as `_typed` does
- **F13** `nit` — backend/tests/alerts/settlement/test_cli.py:62 — only `six` is tested as a malformed range → if the check of `10-6` or `0` broke, the command would say "No settled gameweek yet" with exit code 0 — parametrize with `10-6` and `0`
- **F14** `nit` — backend/tests/alerts/test_backfill.py:141 and :199 — the "never changed" test has no e-mail that differs from the stored card, the "each get their card" test expects one card, and two matching cards in one text are not tested → weak proof of AC14 — attach a differing e-mail, rename the test and add the two-card case

Left out: 11 nit findings

### Rejected findings

None was false. Two were lowered from `worth-fixing` to `nit`: F10 (it needs a failed database write
after a sent e-mail) and F13 (the code is right, only the test is missing).

### Mutations

- M1–M35 — NOT RUN: `review_mutate.py` ended with exit 4, because `review.testCommand` is not set in
  `.claude/workflow.json`. Setting it lets the next review run them. F6–F9, F13 and F14 therefore rest
  on reading the tests, not on a surviving mutation.

Unchecked: mutations M1–M35 (no `review.testCommand`); AC26 (the owner's manual procedure); the throwaway-container run of end-to-end item 2 (taken from the plan's record, not repeated); behaviour on real data (the Compose database is out of reach); F1, F2, F5 and F10 were confirmed by reading, not by a failing test

### Fixes (apply mode, 2026-12-15)

All 14 findings were accepted (see "Owner decisions"). 19 rules behind F1-F4, F6-F10, F12 and F14
were broken by hand, one at a time, in a copy of the repository: a test failed each time. They are
not the list M1–M35, which stays unrun. F5, F11 and F13 have tests, without a mutation.

- F1 → `last_claims` compares a quote with the event of the quoted post (`label_claim`); a
  contradicting quote counts for the quoter.
- F2 → a repost is dated by its original. Not covered: a quote that agrees with an old post is still
  dated by the quote (BACKLOG #70).
- F3 → `doubt` and `available` items with an unknown start are counted as `start_unknown`;
  `Descriptive.start_known` is gone.
- F4 → a player is named by any part of his surname except particles; `surname_tokens` and
  `surname_parts` are now functions of `app/extraction/linking.py`, shared with the linking, whose
  behaviour does not change.
- F5 → the limit is stated in the report and in `docs/DEVELOPMENT.md`; reading by the List of the
  deadline is BACKLOG #69.
- F6, F7, F8, F9 → the missing tests.
- F10 → an `already_sent` retry records the alert without cards, for digests, news and breaking
  alerts; `backfill-cards` then reads them from the e-mail. Until it is run the report counts them as
  not stored (AC17).
- F11 → `--details` prints the event type and the fate of a leak (`doubt, kept`).
- F12 → a grade or type with nothing scored has no row.
- F13 → `10-6` and `0` are tested as malformed ranges.
- F14 → the stored card now differs from its e-mail, two namesakes each get their card, and two
  cards that fit one player are ambiguous.

No BACKLOG item was delivered by this spec. Items whose trigger concerns the settled misses (#58,
#59, #63, #64) wait for part 2 and the prompt-fix item of Stage 4.

Full verification after the fixes: 3031 passed, ruff clean.

CI of PR #58 (2026-12-15): `backend` and `image` pass; `backend-audit` (Security) fails on four
advisories for `orjson` 3.12.0 (PYSEC-2026-4403 to 4406), a transitive dependency of `langgraph-sdk`
and `langsmith`. This branch does not change the dependencies, `main` has failed the same job since
2026-12-11, and the latest release, 3.13.0, is affected too. Escalated to the owner.
