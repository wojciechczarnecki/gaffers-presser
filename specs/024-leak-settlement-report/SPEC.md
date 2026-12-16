---
status: done
stage_history:
  - "spec-draft — 2026-12-15"
  - "spec-ready — 2026-12-15"
  - "plan-draft — 2026-12-15"
  - "plan-approved — 2026-12-15"
  - "implemented — 2026-12-15"
  - "done — 2026-12-16"
metrics:
  started_at: 2026-12-15T21:53
  plan_steps: 12
  plan_changes: 8
  escalations: 1
  escalations_permission: 0
  escalations_tooling: 1
  plan_review_blockers: 0
  plan_review_majors: 1
  implement_steps: 12
  implement_iterations: 4
  deviations_minor: 2
  deviations_major: 0
  final_review_blockers: 0
  final_review_worth_fixing: 9
  final_review_nits: 5
  findings_accepted: 14
  findings_rejected: 0
  cost_plan_cents: 238
  cost_plan_review_cents: 143
  cost_implement_cents: 464
  cost_final_review_cents: 818
  finished_at: 2026-12-16T10:20
---

# SPEC 024 — Leak settlement report

## Goal

The owner cannot tell which X accounts are right about line-ups, how often an alert card is right,
or whose absence the alerts missed. This spec settles the leaks and the alert cards against the
real line-ups and prints a report that answers the three questions for any range of finished
gameweeks. It works when one read-only command, with no LLM call, shows each account's accuracy
with its confidence interval, the alerts' accuracy per category and grade, and every regular
starter who did not start, with the reason no alert warned about him.

## Context

Part 1 of 2 of the first Stage 4 roadmap item. Part 2 (a separate spec) takes the accuracy shown
in alerts, the triage of each miss and the Langfuse scores.

- **Ground truth.** `player_gameweek_result` (`app/fpl/results.py`) holds `starts` and `minutes`
  summed over the gameweek, and `explain` with the minutes of each fixture. In a double gameweek
  `starts = 1` does not say which match was started.
- **No squad data.** FPL does not tell an unused substitute from a player outside the squad: in
  the recorded GW1–GW3 payloads all 961 zero-minute entries look the same (`played` is false).
- **Claims.** `current_extractions(sources_only=True, fresh_lineups_only=True)` is what alerts and
  corroboration read; `counted_account` (`app/corroboration/rules.py`) names the account behind a
  post (a repost's original author, a quote's quoted author).
- **Alert cards are not stored.** `alert_post` keeps the player and the posts; the category and
  the grade exist only in the e-mail text in `delivery_log`. `parse_cards`
  (`app/alerts/evaluation/building.py`) reads every template layout used since 2026-10-07, but
  not the grade.
- **The roadmap's definition of a miss is too wide.** "Owned players who did not start and got no
  alert" includes bench fodder that never starts.

Counts read from the Compose database on 2026-12-15 (read-only, counts only; no accuracy was
looked at before the threshold was set). Newest claim per account, player and gameweek:

- Finished gameweeks with sent alerts: GW6–GW10 and GW12–GW15. GW11 has 15 claims and no alert.
- 199 to 563 claims a gameweek in those gameweeks; `confirmed_starter` is the largest type in
  GW8–GW10 and GW15.
- About 9 accounts reach 20 `out`/`benched`/`confirmed_starter` claims over 5 gameweeks.
- Claims come in clusters: one account has 31 claims from 1 post, another 73 from 7 posts.

## Read context

- `docs/ROADMAP.md` — read in full. This is the first item of Stage 4; bootstrap intervals are
  the second item, so they stay out of this spec.
- `docs/PROJECT.md` — read in full. FR-4.1 and FR-4.2 are the requirements; FR-0.4 is the ground
  truth. The privacy rule keeps manager names and league IDs out of the report.
- `docs/DECISIONS.md` — searched for "alert", "account", "window", "result", "snapshot",
  "season", "quote", "spec 020" to "spec 023". Kept: facts are SQL (ADR 0002), the account
  counting (2026-09-30), the shared alert window (2026-10-06), list and quoted posts as sources
  (2026-10-07), the five categories and the grade (2026-11-01).
- `docs/BACKLOG.md` — read in full. #58, #59, #63 and #64 wait for the settled misses (part 2 and
  the third Stage 4 item). #19 (aggregators repeating one source) also affects account accuracy
  and stays open.
- `docs/adr/` — searched for "credibility", "settle", "account". No ADR decides this area.
- `docs/CONVENTIONS.md` — read in full. Tests, UTC storage, Warsaw rendering, no names in logs.
- `docs/DEVELOPMENT.md` — read "Corroboration" to "League presser", searched the rest for
  "status", "accuracy". The new commands are documented there.
- `docs/EVALUATION.md` — read the general rules and the alert summary procedure, searched the rest
  for "settle", "accuracy". No LLM judge is used, so it does not apply.
- `docs/DEPLOYMENT.md` — read the alerts and presser steps, searched for "migration". The new
  migration gets an entry there.
- `docs/reports/` — searched for "settle", "credib", "Stage 4", "accuracy". The code audit only
  notes that source credibility is not built.

## Scope

- Settlement of claims per account and of alert cards against the player's first Premier League
  match after the deadline.
- The misses: regular starters who did not start and had no card, in three groups.
- A comparison with a naive rule on the same players.
- Storage of every alert card's category and grade, with a one-time backfill from sent e-mails.
- A read-only CLI report.

## Out of scope

- Accuracy shown in alerts or used in the grade: part 2. Until misses are triaged, an extraction
  error counts against the account that wrote the truth.
- The triage of misses (extraction error, wrong source, corroboration error, late change) and
  Langfuse scores: part 2.
- Bootstrap intervals and paired tests: ROADMAP Stage 4, second item.
- Scoring `doubt` and `available` as right or wrong: rejected, see the decisions.
- Detecting aggregators: BACKLOG #19.

## Requirements and acceptance criteria

### Ground truth

- [ ] AC1: A claim or card for a gameweek is settled against the player's first Premier League
  match of that gameweek that kicks off after its deadline. "Started" and "minutes" refer to that
  match only.
- [ ] AC2: In a double gameweek the start is known when `starts` is 0 (did not start), when
  `starts` equals the number of his matches (started), when he has 0 minutes in the first match
  (did not start), or when he has minutes only in the first match and `starts` is 1 (started).
  Any other case is unsettled. Tested for each case.
- [ ] AC3: A player with no match in the gameweek (a blank or a postponement) or no result row is
  unsettled. Unsettled items never enter an accuracy; the report gives their number and reason.
- [ ] AC4: Only gameweeks of the current season that are finished, data-checked and have result
  rows are settled. Asking for another gameweek ends with a message naming it and exit code 1.

### Accounts

- [ ] AC5: The claims are those alerts read: linked events of the current extraction of list and
  quoted posts, after the read-time filters, created inside the alert window of the deadline and
  before the deadline. The account is the one corroboration counts.
- [ ] AC6: One claim counts per account, player and gameweek: the newest. If the newest is `doubt`
  or `available`, an older claim of another type is not scored. Tested with an account that
  corrects itself.
- [ ] AC7: A claim is right when: `out` — the player has 0 minutes; `benched` — he did not start;
  `confirmed_starter` — he started. Tested for each type both ways, including an `out` player who
  came on as a substitute (wrong) and a `benched` player with 0 minutes (right).
- [ ] AC8: `doubt` and `available` never enter an accuracy. The report shows for each, over all
  accounts together, the number settled and the share that started and that played.
- [ ] AC9: For every account with a scored claim the report shows the accuracy, its 95% Wilson
  interval, and the numbers of claims, posts and gameweeks, in total and per type (`out`,
  `benched`, `confirmed_starter`). The interval is tested against known values: 16 of 20 gives
  58–92%, 3 of 3 gives 44–100%.
- [ ] AC10: An account with fewer than 20 scored claims or claims from fewer than 5 gameweeks is
  listed after the others and marked as having too little data. Tested at 19/20 claims and 4/5
  gameweeks.
- [ ] AC11: The report states that claims from one post are not independent, so an interval may be
  too narrow.

### The naive rule

- [ ] AC12: Beside each accuracy of accounts and alerts stands the naive rule's, per type: the
  player does what he did in his previous Premier League match of the season (played or not for
  `out`, started or not for `benched` and `confirmed_starter`). It is computed on the same items;
  an item with no known previous match is left out of the naive figure and counted.

### Alert cards

- [ ] AC13: Every card of a sent or failed digest, news or breaking alert is stored with the
  alert, in the same transaction: the player, the category, the grade and the anchor post. What an
  alert shows, when it is sent and to whom does not change.
- [ ] AC14: A backfill command fills the cards of the alerts sent before this change from their
  e-mail text. It can be run again without duplicates, never changes a card stored at send time,
  and prints how many cards it added and how many it skipped, by reason. Tested on each layout
  used since 2026-10-07.
- [ ] AC15: One card counts per player and gameweek: the one in the last sent alert that has him.
  Failed and rehearsal alerts are not settled. Categories are scored by AC7 and AC8.
- [ ] AC16: The report shows the alerts' accuracy with its interval in total, per category and per
  grade (●●●, ●●○, ●○○).
- [ ] AC17: When a sent alert has posts for a player but no stored card, the report names the
  number of such cards and the backfill command, and that player is not counted as a miss.

### Misses

- [ ] AC18: The players checked in a gameweek are those owned in the configured leagues in the
  latest gameweek before it with picks, or owned by at least `ALERT_WIDELY_OWNED_PERCENT` in its
  deadline snapshot, who started at least 2 of their last 3 matches before the deadline.
  A previous match whose start is unknown counts as started.
- [ ] AC19: Those of them who did not start are split into: warned (the last card is `out`,
  `doubt` or `benched`), reassured (the last card is `available` or `confirmed_starter`) and
  missed (no card in any sent alert). The report shows the three numbers per gameweek.
- [ ] AC20: Each missed player is in one group:
  - missed leak — a post in the window has an `out`, `doubt` or `benched` event for him, also one
    the read-time filters dropped (the report says which);
  - to check — no such event, but a source post in the window names him or has another event for
    him;
  - rotation with no leak — no source post in the window names him.
  Tested for each group.
- [ ] AC21: A gameweek with no sent alert is listed as a gap and adds nothing to AC19 and AC20.

### The command

- [ ] AC22: One command prints the report in English for all settled gameweeks, or for a range
  given as an option; another option lists every wrong claim, wrong card and missed player with
  links to the posts and Warsaw times.
- [ ] AC23: The report runs in a read-only transaction, calls no LLM and no external service, and
  prints no manager name, team name of a manager or league ID.
- [ ] AC24: With no settled gameweek, or no scored claim or card, the report says so and exits
  with code 0.

### Documents and the owner's check

- [ ] AC25: The same PR updates `docs/DECISIONS.md` (what is scored, the last word as the unit,
  the sample threshold, the definition of a miss, stored alert cards), `docs/DEVELOPMENT.md` (the
  commands), `docs/DEPLOYMENT.md` (the migration) and `docs/ROADMAP.md` (part 1 done, part 2
  open).
- [ ] AC26: After the merge the owner runs the migration, then the backfill, then the report on
  the Compose database, and checks by hand 5 wrong cards and 5 missed players from the detailed
  list against the real line-ups. This is a manual procedure; the agent does not run it.

## Decisions and rejected alternatives

| Decision | Rejected alternatives | Rationale |
|----------|-----------------------|-----------|
| Only `out`, `benched` and `confirmed_starter` are scored | all five types; `available` scored by squad membership; `available` by the FPL flag; 0 minutes as a miss | `doubt` claims nothing about the outcome, and scoring it punishes honest uncertainty; FPL has no squad data, so a fit unused substitute cannot be recognised |
| The last word per account, player and gameweek, and the last card per player and gameweek | every post and card; the first word | repeats would inflate the sample, and the last word is what a manager acts on |
| At least 20 scored claims from at least 5 gameweeks | 50 from 5; 10 from 3 | 8 of 10 only says 49–94%; the gameweek rule stops an account with 31 claims from one post |
| Wilson interval with the numbers of posts and gameweeks | bootstrap over posts now | it works for small samples and for 100%; the bootstrap is the next roadmap item |
| A naive rule and a split per type beside every accuracy | the split only; the total only | a high `confirmed_starter` accuracy means nothing if "the same as last time" scores as high |
| A miss needs a regular starter, and misses have three groups | every owned player; two groups | players who never start are not news; "to check" keeps extraction errors apart from rotation |
| Alert cards are stored when sent, with a backfill | parsing the e-mails at every report | a template change must not break settlement, and part 2 needs the same facts |
| Settlement is computed on demand and not stored | a table of settled results | all inputs are stored, so a corrected extraction is reflected at once |

## Owner decisions

- 2026-12-15: only `out`, `benched` and `confirmed_starter` are scored; `available` was to count
  by squad membership and was dropped when the data turned out not to exist.
- 2026-12-15: misses count regular starters only, in three groups.
- 2026-12-15: a new table for alert cards with a backfill; the migration is accepted and the owner
  runs it on the Compose database.
- 2026-12-15: the last word is the unit for accounts and alerts.
- 2026-12-15: the threshold is 20 claims from 5 gameweeks; the interval is Wilson's, shown with
  the number of posts; the naive rule and the split per type are in the report.
- 2026-12-15: the agent read claim counts (no accuracy) from the Compose database, read-only.
- 2026-12-15: `doubt` and `available` are shown descriptively (AC8); the details of the misses
  (AC18, AC20), the range and the detailed list (AC22) and settlement computed on demand are
  accepted.
- No new dependency.

## Open questions (non-blocking)

- none
