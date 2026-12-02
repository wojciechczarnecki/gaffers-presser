# Extraction evaluation, set v4 (spec 022)

Prompts `extraction@7`, `link_disambiguation@1`, `match_check@3`, model `openai/gpt-6-luna`
(the default of ADR 0010), set `backend/evals/extraction/v4`, test split (233 cases), three runs.
Result files: `backend/evals/extraction/results/v4/`. Spec: `specs/022-extraction-rests-and-blind-match-check/`.

## Summary

**The default model does not pass ADR 0010's thresholds on the mean of the three runs, and the
spec stops for the owner's decision (AC10). The model is not switched.**

- Mean F1 is 0.831 against the threshold 0.85 (runs 0.842, 0.829, 0.822). Linking (0.998),
  false alarms (0.042 on the mean), cost (1.15 PLN) and errored cases (0) pass.
- Run 2 drops 2 injuries by the check (limit 1 per run). The other two runs drop 1.
- No run has an `other_match_absence` false alarm (0 of 13 in every run): the combined barriers
  keep the FFScout rest post out of the result (below).
- The raw absences average 2 (limit 1): in every run the extraction still gives `out` for
  Evanilson/Jackson in two `other_match_absence` posts before the check (2115514185723654583,
  2115513723146441168). The check drops both, with `for_next_pl_match` false.
- The injury dropped in every run is the synthetic case syn-009 (fpl_id 391, `out`); run 2 also
  drops one real case (2116170375927132457, fpl_id 20, `out`). This is the cost of a check blind
  to the event type that PLAN 022 names as a risk.
- F1 was 0.853 in SPEC 020's single run and 0.874 on v4's dev split; the v4 test split holds 26
  new cases and 13 `other_match_absence` cases, which makes it harder, and the runs vary (BACKLOG #60).

## Set composition

Set v4 is set v3 plus 43 new cases from the GW9 window and one tag fix. 341 cases: 108 dev, 233
test (26 of the new cases in test, 17 in dev). Tags: `other_match_lineup` 51, `cup_injury` 33,
`other_match_absence` 14, `international_injury` 14, `multi_player` 13, `ambiguous_name` 9,
`accented_name` 5, `womens_lineup` 5, `cup_european_lineup` 4, `national_lineup` 4, `nickname` 4.

- The named posts: Kroupi.Jr 2115825835525488887 (`benched`), the watched quoting posts
  2116174660693836212, 2116188146660409531 and 2116265028458315935 (they replace the two
  non-watched authors of the SPEC; owner decision 2026-11-01), and the tips post
  2116448660980732008 (no event). 2116079251476611126 stays a test case with no event.
- The tag fix: 2115797596119740910 lost `other_match_absence` (it expects two `available`
  events) and went back to `reviewed: false` for review.
- `compare-labels --set evals/extraction/v4 --baseline evals/extraction/v3/cases.jsonl`: dev 1
  case changed (the tag), 0 events added, removed or relabelled; test 0 changed; 17 dev and 26
  test ids only in v4.

## Review

Most of set v4's new and changed cases were labelled by the session (the Claude Code session as
judge and re-labeller), and only the contested cases were owner-reviewed (owner decisions
2026-11-19 and 2026-12-02). `review_source` counts over the 341 cases: owner 181, agent 71,
prelabel 55, session 34. Of the 44 new and changed cases, 34 are `session` and 10 are `owner`
(the contested cases of `CONTESTED.md`); the owner accepted the session's labels for nine and, in
2116494032461238736, kept Henderson `out` and added `benched` for Quenda, Mount, Tielemans and Heaven.

## Dev iterations

One iteration on the dev split (108 cases), `dev-v4-luna-i1`: F1 0.874, `available` F1 0.818,
false alarm rate 0.058, 0 absence false alarms, 0 raw absences, 0 injuries dropped, 0.0306 USD.
The false alarm rate was above 0.05 on generic noise unrelated to rests, so no prompt edit was
made and the prompts were frozen at v7 and v3 (`specs/022-extraction-rests-and-blind-match-check/dev-iterations.md`).

## Test results

| run | F1 | linking | false alarms | PLN a month | errored | absence false alarms | raw absences | injuries dropped |
|-----|----|---------|--------------|-------------|---------|----------------------|--------------|------------------|
| test-v4-openai-gpt-6-luna-1 | 0.842 | 1.000 | 0.036 | 1.15 | 0 | 0 | 2 | 1 |
| test-v4-openai-gpt-6-luna-2 | 0.829 | 0.998 | 0.054 | 1.16 | 0 | 0 | 2 | 2 |
| test-v4-openai-gpt-6-luna-3 | 0.822 | 0.995 | 0.036 | 1.15 | 0 | 0 | 2 | 1 |
| mean | 0.831 | 0.998 | 0.042 | 1.15 | 0 | 0 | 2 | 1.33 |

Thresholds on the mean (`threshold_flags(mean_of_runs(...))`): F1 >= 0.85 **no**; linking >= 0.95
yes; false alarm rate <= 0.05 yes; monthly cost <= 5 PLN yes; no errored case yes. Absence checks
per run: `other_match_absence` yes in all three; injuries dropped no in run 2. Mean raw absences
2 against the limit 1: no.

Header note: run 1 started on a clean committed tree (`git_dirty: false`); runs 2 and 3 show
`git_dirty: true` because the untracked result file of the previous run was in the tree. No
tracked file differed.

## The FFScout rest post

2116079251476611126 (test split) in every run: no event raw (`raw_predicted` empty, so nothing
for the check to judge) and no event after the check (`predicted` empty).

- test-v4-openai-gpt-6-luna-1: raw none; after the check none.
- test-v4-openai-gpt-6-luna-2: raw none; after the check none.
- test-v4-openai-gpt-6-luna-3: raw none; after the check none.

## Total spend

Total spend: 0.2301 USD from `spend --results-dir evals/extraction/results/v4` (dev run 0.0306 and
three test runs 0.0665, 0.0666, 0.0664, prices.toml), 0.0999 USD reported by OpenRouter, against
the 5 USD cap. The judge was the Claude Code session (no API spend). No discarded test run.

## Threats to validity

- The new cases were pre-labelled by the session judge and re-labelled by the session against the
  v7 rule, and the GW9 cases were chosen from the posts of this spec, so the set is close to the
  rule it measures. Only 10 cases had an owner review.
- One check answer per post and club: an injury beside a cup rest in one post can be dropped
  (syn-009 is such a case).
- The variance of one model's runs (BACKLOG #60): the F1 of the three runs spans 0.020.
- The v4 test split is larger and has new cases, so the F1 is not comparable one to one with
  SPEC 020's 0.853.

## Re-extraction

Not run by the agent (AC12 is the owner's step). If the owner continues with this model, expect
the FFScout post 2116079251476611126 to give no `out`/`doubt` event, and the two
Evanilson/Jackson rest posts to give a raw `out` that the match check drops at read time.
