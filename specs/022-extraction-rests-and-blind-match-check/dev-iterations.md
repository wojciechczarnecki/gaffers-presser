# Dev iterations — spec 022

## Extraction dev

Model `openai/gpt-6-luna`, set v4 dev split (108 cases). Absence false alarms are `other_match_absence` cases (1 in dev); raw absences are those cases with an `out`/`doubt` before the check.

| run | F1 | available F1 | false alarm rate | absence false alarms | raw absences | injuries dropped | cost per run (USD) | change |
|-----|----|--------------|------------------|----------------------|--------------|------------------|--------------------|--------|
| dev-v4-luna-i1 | 0.874 | 0.818 | 0.058 | 0/1 | 0/1 | 0 | 0.0306 | prompt v7 and match check v3 as first written |
| dev-v4-luna-i2 | 0.864 | 0.787 | 0.058 | 0/1 | 0/1 | 0 | 0.0320 | prompt v8 and match check v4 (see "Second round") |

Iteration 1 passes F1 (0.874), linking (0.987), cost (1.15 PLN), no errored case, and both absence checks with no raw absence. The false alarm rate is 0.058 against 0.05. The extra events are spread over generic noise (a `available` for a named player, certainty `confirmed` against `likely`, a full name against a surname) and none of them is a rest or rotation for another match, so no prompt edit was made: a change to chase them would patch single slips (PLAN step 7). The prompts stay v7 and v3. The threshold is judged on the mean of three test runs (AC7).

## Second round (after the AC10 stop of 2026-12-02)

The first three test runs (prompts v7 and v3) failed AC7 and AC8, and the owner allowed new prompt
versions with general rules (PLAN `## Owner decisions`, 2026-12-02). Their result files moved to
`backend/evals/extraction/results/v4/superseded-v7/` and still count toward the cap. The
failures, from those runs: an `out` before the check for Evanilson and Jackson in two posts that
call the squad omission "a full rest" (the extraction rule "left out of the squad with no reason
given is `out`" won over the guess at a rest); and the check answering false for a ban
(syn-009 "suspended for the Newcastle game after his fifth booking", and 1 of 3 runs for "begins a
three match ban"), because the opponent the post names is not the next fixture.

Two general rules, one per prompt:

- `extraction` v8: a player left out of the squad whom the post itself puts down to a rest or
  rotation, even as a guess, with no injury or illness given, gives no event; a rest the manager
  gives him in a coming Premier League match is still `out`.
- `match_check` v4: a suspension or ban starting now or covering the coming league games is true
  like an injury unless it is served in a cup or European tie; an injury, illness or ban is not
  decided by the opponent the post names.

Neither failure has a case in the dev split (0/1 absence cases, 0 raw absences, 0 injuries dropped
in iteration 1 as well), so dev can only show that the new rules cost nothing: iteration 2 passes
F1 (0.864), linking (1.000), cost (1.20 PLN), no errored case and both absence checks. The false
alarm rate stays at 0.058, from generic noise as in iteration 1; the case-by-case difference
between the two iterations is run variance (line-up posts flipping between all-starters and none,
`available` against `benched`), none of it a rest or a ban. One iteration, then freeze: further
dev edits would chase that noise. The versions are 8 and 4.

Extraction dev spend: 0.0626 USD

Discarded test spend: 0.0000 USD
