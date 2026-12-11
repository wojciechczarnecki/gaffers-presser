# The Gaffer's Presser

## Problem

Polish FPL players in small private mini-leagues get two things badly today:

1. **Team news arrives too late.** The official FPL flags (`news`, `chance_of_playing_next_round`)
   lag behind reality and are imprecise (a blanket 75% after a press conference). The real
   signal — line-up leaks and injury news from well-connected X accounts — appears minutes
   before the deadline, scattered across many accounts, and nobody can watch them all.
2. **League banter has no memory.** Group chats forget who captained the blank, who took the
   -8 hit, who won the gameweek. Nothing turns a gameweek into a story in the language of the
   Polish FPL community.

The project has two goals of equal weight:

- **Portfolio (urgent):** a real, evaluated RAG + LLM-workflow system (retrieval, agents,
  evaluation, observability) the owner can show in recruitment interviews.
- **Hobby with a monetization hypothesis:** people might pay for fast, reliable team-news
  alerts. Wrapped would be free (virality); the league bot is for the owner and friends.

## Users and roles

| Role | What it does | What it cannot do |
|---|---|---|
| Owner (operator) | configures leagues and watched accounts, receives alerts and presser e-mails, forwards the presser to WhatsApp by hand | — |
| League member | reads the presser the owner forwards | interact with the bot (MVP: publish only) |
| Alert subscriber (future) | receives team-news alerts for their players | configure sources; exists only after multi-tenancy |

## Functional requirements

Grouped by roadmap stage (`docs/ROADMAP.md`).

**Stage 0 — FPL data collector**
- FR-0.1 Collect players, teams, fixtures and gameweeks from the FPL API.
- FR-0.2 Collect standings, managers, picks, transfers and chips for a configured list of
  classic leagues (several leagues, 5–15 managers each).
- FR-0.3 Snapshot time-sensitive state (player status, `news`, ownership) around each
  deadline — the FPL API keeps only the current value.
- FR-0.4 After each gameweek, collect the ground truth: who started, minutes, points.

**Stage 1 — Tweet ingest and extraction**
- FR-1.1 Ingest new posts from a configured list of X accounts through a swappable source.
- FR-1.2 Extract from each post, as a typed result: player(s), linked to FPL player IDs;
  event type; source account; the author's stated certainty.
- FR-1.3 Event types in scope: **out** (injury, illness, suspension), **doubt**,
  **benched**, **confirmed starter**, **available** (fit or available for the next match: no
  claim about starting). Nothing else (no positions, set pieces, prices).
- FR-1.4 Keep every post and extraction; they are the raw material for RAG and for scoring
  sources.

**Stage 2 — RAG v1 and alert e-mails**
- FR-2.1 Index posts for hybrid retrieval (full-text + vectors).
- FR-2.2 Corroborate the newest leak about a player against the other posts about him since
  the last deadline: state how many independent accounts support or contradict it, flag a
  reversal of earlier news (the newest older claim, from any account including the anchor's
  own, contradicts the anchor; for an "available" anchor also an FPL flag other than "a" at the
  post's time; the newest older claim decides, so judged posts never make a reversal), and grade
  its strength; earlier posts are context and never
  outvote the newest leak.
- FR-2.3 Before each deadline, e-mail alerts about players owned in the configured leagues
  and widely owned players; each alert cites its sources with links.
- FR-2.4 An evaluation set for extraction and retrieval, run on demand, with results
  recorded.

**Stage 3 — League presser**
- FR-3.1 After each gameweek, generate a presser per league in Polish FPL slang: summary,
  best manager of the gameweek (most net points after hits; a tie gives several winners),
  mild banter with a slight edge.
- FR-3.2 Deliver it by e-mail, ready to paste into WhatsApp.
- FR-3.3 Track the season race for the end-of-season top 3.

**Stage 4 — Leak settlement**
- FR-4.1 After each gameweek, settle every leak and alert against the ground truth (FR-0.4)
  and keep a per-account accuracy score; show it in alerts.
- FR-4.2 Measure the alerts' precision and misses against the real line-ups and use the
  misses to improve the extraction and corroboration prompts.

**Stage 5 — Wrapped and the deployment**
- FR-5.1 A season review for any FPL team ID on a public web page, free as a viral hook.
- FR-5.2 The system runs in production on Railway, off the owner's computer.

**Stage 6 — Operational hardening**
- FR-6.1 Alert the owner about a silent source, a failed job, a missed alert slot or a
  stopped machine; track costs against the budget; run the evaluations in CI on prompt and
  model changes.

**After the MVP — questions in the chat** (once a chat channel exists)
- FR-7.1 Answer questions such as "what do we know about Palmer before this gameweek?"
  with cited sources (an agent choosing between SQL and retrieval).
- FR-7.2 Add Polish FPL podcast transcripts as a knowledge source.

## Non-functional requirements

- **Latency:** in the final window before a deadline, our system must fetch a leak within
  **60 s** of it being posted (p95 detection latency), measured and reported; extraction and
  e-mail delivery come on top of it. Outside that window a coarser polling interval is
  acceptable.
- **Budget:** external APIs ≤ **20 PLN/month** in total (LLM, embeddings, X data, e-mail).
  Hosting (the owner's existing Railway account) is budgeted separately.
- **Language:** product content in Polish FPL slang; repository, code, docs in English.
- **Swappability:** the tweet source and the e-mail provider are adapters behind interfaces;
  switching one is a configuration change. The LLM is swapped by model through OpenRouter, the
  only provider: a change of `LLM_MODEL` (extraction), `LLM_JUDGE_MODEL` (the corroboration judge) or
  `PRESSER_MODEL` (the presser writer) or `ALERT_SUMMARY_MODEL` (the alert summary line); a model outside the compared set needs a row in
  `model_settings.toml` and `prices.toml`.
- **Observability:** every LLM call is traced (inputs, outputs, tokens, cost, latency) from
  the first stage that calls an LLM.
- **Evaluation:** every LLM step that produces data has an evaluation set before its
  stage is done.
- **FPL API etiquette:** unofficial API — cache, back off, never poll faster than needed.
- **Privacy:** league IDs, manager names, e-mail addresses and credentials live only in
  environment variables or local config, never in the repository, logs, commits or tests.
  Tests use synthetic managers and leagues; public FPL player data may be real. Manager and
  team names are public FPL data, so sending them to the LLM provider and to Langfuse is
  acceptable; application logs still never carry them.
- **Time:** stored and computed in UTC (FPL deadlines are UTC); shown in `Europe/Warsaw`.

## Architecture

```
            ┌─────────────────┐     ┌──────────────────────┐
FPL API ───►│ FPL collector   │────►│                      │
            └─────────────────┘     │  PostgreSQL 16       │
            ┌─────────────────┐     │  + pgvector          │
X (source ─►│ Tweet ingest    │────►│  (facts, posts,      │
 adapter)   └─────────────────┘     │   extractions,       │
            ┌─────────────────┐     │   embeddings,        │
            │ Extraction      │◄───►│   alert and presser  │
            │ (LangGraph:     │     │   logs)              │
            │ extract → link) │     │                      │
            └─────────────────┘     │                      │
            ┌─────────────────┐     │                      │
            │ Embedding loop  │◄───►│                      │
            └─────────────────┘     └──────────────────────┘
            ┌─────────────────┐               ▲
            │ Alerts at slots:│◄──────────────┤
            │ hybrid retrieval│               │
            │ → corroboration │     ┌─────────┴────────────┐
            │ (rules + LLM    │     │ Presser              │
            │ judge) → render │     │ (SQL fact sheet →    │
            └────────┬────────┘     │  LLM writer)         │
                     ▼              └─────────┬────────────┘
              E-mail adapter ◄────────────────┘
                     │
                     ▼
               owner's inbox ──(button / copy-paste)──► WhatsApp
```

Each box is a loop or a job of the one worker process. The LLM steps (extraction, the
corroboration judge, the presser writer) are typed LangGraph nodes; the orchestration around
them is plain Python, and recovery after a crash comes from the database (the alert log, the
delivery idempotency key) — DECISIONS 2026-10-15.

- **Facts are SQL, narrative is retrieval.** Points, standings and transfers are queried
  with SQL; posts, and later presser history and podcast transcripts, are retrieved.
- **Processes:** one long-running worker with its own scheduler driven by the FPL deadline
  calendar — sparse polling outside the final window, every 20–30 s inside it. Cron cannot
  poll that often. An HTTP API appears only when something needs one (Wrapped).
- **Environments:** the system runs on a local Docker Compose stack
  (`pgvector/pgvector:pg16`) on the owner's machine; a Railway deployment (worker +
  PostgreSQL) is prepared and postponed (DECISIONS 2026-10-13, BACKLOG #37); no staging. Tests
  that need a database use a PostgreSQL container, also in CI.
- **Models:** LLM and embeddings through provider APIs behind adapters; no local models
  (memory cost). Each default model is picked by comparing candidates on its evaluation set:
  extraction in [ADR 0006](adr/0006-default-extraction-model-openrouter.md), the presser
  writer in [ADR 0007](adr/0007-default-presser-model.md).
- Decisions and their rationale: `docs/DECISIONS.md` and `docs/adr/`.

## Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Free X scrapers break or get the account banned | alerts stop | source adapter; a dedicated X account; fallback to a cheap paid scraper or the official pay-per-use API |
| X scraping is against X's terms of service | legal / blocking for a paid product | official API before any monetization |
| 60 s latency not achievable with polling | alerts lose value | measured in stage 1 before building on it |
| FPL API is unofficial and may change | collector breaks | caching, contract tests on recorded payloads |
| FPL data resets each season (July) | history lost | store everything we need; never depend on the API for past seasons |
| WhatsApp/Messenger have no official group-bot path | no direct delivery | MVP by e-mail + copy-paste; unofficial libraries later on a second number |
| "Fantasy Premier League" is a trademark | naming, monetization | no FPL/PL names or logos in branding |
| Chat members' personal data | GDPR | MVP does not read chats; consent before any feature that stores what members write |

## Out of scope

- Transfer, captaincy or points predictors — against the spirit of the game.
- Price-change alerts — the FPL site already shows them.
- Alerts based on the official FPL injury flags — too late and too imprecise.
- Discord and Telegram as channels — the owner's friends do not use them.
- Reading or replying in group chats in the MVP.
- Images and audio (TTS) in the MVP.
- AWS/Terraform infrastructure — already in the owner's portfolio; Railway is enough.
