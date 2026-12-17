# CLAUDE.md

Instructions for agents working in this repository.

## Project

- **The Gaffer's Presser** — a post-gameweek press conference for your FPL mini-league: banter, team news and league history, in Polish FPL slang
- Owner: Wojciech Czarnecki (wczarnecky@gmail.com)
- Stack: Python 3.12 (uv, ruff, pytest) + SQLModel + Alembic + PostgreSQL 16 with pgvector
  · LangGraph (LLM steps) · OpenRouter (the only LLM provider) · Langfuse (tracing) · FastAPI
  only once an HTTP API is needed, React 19 + TypeScript + Vite only once a web UI is needed
  · CI on GitHub Actions · runs locally on Docker Compose; the Railway deployment is postponed
  (DECISIONS 2026-10-13)

## Document map — what to read when

| Document | When |
|---|---|
| `docs/PROJECT.md` | vision, functional requirements, architecture — at the start of work on a feature |
| `docs/ROADMAP.md` | stages and streams, statuses — at the start of every task; **update when done** |
| `docs/BACKLOG.md` | deferred improvements and debt: priority P1–P3 + a trigger to return |
| `docs/DECISIONS.md` | binding design decisions — before designing something differently |
| `docs/adr/` | the reasoning behind decisions that had real alternatives; linked from DECISIONS |
| `docs/CONVENTIONS.md` | code style, tests, git — when writing code |
| `docs/DEVELOPMENT.md` | every module's CLI, settings and evaluation commands — when running a module or changing its CLI |
| `docs/EVALUATION.md` | running an LLM-judged evaluation with the session as the judge |
| `docs/DEPLOYMENT.md` | the Railway deployment runbook — when changing the image, `railway.json` or environment variables |
| `docs/reports/` | evaluation and measurement reports; `code-audit-2026-10.md` holds the accepted mini-plans of BACKLOG #38–#42 and the notes for specs 016 and 017 (#43–#48) — when picking up one of them |
| `specs/` | SPEC + PLAN per feature — see the workflow below |

## Agentic workflow

The workflow comes from the `pipeline` plugin; the mechanics (statuses, the `RESULT`
contract, escalation triggers, metrics format) are described in its README — the single
source of truth. This project's configuration for the plugin lives in `.claude/workflow.json`.

```
/pipeline:idea (dialog)   → SPEC.md (spec-ready)   ← GATE 1: the owner approves the SPEC
/pipeline:ship NNN        → plan → plan review → implementation → review report
                                                   ← GATE 2: the owner decides on findings
                          → fixes, PR, green CI, done
merge PR                                           ← GATE 3: the owner
```

**Fast path** for small things (bugfix, docs, configuration — no new tables, endpoints
or dependencies): mini plan in the conversation → implementation → full verification →
`/code-review` on the diff → owner decisions → PR. When in doubt → full pipeline.

### Approvals

- `plan-approved` = approval of every edit within the plan's scope.
- Outside the plan and on the fast path: present the intent and get approval before editing.
- ALWAYS ask before: a migration on any database other than a test container (while the
  system runs locally, the Compose database is production — see the iron rules);
  deleting files or data outside the plan's scope; adding a new dependency.

### Working with the owner

- **Talk to the owner in Polish**, also when a session starts with a bare slash command. Files in
  the repository, commits and PRs stay in English.
- **Everything to remember goes into the repository**, never into Claude's own memory: the owner
  switches between Claude accounts.
- **Propose postponed work yourself.** At the start of a session, check the "Return when" notes
  in `docs/ROADMAP.md`; when a condition is met, propose the item in one or two sentences.
- **Explain before asking.** When a design question touches an ML, RAG or evaluation topic that
  is new to the owner, first explain it from the basics with the trade-offs, in plain
  conversation; ask for the decision once the owner understands the choice.
- **An audit covers every module.** Say at the start, not at the end, which parts are only
  skimmed.
- **No manual labelling by default.** Prefer deterministic checks and the session judge
  (`docs/EVALUATION.md`); the owner reviews at most a small sample.
- **Estimate a subagent fan-out first** (tokens per agent × agents) and warn when it may reach
  the session limit.

### Git — agents on working branches, `main` belongs to the owner

The agent creates the lane's branch, commits, pushes and opens the PR (`gh pr create`).
It updates the branch with `git merge origin/main` (not rebase). Out of the agent's reach:
commit, merge and push to `main` (only `git pull --ff-only`), merging PRs, force-push,
`reset --hard`, `clean -f`, `--no-verify`. The plugin's command guard and the `pre-push`
hook enforce it (enabled once per clone: `git config core.hooksPath scripts/git-hooks`).

## Iron rules

- Every feature MUST have tests — without them it is not done.
- Polish product content (prompts, e-mail templates, slang glossary) lives in
  `backend/app/content/`, never as string literals in code.
- When a task is done, tick it in `docs/ROADMAP.md` — the roadmap must not lie.
- Record architectural decisions in `docs/DECISIONS.md` in the same PR.
- Secrets and real users' data never in code, logs, commits or tests.
- Production is out of reach of agent sessions — the owner performs operations on it. While
  the system runs locally, the owner's Compose database is production: agents only read it
  when asked and never write to it or migrate it; tests use their own container.

## Commands

```bash
# full verification of the stack (the same command as `verify.command` in .claude/workflow.json)
cd backend && uv run ruff check . && uv run ruff format --check . && uv run pytest -q -n auto

# running the application locally (docs/DEVELOPMENT.md lists every module's CLI)
docker compose up -d                         # PostgreSQL 16 with pgvector
cd backend && uv run python -m app.worker run    # FPL jobs, ingest, extraction, indexing, alerts, presser
uv run python -m app.worker status           # the state of every loop
```

Migrating the Compose database (`uv run alembic upgrade head` in `backend/`) is the owner's
operation: it is production while the system runs locally (the iron rules).

## Structure

```
backend/           Python package `app/` (modules per area), tests, migrations
frontend/          web UI — only once Wrapped is built
docs/              project documents; docs/adr/ holds decision records, docs/reports/ the reports
specs/             SPEC + PLAN per feature
scripts/git-hooks/ pre-push guard for main
```
