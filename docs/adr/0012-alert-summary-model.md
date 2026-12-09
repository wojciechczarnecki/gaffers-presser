# 0012 — The alert summary's own model and its default

Status: accepted (2026-12-09). It does not supersede [ADR 0007](0007-default-presser-model.md)
or [ADR 0011](0011-corroboration-judge-model.md): each LLM step has a model setting of its own
(ADR 0011's rule), and the summary gets `ALERT_SUMMARY_MODEL`.

## Context

Spec 023 adds one Polish line under each player of an alert, written by an LLM from the card's
posts and the FPL flag's news. The posts are English and the line is a translation, which no
earlier comparison measured; the latency matters because a breaking alert gives its summaries 5
seconds. The spec fixed the rule before any run: at least 95% of the lines pass the seven
deterministic checks, at least 0.95 of the judged claims are supported by the card's posts and
data, and p95 latency is at most 4 seconds; the cheapest passing model becomes the default; if no
model passes, the step ships off. Six candidates ran on the 30 test cards of set v1 with the
frozen prompt `alert_summary@3`, in two rounds: after the first, the checks' data were widened for
correct lines they had rejected and all six runs were repeated; the session judge judged the
three best of the second round by the check pass rate and latency. The tables, the sample lines and the threats to validity are in the
[report](../reports/alert-summary-eval-v1.md).

## Options

First round (30 cards, the checks as fixed on the dev split, not judged):

| Model | Checks pass | p95 | $ / card | Rule on the checks |
|---|---|---|---|---|
| `openai/gpt-6-sol` | 0.862 | 1.91 s | 0.0039 | fails checks |
| `google/gemini-3.8-flash` | 0.967 | 2.46 s | 0.0014 | holds checks and p95 |
| `openai/gpt-6-luna` | 0.966 | 1.23 s | 0.0002 | holds checks and p95 |
| `google/gemini-3.1-flash-lite` | 0.933 | 1.33 s | 0.0005 | fails checks |
| `anthropic/claude-haiku-5.5` | 0.800 | 1.47 s | 0.0003 | fails checks |
| `deepseek/deepseek-v4.1-flash` | 0.667 | 5.03 s | 0.0007 | fails checks and p95 |

Second round, after the checks were widened (30 cards; the cost a season is an estimate at 38.6
cards a gameweek):

| Model | Checks pass | Supported | p95 | $ / card | $ / season | Rule |
|---|---|---|---|---|---|---|
| `openai/gpt-6-sol` | 1.000 | 0.974 | 1.82 s | 0.0039 | 5.71 | passes |
| `google/gemini-3.8-flash` | 1.000 | 0.939 | 5.35 s | 0.0017 | 2.50 | fails supported and p95 |
| `google/gemini-3.1-flash-lite` | 0.967 | 0.917 | 1.74 s | 0.0005 | 0.71 | fails supported |
| `openai/gpt-6-luna` | 0.828 | not judged | 1.62 s | 0.0002 | 0.28 | fails checks |
| `anthropic/claude-haiku-5.5` | 0.800 | not judged | 1.84 s | 0.0003 | 0.41 | fails checks |
| `deepseek/deepseek-v4.1-flash` | 0.700 | not judged | 3.13 s | 0.0007 | 0.98 | fails checks |

- **A: the presser model with no comparison.** It would have been `openai/gpt-6-sol` too, but
  nothing then would show that the translation holds or that one line fits 4 seconds.
- **B (chosen): a separate `ALERT_SUMMARY_MODEL`, default the rule's winner
  `openai/gpt-6-sol`.**
- **C: a cheaper model that fails a threshold.** Rejected: the rule is the spec's, and the three
  cheap models lose to the checks by 17 to 30 points, so a line from them would be dropped or
  hold an invented name more often.
- **D: no default, summaries off.** What AC26 prescribes when no model passes, which was the
  state after the first round (no run judged, `gpt-6-sol` below the checks threshold). Rejected by
  the owner on 2026-12-09, after the final review, in favour of B.

## Decision

- `ALERT_SUMMARY_MODEL` (`AlertSummarySettings`, `DEFAULT_ALERT_SUMMARY_MODEL =
  "openai/gpt-6-sol"`); an empty value turns summaries off, a model without rows in
  `model_settings.toml` and `prices.toml` stops the worker at start, as for the other model
  settings. The setting is a class of its own because the shared `LlmSettings` ignores empty
  values.
- The winner holds every threshold with margin: checks 1.000 against 0.95, supported 0.974
  against 0.95 (two unsupported claims in 78), p95 1.82 s against 4 s. It is the only model that
  does, and the most expensive: about $5.7 a season, about 2.3 PLN a month over a ten-month
  season, inside the 20 PLN a month budget with the other APIs.
- The ranking of the models near each other is not established: 30 cards, one judge, answers
  that are not deterministic (`gpt-6-luna` scored 0.966 and 0.828 on the same cards). The
  decision rests on `gpt-6-sol` being the only model with the checks at 1.000, the supported
  share above 0.95 and a short latency tail at once in the second round; in the first round, before
  the checks were widened for correct lines they rejected, it scored 0.862 on the checks.
- The widening after the first round is a `major` deviation from AC26 (PLAN 023): the test split
  is not blind to the checks, and the winner changed between the rounds. The owner accepted the
  widened checks and the default `openai/gpt-6-sol` with summaries on (2026-12-09).
- The summary is the same step in every environment: the checks, the glossary and the prompt
  version are stored with every attempt in `alert_summary`, so a later evaluation set comes from
  production and Stage 6 can track the cost.

## Consequences

- A model swap is a change of `ALERT_SUMMARY_MODEL` plus the two catalogue rows, and a rerun of
  `python -m app.alerts.evaluation evaluate` on set v1; the rule decides again.
- The owner's check of about 5 cards, which would measure the judge's agreement, was not done;
  a new ADR can revisit the default after it, or after Stage 6's evaluation regression.
- Reuse of a stored summary for an unchanged card is BACKLOG #68; its trigger is slot alerts
  running late or the cost showing up in the budget.
