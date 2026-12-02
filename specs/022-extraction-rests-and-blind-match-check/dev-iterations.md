# Dev iterations — spec 022

## Extraction dev

Model `openai/gpt-6-luna`, set v4 dev split (108 cases). Absence false alarms are `other_match_absence` cases (1 in dev); raw absences are those cases with an `out`/`doubt` before the check.

| run | F1 | available F1 | false alarm rate | absence false alarms | raw absences | injuries dropped | cost per run (USD) | change |
|-----|----|--------------|------------------|----------------------|--------------|------------------|--------------------|--------|
| dev-v4-luna-i1 | 0.874 | 0.818 | 0.058 | 0/1 | 0/1 | 0 | 0.0306 | prompt v7 and match check v3 as first written |

Iteration 1 passes F1 (0.874), linking (0.987), cost (1.15 PLN), no errored case, and both absence checks with no raw absence. The false alarm rate is 0.058 against 0.05. The extra events are spread over generic noise (a `available` for a named player, certainty `confirmed` against `likely`, a full name against a surname) and none of them is a rest or rotation for another match, so no prompt edit was made: a change to chase them would patch single slips (PLAN step 7). The prompts stay v7 and v3. The threshold is judged on the mean of three test runs (AC7).

Extraction dev spend: 0.0306 USD

Discarded test spend: 0.0000 USD
