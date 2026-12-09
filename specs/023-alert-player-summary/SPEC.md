---
status: done
stage_history:
  - "spec-draft — 2026-12-08"
  - "spec-ready — 2026-12-08"
  - "plan-draft — 2026-12-09"
  - "plan-approved — 2026-12-09"
  - "implemented — 2026-12-09"
  - "done — 2026-12-09"
metrics:
  started_at: 2026-12-09T09:10
  plan_steps: 19
  plan_changes: 7
  escalations: 1
  escalations_permission: 0
  escalations_tooling: 0
  plan_review_blockers: 0
  plan_review_majors: 2
  implement_steps: 19
  implement_iterations: 5
  deviations_minor: 5
  deviations_major: 1
  final_review_blockers: 1
  final_review_worth_fixing: 11
  final_review_nits: 5
  findings_accepted: 12
  findings_rejected: 5
  cost_plan_cents: 267
  cost_plan_review_cents: 156
  cost_implement_cents: 1258
  cost_final_review_cents: 1071
  finished_at: 2026-12-09T14:01
---

# SPEC 023 — LLM-written per-player alert summary

## Goal

A reader of an alert e-mail or its WhatsApp text learns what the posts report about each
player (the injury, the manager's words, the expected return) from one Polish line in FPL
language under the player, without opening the links. It works when every line that is sent
says only what the card's posts and FPL data say, in agreement with the card's category, and
the evaluation on real alerts of GW6–GW14 shows it with no manual labelling.

## Context

- Alerts (specs 009, 011, 020, 021, 022) are built in `app/alerts/`: `service.py` builds slot
  alerts (the digest and news) and corroborates the listed players in a thread pool of
  `CORROBORATION_WORKERS = 6`, one Langfuse trace per player; `breaking.py` builds a breaking
  alert per new post with the SQL rules only, in seconds; `render.py` turns `PlayerReport`s
  into cards and renders the plain-text part, the HTML part and the WhatsApp share text from
  `app/content/alert_email.toml`. The alert text is a deterministic template today
  (DECISIONS 2026-10-02; spec 009 moved the LLM-written summary to this roadmap item).
- Everything a summary may use is already in memory when a card is rendered:
  `Corroboration.anchor.post.text` (`PostRef`), `supporting` and `contradicting`
  (`Citation.text`), `reversed_post`, `reversed_flag` (`FlagState.news`), the anchor's event
  type (the card's category), and the player's `web_name` and `team_name`.
- The alert log (`alert`, `alert_post`) records which posts stood behind each player of a sent
  alert; `delivery_log` keeps the sent `text_body` and `html_body`. Corroboration judge labels
  live only in Langfuse; extraction (`extraction`, `extraction_event`) and the presser
  (`presser`: text, model, prompt version, tokens, cost, latency, status, trace ID) store
  their LLM outputs in the database.
- LLM code shared by features lives in `app/llm/` (`StructuredCaller`, the model-settings and
  price catalogues, tracing); evaluation results are written by `app/core/eval_results.py`;
  the session judge runs through `scripts/session_judge.sh` with a schema per evaluation
  (`docs/EVALUATION.md`).
- The presser glossary (`app/content/presser_glossary.toml`) came from fantasypl.pl through the
  Wayback Machine; its team-news vocabulary was left for this item (ROADMAP Stage 3, last item).
- The candidate alert glossary below (Appendix A) was compiled in the idea session from 18
  fantasypl.pl articles read through the Wayback Machine (injury round-ups, "Powroty",
  "Przewidywane składy", "Wieści z szatni", a press-conference round-up, the "Akademia" glossary).

## Read context

- `docs/ROADMAP.md` — read in full. The summary is the last open Stage 2 item; its text fixes the
  scope (one line, only posts and facts behind the alert, no choice of what or when to send,
  no grade changes), the glossary source and the evaluation with no manual labelling; the
  stage's definition of done needs Langfuse tracing and an evaluation set with recorded results.
- `docs/PROJECT.md` — searched for "alert", "summar", "latenc"; read the Stage 2 functional
  requirements and the non-functional requirements. FR-2.3 (alerts cite sources) stays;
  the budget (20 PLN/month for every external API), observability (every LLM call traced),
  evaluation (an evaluation set before the stage is done) and the privacy rule (manager names
  never in logs) apply; the model swap list (`LLM_MODEL`, `LLM_JUDGE_MODEL`, `PRESSER_MODEL`)
  gains the summary's own setting.
- `docs/DECISIONS.md` — searched for "alert", "glossar", "fantasypl", "summar",
  "session judge", "whatsapp"; read in full the rows of 2026-10-02 (alerts, alert log),
  2026-10-06 (card layout), 2026-10-08 (WhatsApp text), 2026-10-10 (thread pool; building
  ahead of the slot rejected), 2026-10-15 (plain-Python orchestration, evaluation results),
  2026-11-01 (categories, reversal, judge as contradiction only, grade, "new") and 2026-12-03
  (roadmap order). The summary must not change any of them: categories, grades, reversals and
  the choice of players and posts stay as they are; the alert must still show the state as of
  its slot time.
- `docs/BACKLOG.md` — searched for "summar", "glossar", "alert", "whatsapp", "fantasypl". No
  item covers the summary or an alert glossary; #67 (more slang sources for the presser) and
  #58 (the corroboration judge) are related but untouched; #25 (automatic WhatsApp posting)
  will carry the line once it exists.
- `docs/CONVENTIONS.md` — searched for "content", "test", "Polish": product text lives in
  `app/content/`, every feature has tests, English in the repository.
- `docs/DEVELOPMENT.md` — read the "Alerts" section and the section list: the alerts CLI
  (`status`, `latency`, `preview`) gains no new command, and the summary's setting and the
  evaluation's entry point are documented there.
- `docs/EVALUATION.md` — read the session-judge rules (same prompt and input as an API judge,
  a fresh context per item, blind, the same output schema, recorded) and the "Other
  evaluations" section; the summary judge follows them with its own schema.
- `docs/DEPLOYMENT.md` — searched for "environment", "ALERT": a new environment variable
  (the summary model) is added to the runbook's variable list; no image change.
- `docs/adr/` — read 0007 (presser model: pass rule, cheapest passing model wins), 0008 (plain
  Python with LangGraph for LLM steps), 0011 (a step gets its own model setting). The model
  choice for the summary gets ADR 0012.
- `docs/reports/` — read the results of `presser-model-comparison.md` (gpt-6-sol 0.996
  faithfulness, 7.0 s for 2500 characters; latencies 5–28 s for long texts); no report
  measures a one-line output.
- `specs/009`, `specs/020`, `specs/021`, `specs/022` — searched for "summar", "LLM-written",
  "faithful", "category"; spec 009 deferred the summary with a faithfulness evaluation, 021
  lists it as out of scope.

## Scope

- One Polish line in FPL language per card, saying what the card's posts report: the injury or
  reason, the manager's or club's words, the expected return or the line-up news, and, for a
  card with a reversal or a contradiction, briefly what the other side said.
- The line in every alert kind (digest, news, breaking), in the plain-text part, the HTML part
  and the WhatsApp share text.
- The LLM step's input is only the card: the player's name and club, the card's category, the
  card's posts with their role (anchor, supporting, contradicting, reversed), author, time and
  text, and the reversed FPL flag's news when the card shows one.
- Deterministic checks on every generated line before it is sent; a line that fails is not
  shown.
- A failure policy that never delays or drops an alert because of the summary.
- An alert glossary of team-news terms in `app/content/`, from Appendix A as approved by the
  owner, with the rejected terms the deterministic check uses.
- A new table that stores each summary attempt with its outcome, model, prompt version,
  tokens, cost, latency and trace ID (migration).
- Langfuse tracing of every summary call inside the player's trace (slot alerts) or the
  breaking alert's trace, with the check outcome recorded.
- Evaluation set v1 from real sent alerts of GW6–GW14, deterministic checks and a session judge
  that splits each line into claims, a model comparison through OpenRouter within $5, a report,
  ADR 0012 and the default model.

## Out of scope

- Any change to which players, posts, categories, grades or reversals an alert shows, or to
  when alerts are sent (ROADMAP: the summary neither chooses nor changes grades).
- Reusing a stored summary for an unchanged card in a later alert of the same deadline — BACKLOG,
  P3, trigger: slot alerts run late because of summary calls, or their cost shows up in the budget.
- Summaries in the presser or in any channel other than the alert e-mail and its WhatsApp text.
- An API judge for unattended runs — Stage 6 (evaluation regression in CI).
- Settling summaries against the real line-ups — Stage 4 may read the new table.
- More slang sources beyond fantasypl.pl — BACKLOG #67 stays as is.

## Requirements and acceptance criteria

### The line on the card

- [ ] AC1: For every card of a digest, news or breaking alert whose summary passed the checks,
      the plain-text part, the WhatsApp share text and the HTML part show the line directly
      under the line with the player's name, club and category, before the grade line; a test
      renders an alert with a summary and finds the line there in all three parts.
- [ ] AC2: A card whose summary is empty, failed or rejected renders exactly as it does today
      (a test compares the rendered parts with and without a summary step); an alert is never
      held back, delayed past its cutoff or left unsent because of a summary.
- [ ] AC3: The summary step changes nothing but the line: with the summary step on and off, the
      same input gives the same players, order, categories, grades, reversal lines, sources,
      title and recorded `alert_post` rows (test).
- [ ] AC4: The line is one line (no line break), at most 160 characters, Polish, without
      Markdown or emoji; the LLM may return an empty summary when the posts add nothing beyond
      the category, and then no line is shown.

### The LLM step

- [ ] AC5: The step's input holds only the card's data listed in Scope; no ownership, league
      or manager data is sent (a test inspects the rendered input).
- [ ] AC6: The prompt lives in `app/content/prompts/` with a version, and the alert glossary in
      `app/content/` is part of the input; no Polish product text is a string literal in code.
- [ ] AC7: Slot alerts generate each player's summary in the same pool thread right after that
      player's corroboration; a failed call or a line that fails the checks is tried once more
      with a fresh call, then the card goes without a line.
- [ ] AC8: A breaking alert generates its cards' summaries with no retry and a time limit of
      5 seconds for all of them together; a summary not ready in time is dropped and
      the alert is sent without it.
- [ ] AC9: The summary model has its own setting `ALERT_SUMMARY_MODEL` with the comparison's
      winner as the default; an empty value turns summaries off and alerts render as today;
      a model without a row in `model_settings.toml` and `prices.toml` stops the
      worker at start, like the other model settings.
- [ ] AC10: `python -m app.alerts preview` shows the summaries when the setting is on, so the
      owner can read a past alert with them.

### Deterministic checks

Each check is a unit-tested function; a line that fails any of them is not shown, and the
stored row names the first failed check.

- [ ] AC11: Length and form: one line, at most 160 characters (AC4).
- [ ] AC12: Quotes: text in quotation marks appears verbatim (ignoring case and surrounding
      whitespace) in one of the card's posts; reported speech in Polish carries no quotation
      marks. A translated quote in quotation marks fails.
- [ ] AC13: Numbers: every number in the line (digits, ranges such as "2–3", percentages)
      appears in a card's post or in the card's FPL data (the flag's news).
- [ ] AC14: Dates and days: every date or weekday in the line matches one in a card's post or
      the flag's news, with English weekday and month names mapped to Polish from a table in
      `app/content/`.
- [ ] AC15: Names: every capitalised word that is not the first word of the line or of a
      sentence matches, allowing Polish case endings, a word in a card's post, the player's
      name or club, or another Premier League club's name; a name found nowhere fails.
- [ ] AC16: Category: the line contains none of the phrases listed in `app/content/` as
      contradicting the card's category (for example "zagra od pierwszej minuty" on a
      "🔴 Nie zagra" card, "nie zagra" on a "🟢 Zagra" card).
- [ ] AC17: Glossary: the line contains none of the glossary's rejected terms.

### Storage and tracing

- [ ] AC18: A new table stores one row per summary attempt of a card in a sent or failed alert:
      the alert, the player, the line or none, an outcome (`generated`, `empty`, `rejected`,
      `failed`, `timeout`), the first failed check, the model, the prompt version, input and
      output tokens, cost, latency and the Langfuse trace ID; rows are written with the alert
      row in the same transaction; a skipped alert writes none (migration test on a test
      container).
- [ ] AC19: Every summary call appears in Langfuse inside the player's trace (slot) or the
      breaking alert's trace, with the input, output, tokens, cost and latency, and the check
      outcome recorded as a score on that trace.
- [ ] AC20: Application logs name the outcome and the failed check of a rejected or failed
      summary, never the line's text or any manager name.

### Alert glossary

- [ ] AC21: `app/content/alert_glossary.toml` holds the terms of Appendix A that the owner
      approved (term, meaning, source) and a `rejected` list with the terms the owner rejected;
      the anglicisms the community uses stay ("hamstring"); a test loads it and checks every
      term has a meaning and a source.

### Evaluation

- [ ] AC22: Evaluation set v1 in `backend/evals/alert_summary/v1/` holds about 45 cards from
      sent alerts of GW6–GW14, built read-only from the Compose database: each case is the card
      as the step would see it (the AC5 input) plus the card's category; duplicates (the same
      player with the same anchor in several alerts) are kept once; the set is stratified by
      category and by the presence of a reversal, a contradiction and an FPL flag; a dev split
      (about 15 cards, GW6–GW9) is used for prompt iterations and a test split (about 30 cards,
      GW10–GW14) for the comparison. Manager and league data are not in the set.
- [ ] AC23: The evaluation has its own entry point that generates lines for a model on a split,
      runs the deterministic checks and records per model: the check pass rate, the failures
      per check, the share of empty lines, p50 and p95 latency, and the cost per card and per
      season; results are written through `app/core/eval_results.py` with the run header.
- [ ] AC24: The session judge (one fresh headless call per line, blind model directories,
      `docs/EVALUATION.md` rules) gets a versioned judge prompt in `app/content/prompts/` and a
      verdict schema registered in `scripts/session_judge.sh`: it splits the line into claims
      and labels each as supported, unsupported or contradicted by the card's posts and FPL
      data, says whether the line agrees with the card's category and, for an empty line,
      whether leaving it empty was right; it counts Polish inflection errors of names. Verdicts
      are validated on import.
- [ ] AC25: The comparison runs six candidates through OpenRouter on the test split
      (`openai/gpt-6-sol`, `openai/gpt-6-luna`, `google/gemini-3.8-flash`,
      `google/gemini-3.1-flash-lite`, `anthropic/claude-haiku-5.5`,
      `deepseek/deepseek-v4.1-flash`) within $5 of OpenRouter spend; the session judge judges
      the three best by the deterministic results and latency (about 90 calls; the run may be
      spread across limit windows).
- [ ] AC26: Pass rule: at least 95% of lines pass the deterministic checks, at least 0.95 of
      the judged claims are supported, and p95 latency is at most 4 seconds; the cheapest
      passing model becomes the default. If no model passes, the report says so,
      the step ships off (empty `ALERT_SUMMARY_MODEL`) and the owner decides.
- [ ] AC27: The report `docs/reports/alert-summary-eval-v1.md` gives the per-model table, the
      judge and its vendor overlap, sample lines, and whether the owner reviewed about 5 cards
      (optional; the report says "not done" when skipped); ADR 0012 records the model choice;
      `docs/DECISIONS.md`, `docs/DEVELOPMENT.md`, `docs/DEPLOYMENT.md`, `docs/PROJECT.md` (the
      model swap list) and the roadmap item are updated.

## Decisions and rejected alternatives

| Decision | Rejected alternatives | Rationale |
|----------|-----------------------|-----------|
| Summaries in slot and breaking alerts | slot alerts only; breaking only | breaking alerts go to WhatsApp most often; a 5 s cap keeps them fast |
| Slot: one retry, then no line; breaking: no retry | no retries anywhere; a retry in breaking too | an alert never waits on its summary; breaking seconds matter |
| A table with a migration, like the presser's | no migration (the line only in `delivery_log` and Langfuse) | the next evaluation set comes straight from production, the cost feeds Stage 6 tracking, rejections are countable in SQL |
| The LLM may return an empty line | always a line; code skips line-up cards | a line repeating the category only lengthens the WhatsApp text |
| A full model comparison | the presser model (gpt-6-sol) without a comparison | the posts are in English and the line is translated, which the presser comparison never measured; one-line latency is unmeasured |
| Reported speech in Polish; quotation marks only for verbatim original text | no quotation marks; translated quotes | a translated quote cannot be checked and suggests words nobody said |
| Anchor and supporting posts, plus briefly the other side of a reversal or contradiction | anchor and supporting only | today a reversal shows only a link, so the reader cannot tell what the other side said |
| At most 160 characters | 120; 220 | fits the injury, the manager's words and the return in one sentence and one phone line; the wa.me link grows by about 6–9k characters for 20 players |
| The glossary approved with this SPEC | built during implementation with a pause | the pipeline runs on without waiting for the owner |
| Dev GW6–GW9, test GW10–GW14 | only recent gameweeks; a larger set | the prompt is not tuned on the weeks it is judged on; the judge fan-out stays near 90 calls |

## Owner decisions

- Migration (a new table for summary attempts) — accepted up front (2026-12-08); the owner runs
  it on the Compose database.
- Reading the Compose database read-only to build evaluation set v1 from the sent alerts of
  GW6–GW14 — requested by the owner in this spec.
- The alert glossary of Appendix A — approved 2026-12-08 except #33 "out of favour" and #34
  "fit", which are rejected.
- AC8 (5 s for a breaking alert's summaries), AC9 (`ALERT_SUMMARY_MODEL`, empty turns
  summaries off), AC10 (`preview` shows summaries) and AC26 (the cheapest passing model wins)
  — approved 2026-12-08.
- No new dependency.
- OpenRouter spend for the comparison ≤ $5; the session judge on the three best models.

## Open questions (non-blocking)

- none

## Appendix A — alert glossary (approved by the owner 2026-12-08)

Source: fantasypl.pl articles read through the Wayback Machine on 2026-12-08; "wiedza ogólna"
marks a term no fetched article showed. The owner approved every term except #33 and #34,
which go to the `rejected` list.

| # | Term | Meaning | Source |
|---|---|---|---|
| 1 | kontuzja / uraz | an injury in general; "drobny uraz" for a minor one | kontuzje-gw8, wiesci-z-szatni (EURO 2016) |
| 2 | hamstring / hammy | ścięgno podkolanowe, the most common FPL injury | Akademia słownik 2.0 (hammy), kontuzje-gw8 |
| 3 | kontuzja łydki | calf injury | kontuzja-alissona-a-fpl |
| 4 | kontuzja pachwiny | groin injury | kontuzje-gw8 |
| 5 | problemy z biodrem / kolanem / plecami | hip, knee, back problems | kontuzje-gw8, przewidywane-sklady-gw33 ("Ozila bolą plecy") |
| 6 | zapalenie ścięgna Achillesa | Achilles tendinitis | kontuzje-gw8 |
| 7 | wypada (na X tygodni / do grudnia) | is out for a period | kontuzje-gw8, przewidywane-sklady-gw33 |
| 8 | przerwa (4–8 tygodni przerwy) | the expected absence | kontuzja-alissona-a-fpl |
| 9 | odpocznie (min. 3 tygodnie) | will be out for | kontuzje-gw8 |
| 10 | wraca do gry / wraca do składu / powrót | a return to play or to the line-up | styczen-miesiacem-powrotow, powroty |
| 11 | wrócił do treningów / lekkie treningi / trenuje na pełnym gazie | back in training, light or full | przewidywane-sklady-gw5, wiesci-z-szatni, kontuzje-gw8 |
| 12 | gotowy do gry | fit to play | wiesci-z-szatni (EURO 2016) |
| 13 | zdrowy / wszyscy zdrowi | fit; a clean bill of health | przewidywane-sklady-gw5 |
| 14 | pod znakiem zapytania / znak zapytania | doubtful | przewidywane-sklady-gw5, gw33 |
| 15 | niepewny | uncertain to play | przewidywane-sklady-gw5 |
| 16 | out | will not play (anglicism) | przewidywane-sklady-gw5 ("Amartey out") |
| 17 | decyzja przed meczem | a late fitness decision | wiesci-z-szatni (EURO 2016) |
| 18 | kontuzja last minute | an injury just before the match | przewidywane-sklady-gw5 |
| 19 | wyniki badań / prześwietlenie / dodatkowe badania | scans and test results | ozil-z-kontuzja, kontuzje-gw8, kontuzje-i-podobne |
| 20 | wyjdzie w podstawie / w pierwszym składzie / w 11-tce / od pierwszej minuty | will start | przewidywane-sklady-gw33, gw5, powroty |
| 21 | w wyjściowym składzie / rezerwowy | in the starting XI / a substitute (training line-up) | wiesci-z-szatni (EURO 2016) |
| 22 | zacznie na ławce / ławka | will start on the bench | Akademia słownik 2.0 (bench), sturridge-kontuzja (comments) |
| 23 | rotacja / rotuje | squad rotation | przewidywane-sklady-gw33 |
| 24 | przeciek (składu) | a leaked line-up | wiesci-z-szatni (EURO 2016) |
| 25 | przewidywane składy | predicted line-ups | przewidywane-sklady-gw5 |
| 26 | ban / zawieszony / pauza (za kartki) | a suspension | Akademia słownik 2.0, powroty-2, mozliwe-zawieszenia-na-gw10 |
| 27 | świeci się (na żółto / czerwono) | carries an FPL flag | powroty, styczen-miesiacem-powrotow, kontuzje-gw8 |
| 28 | kolor pomarańczowy (75%) / kolor czerwony | the FPL flag's chance of playing | Akademia słownik 2.0 |
| 29 | kontuzja reprezentacyjna / repy | an injury from international duty | przewidywane-sklady-gw5, Akademia słownik 2.0 |
| 30 | wycofany z kadry | withdrawn from the national squad | kontuzje-gw8, kontuzje-i-podobne |
| 31 | wykluczony do końca sezonu | out for the season | kontuzje-i-podobne |
| 32 | konferencja prasowa / trener potwierdził | the press conference; the manager confirmed | konferencja-prasowa-gw1 |
| 33 | ~~out of favour~~ (rejected) | out of the manager's plans (anglicism) | przewidywane-sklady-gw33 |
| 34 | ~~fit~~ (rejected) | fit to play (anglicism) | Akademia słownik 2.0 |
| 35 | knock / lekki uraz | a minor knock | wiedza ogólna |
| 36 | test sprawności | a late fitness test | wiedza ogólna |

The `rejected` list: "out of favour", "fit" (rejected by the owner, 2026-12-08) and "autozmiana"
(the owner says "autosub").
