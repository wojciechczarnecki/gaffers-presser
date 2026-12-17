# Roadmap

Tick statuses only after green verification and a merged PR — the roadmap must not lie.

One stage at a time: a stage reaches its MVP and is merged before the next one starts.

**Definition of done for every stage that calls an LLM:** its calls are traced in Langfuse,
and each LLM step that produces data has an evaluation set with recorded results.

## Stage 0 — FPL data collector

- [x] Collector for players, teams, fixtures, gameweeks and the configured classic leagues
      (standings, managers, picks, transfers, chips); deadline snapshots; post-gameweek
      ground truth (starts, minutes, points) — on-demand CLI jobs and a backfill
      (spec: [001](../specs/001-fpl-collector/SPEC.md))
- [x] Worker running the jobs on a deadline-driven schedule, with a job run log, catch-up on
      start, a container image and Railway configuration
      (spec: [002](../specs/002-fpl-worker/SPEC.md))

## Stage 1 — Tweet ingest and extraction

- [x] Swappable tweet source (twscrape, twitterapi.io, official X API) and ingest of the
      watched X List: storage, deadline-aware polling in the worker, measurement tooling
      (spec: [003](../specs/003-tweet-ingest/SPEC.md))
- [x] Detection-latency measurement (post → first fetch ≤ 60 s p95) and the default-source
      choice — the owner's run, report and ADR 0005 (spec 003 AC18/AC19, BACKLOG #9;
      [report](reports/tweet-source-latency-2026-09.md): twscrape, p95 25.9 s)
- [x] LangGraph extraction flow: player linking to FPL IDs, event type
      (out / doubt / benched / confirmed starter), certainty; Langfuse tracing; the
      extraction loop in the worker and the re-extraction CLI; evaluation tooling with the
      unreviewed set v1 (spec: [004](../specs/004-tweet-extraction/SPEC.md))
- [x] Extraction model comparison: review evaluation set v1, compare models through
      OpenRouter, report, ADR 0006, the default model and OpenRouter as the only provider
      (follow-up to spec 004, AC26/AC27; BACKLOG #14)
      ([report](reports/extraction-eval-v1.md);
      spec: [005](../specs/005-extraction-model-comparison/SPEC.md))

## Stage 2 — RAG v1 and alert e-mails (portfolio MVP)

- [x] Hybrid retrieval on PostgreSQL (full-text + pgvector, rank fusion)
      (spec: [006](../specs/006-hybrid-retrieval/SPEC.md))
- [x] Corroboration of leaks across independent accounts: retrieval plus SQL over the linked
      players; an LLM step, if the spec adds one, gets its own evaluation set
      (spec: [007](../specs/007-leak-corroboration/SPEC.md))
- [x] E-mail delivery adapter behind an interface (ADR 0004), shared with the Stage 3 presser
      (spec: [008](../specs/008-delivery-adapter/SPEC.md))
- [x] Pre-deadline alert e-mails with cited sources for league-owned and widely owned
      players, with post → inbox latency measured; whether the alert text is LLM-generated
      from the retrieved posts (with a faithfulness evaluation) is decided in its spec.
      The owner builds and tests it locally first (a rehearsal deadline with real e-mails);
      the production deployment (Stage 0) was to follow it (postponed: DECISIONS 2026-10-13,
      BACKLOG #37), and BACKLOG #11 is settled after this spec (settled by spec 010)
      (spec: [009](../specs/009-pre-deadline-alerts/SPEC.md); slot timing:
      [011](../specs/011-alert-slot-calendar/SPEC.md)) — **first functional MVP**
- [x] Off-list posts: the worker keeps the List's membership, posts quoted by a list member
      stay alert sources and count with the quote as one account, conversation context from
      outside the List is stored but never extracted or alerted, and a catch-up is no longer
      ended by an old quoted post; closes BACKLOG #11
      (spec: [010](../specs/010-off-list-posts/SPEC.md))
- [x] Hardening and cleanup before spec 016, from the code audit of October 2026: the presser
      waits for the gameweek's results, extraction retries failed posts and serves fresh posts
      first, module boundaries without import cycles, the Langfuse event volume and one tracing
      path, a trial of a parallel test run; one PR each, in this order, fast path except the
      test-run trial (a development dependency, approved by the owner)
      (BACKLOG #38–#42; [audit](reports/code-audit-2026-10.md))
- [x] Retrieval evaluation report on the GW6 window, in two specs. Spec 016 (tooling, done):
      set v2 with a slice shaped like the production query, query variants for names with an
      initial, recall at the judge's cut, pooling that follows new models and posts, the
      session judge for relevance with the owner's blind review, self-describing result files
      and the evaluation's own entry point (BACKLOG #43–#45, #48 and the header of #46)
      (spec: [016](../specs/016-retrieval-evaluation-tooling/SPEC.md)). Spec 017 (the run, done): the GW6 and GW7 corpus and queries, the judge pilot and the
      owner's stratified review, the comparison of
      modes (full-text, vector, hybrid), embedding models, query variants and depths, the
      default-model ADR, a decision on reranking (BACKLOG #16), the production query and the
      alert window (BACKLOG #53) and a results section in the README; the winner is
      `text-embedding-3-large` with hybrid search and the `names` variant, reranking is not needed
      ([report](reports/retrieval-eval-v2.md), [ADR 0009](adr/0009-default-embedding-model.md))
      (spec: [017](../specs/017-retrieval-evaluation-run/SPEC.md)); before the next item, because the corroboration judge reads retrieval's output —
      **portfolio MVP**
- [x] Extraction evaluation v2 on the GW6 window: real pre-deadline leaks in the extraction set,
      the rehearsal e-mail cases, prompt v5 and a match check after linking that stores whether a
      line-up is for the club's next Premier League match (migration 0014) and filters it at read
      time, the model comparison re-run on set v2 with the default model confirmed, the
      extraction evaluation's own entry point and the session judge for the extraction schema
      ([report](reports/extraction-eval-v2.md),
      [ADR 0010](adr/0010-extraction-match-check-and-default-model.md)) (BACKLOG #12 (the
      extraction half), #23, #46, #54) (spec: [018](../specs/018-extraction-evaluation-v2/SPEC.md))
- [x] Corroboration evaluation v2: the owner's review of the corroboration judge set (set v2, 106
      cases: v1 plus GW6/GW7 cases drawn by the production retrieval), a pass threshold for the
      judge, `contradicts` cases in the judge set, the six models re-run on it and the judge's own
      model setting ([report](reports/corroboration-eval-v2.md),
      [ADR 0011](adr/0011-corroboration-judge-model.md)) (BACKLOG #12 (the corroboration half),
      #47) (spec: [019](../specs/019-corroboration-evaluation-v2/SPEC.md))
- [x] Positive availability and the match check for absences: a fifth event type `available`
      (extraction prompt v6), `match_check` v2 for `out`/`doubt` and line-ups, the anchor rule
      and label table for `available`, the group "✅ Wraca do gry", extraction set v3 and its
      test run ([report](reports/extraction-eval-v3.md)) (BACKLOG #24)
      (spec: [020](../specs/020-availability-and-match-check/SPEC.md))
- [x] Rests give no event and a blind match check: extraction prompt v8 (v7 rule: a rest, rotation
      or suspension for another match gives no event), `match_check` v4 with no event type in its
      input, extraction set v4 and three test runs ([report](reports/extraction-eval-v4.md))
      (spec: [022](../specs/022-extraction-rests-and-blind-match-check/SPEC.md))
- [x] Alert categories and simpler corroboration rules: five uniform categories with one name
      each, "Gotowy do gry" by reversed news or an FPL flag, one reversal rule with a
      "⚠️ Wcześniej:" line, `benched` against `out`, the judge counting only as a contradiction,
      ●●● from two accounts, "new" by the first successful extraction, one anchor decision for
      slot and breaking alerts (BACKLOG #58 and #59 amended)
      (spec: [021](../specs/021-alert-categories-and-corroboration-rules/SPEC.md))
- [x] README rewritten for the portfolio once the two evaluations above have results: what
      it does and why, an architecture diagram, a results table linking the reports, the
      engineering process (specs, ADRs, evaluation, tracing), a sample presser on made-up
      data, the commands moved to a development guide ([DEVELOPMENT](DEVELOPMENT.md))
      (fast path, no spec)
- [x] LLM-written per-player alert summary in Polish FPL language: one line saying what the
      posts report (the injury, the manager's words, the expected return), so the alert and its
      WhatsApp text read without opening the links. It only summarises the posts and facts
      already behind the alert and neither chooses what or when to send nor changes grades. An
      alert glossary of team-news terms from fantasypl.pl (the presser glossary's source),
      approved by the owner once as a term list, with the anglicisms the community keeps
      ("hamstring"). Evaluated with no manual labelling: deterministic checks (every name,
      number, date and quote found in the source posts or FPL data; no contradiction of the
      card's category; no rejected term) and the session judge splitting each summary into
      claims checked against the posts, on real alerts of past gameweeks; the owner's check of
      about 5 cards is optional and the report says whether it was done
      (spec: [023](../specs/023-alert-player-summary/SPEC.md);
      [report](reports/alert-summary-eval-v1.md), [ADR 0012](adr/0012-alert-summary-model.md);
      the summary reuse is BACKLOG #68)

## Stage 3 — League presser

- [x] Post-gameweek presser per league in Polish FPL slang: a fact sheet computed by the
      database, the writer, the presser log, the worker trigger and the e-mail; best manager of
      the gameweek by net points, ties allowed; evaluation tooling with set v1
      (spec: [012](../specs/012-league-presser/SPEC.md))
- [x] GW ranks and a natural voice: winners, flops and season records judged by FPL's GW
      rank, the "🌍 Overall" section with threshold moves, the writer at temperature 0.8 with
      sparing slang and rewritten style examples, ranks rounded the way FPL players say them,
      evaluation set v2 with an inflection-error count
      (spec: [013](../specs/013-presser-ranks-and-voice/SPEC.md))
- [x] Match stories: "⚽ Z boiska" and "🃏 Chipy" sections, transfer wins and judged hits,
      key moments, rivalry swaps and podium changes, FPL team names, a 2500-character limit,
      evaluation set v3 (spec: [014](../specs/014-presser-match-stories/SPEC.md))
- [x] Full FPL match stats: points breakdown, decisive stats, a bonus missed by one BPS,
      hat-tricks and keeper walls, xG flags, evaluation set v4
      (spec: [015](../specs/015-presser-full-match-stats/SPEC.md))
- [x] Presser fixes from the owner's GW1–5 reading: a captain's breakdown in captain points,
      season counts and streaks only from their fields, "M" for millions, the judge flags
      threshold rounding, "różnica" in the glossary, evaluation set v5 (fast path, no spec)
- [x] Presser fixes from the owner's reading of the writer 7 pressers: one decisive stat in the
      owner's order of interest, a club's kept clean sheet and `against_xgc`, key moments sorted
      by their cause, captain and chip counts in the sheet, thresholds only from `entered` and
      `left`, the winner's and the flop's streak and record, declined names, a fixed title,
      evaluation set v6 (fast path, no spec)
- [x] Presser model comparison: eleven configurations judged in the Claude Code session,
      style rated blind with the owner's check on 3 pairs, report, ADR 0007 and the new
      `PRESSER_MODEL` default `openai/gpt-6-sol`; the session judge and its procedure
      (`docs/EVALUATION.md`) (BACKLOG #32; [report](reports/presser-model-comparison.md))
- [x] Writer prompt version 13 for `openai/gpt-6-sol`: FPL team names in the table and
      "team + owner" for the winner and the flop (`team_name` on each, fact sheet version 7,
      evaluation set v7), style examples to match, guards on ended streaks, ranks just past 1M,
      empty lists, counterfactuals, distinct captains and self-corrections; checked by reading
      6 dev pressers before and after (BACKLOG #35, fast path)
- [x] The biggest overall climb and fall told by how many times the rank changed, as the code
      chooses them, instead of places that made a smaller move look like the biggest: fact sheet
      version 8 with `rank_ratio` and `rank_change_percent` (up to 1,75 times), writer prompt
      version 14 ("prawie 2 razy gorszy", "ponad 5 razy", "rank lepszy o 38%"), judge
      prompt version 10, evaluation set v8 (fast path, from the owner's reading)
- [x] Slang glossary and style examples: taken from fantasypl.pl and tuned by the owner's
      readings of real pressers (GW1–7) instead of X and podcasts; more sources wait on BACKLOG
      #67, and the team-news vocabulary goes into the alert summary (Stage 2)

## Stage 4 — Leak settlement: the system against the real line-ups

- [x] Settle leaks and alerts against the ground truth stored since Stage 0 (`starts`,
      `minutes` of the first Premier League match after the deadline), with no LLM cost, part 1:
      per-account accuracy with Wilson intervals, the alerts' accuracy per category and grade,
      a naive rule beside each figure, and the misses (regular starters who did not start and got
      no alert, in three groups), printed by `python -m app.alerts settle`; every alert card is
      stored in `alert_card` with a backfill (spec: [024](../specs/024-leak-settlement-report/SPEC.md))
- [ ] Settlement, part 2: the accuracy shown in alerts above a minimum sample; each miss triaged
      as an extraction error, a wrong source, a corroboration error or a late change; settlement
      outcomes posted as Langfuse scores on the extraction traces (spec: TBD)
      - **Return when GW18 is settled** (deadline 2026-12-29): the owner postponed it on
        2026-12-17, because extraction prompt v8 covers whole gameweeks only from GW14 and the
        older ones understate the accuracy (all cards: GW6-9 82%, GW10-15 87%, GW14-15 25 of 26).
        Start with `settle --gameweeks 14-18`; if the extraction prompt changes before that,
        count five gameweeks from the first full one of the new version.
- [ ] Statistics in the evaluation tooling: bootstrap confidence intervals, paired tests
      between runs on the same cases and the mean over repeated runs, then the threshold
      decisions that rest on gaps inside the noise (BACKLOG #60, #63) (spec: TBD)
      - **Return when GW18 is settled**, proposed together with settlement, part 2, or earlier
        before the next change of a model or a prompt.
- [ ] Prompt fixes driven by the settled misses: their cases added to the extraction and
      corroboration sets, the next extraction and match-check prompts and the corroboration
      judge's labels (BACKLOG #58, #59, #64) (spec: TBD)

## Stage 5 — Wrapped and the deployment

- [ ] Wrapped: a season review for any FPL team ID on a public web page (React), free as a
      viral hook; its features and look are settled first in the `/pipeline:idea` dialog
      (spec: TBD)
- [ ] Production deployment on Railway together with Wrapped's public page: the worker,
      PostgreSQL and the web app leave the owner's computer (BACKLOG #37, DECISIONS
      2026-12-03) (spec: TBD)

## Stage 6 — Operational hardening

- [ ] Failure alerting, first in this stage: a silent source, a failed job, a missed alert
      slot, and an outside heartbeat for a machine that stopped (spec: TBD)
- [ ] Cost tracking against the monthly budget, the corroboration judge's cost included, with
      a warning before the budget is exceeded (spec: TBD)
- [ ] Evaluation regression in CI for prompt and model changes, with the tolerance from the
      Stage 4 statistics (BACKLOG #66) (spec: TBD)

## After the MVP

### Product

- [ ] Multi-tenancy: any league, alert subscriptions
- [ ] Paid alerts (requires the official X API)

### Channels

- [ ] WhatsApp delivery (unofficial library on a second number)
- [ ] Messenger delivery
- [ ] Replying in the chat (requires members' consent)

### Questions in the chat (after a chat channel exists)

- [ ] Q&A agent with cited sources (BACKLOG #1, #56), routing between SQL and retrieval; it
      brings back the `free` slice of retrieval set v2 (spec: TBD)
- [ ] Podcast transcripts as a knowledge source, the long-document chunking the tweets never
      needed (BACKLOG #8) (spec: TBD)
