# Mid-run intent checks, trial 1: process analysis

Script: `experiments/midrun_process_analysis.py`. Raw output: `process_analysis.txt`. Run on Great Lakes against the
trial 1 run records (2026-12-02). One trial, Haiku only. These analyses were not pre-registered; the primary outcome
(spec Sec. 7.4) still needs the warning labels.

## 1. The checker signal does not predict wrong answers (condition B, nothing delivered)

| B runs | Wrong |
|---|---|
| with a would-warn | 29 / 76 (38%) |
| without a would-warn | 8 / 28 (29%) |
| held-out: with / without | 25 / 52 (48%) / 6 / 13 (46%) |
| dev: with / without | 4 / 24 (17%) / 2 / 15 (13%) |
| would-warn on one of the last two checked steps / otherwise | 17 / 49 (35%) / 20 / 54 (37%) |

- No trend with the number of would-warns: 0: 29%, 1-2: 38%, 3-5: 29%, 6+: 45%.
- 307 of 314 would-warns come from the LLM verdict; 7 from deterministic rules.
- Verdicts: 1,837 unclear, 645 consistent, 314 mismatch.

## 2. Specific warnings move the warned field toward the card; accuracy does not follow

Cases where the same field was checked again after the (would-)warn:

| | B (shadow) | M (specific) | G (generic) |
|---|---|---|---|
| Any later check consistent | 145 / 224 (65%) | 99 / 126 (79%) | 59 / 95 (62%) |
| First would-warn field ends consistent (runs) | 13 / 76 | 19 / 74 | 15 / 75 |
| Correct on reached questions (B on the same questions) | - | 48 (48) | 51 (50) |

Caveats: the verdicts come from the same Haiku checker, and warnings within a run are not independent.

## 3. Reactions in the agent's visible text (keyword classification, rough)

| Text right after a warned step | M (130 steps) | G (117 steps) |
|---|---|---|
| mentions the note and continues or compares | 80 | 62 |
| rejects it as not an instruction from the user | 29 | 16 |
| no mention | 21 | 39 |

- At least one misclassification was seen in the printed dev samples, so the counts are approximate.
- Some rejections were right: the warning was a false alarm (stockmarket q3, M).
- The closing sentence "Your final answer must still be a single value" conflicts with list questions and was the
  stated reason for several rejections.
- Seen in the samples: a would-warn on an exploratory query judged as the final ranking (imdb q3, step 3).

## 4. Agent cost: not cache expiry

| | November sqlverify round 1 (`--bare`) | midrun B |
|---|---|---|
| Cache-read share of input | 90.9% | 94.1% |
| Cache-read tokens | 48.6 M | 118.5 M |
| Turns | 1,745 | 1,888 |
| Cost | $3.43 | $9.71 |

The context carried per turn is about 2.4 times larger. The cause has not been identified.

## 5. Strict re-grade measures answer format

Last line longer than 60 characters: B 96, M 50, G 46, P 40, S 82 of 104. B's strict count of 8 reflects prose on the
last line, not wrong answers, so the strict re-grade cannot be compared between warned and unwarned conditions.

## 6. Where the +3 of M over B comes from

Script: `experiments/midrun_stage_analysis.py`. Raw output: `stage_analysis.txt` (includes the per-question table).

M and B differ on 15 questions (M only right 9, B only right 6).

| | 74 questions with a delivered warning | 30 without |
|---|---|---|
| B wrong, M right | 5 | 4 |
| B right, M wrong | 5 | 1 |
| Net | 0 | +3 |

By number of delivered warnings (n, M right, B right): 0: 30, 22, 19; 1: 14, 10, 11; 2: 24, 14, 13; 3: 36, 24, 24.
All five conditions right: 50 questions; all five wrong: 15.

## 7. The method stage by stage (condition M)

| Stage | Intended | Observed | Problem |
|---|---|---|---|
| 1 Card | an accurate card per question | 103 of 104 built | accuracy never measured |
| 2 Operations | find steps with filters, joins, aggregates | 838 of 1,609 steps (52%) hold 2,678 operations | 76% are filters; diagnostic queries inside a script count too |
| 3 Verdict | mismatch when the step differs from the card | consistent 22%, unclear 67%, mismatch 12% | 301 of 309 would-warns come from the LLM verdict |
| 4 Selection | at most 3 warnings per question | 170 of 309 delivered; 131 dropped by the cap, 8 as duplicates | 36 runs hit the cap; earlier warnings use it up |
| 5 Timing | right after the step | hook latency median 5.9 s per checked step (p90 20.3 s) | first delivery at 67% of the run; median delivery at 78% |
| 6 Reaction | the agent reads and responds | of 130 warned steps: mentions 80, rejects 29, silent 21 | keyword classification, approximate |
| 7 Behaviour | the warned field is corrected | a later check on the field is consistent in 79% (shadow B 65%) | weak effect |
| 8 Answer | wrong answers become right | 48 right on the 74 reached questions (B: 48) | none |

Side effects of delivery: final answers get shorter and runs end sooner. Last line of at most 60 characters: B 8%,
M 52%, G 56%, P 62%, S 21%. Mean steps after the first would-warn: B 9.8, M 7.9, G 5.5. Agent cost: B $9.77,
M $7.55, G $7.34.

## 8. The control conditions

**G (generic text at M's trigger steps).** 151 warnings in 75 runs. Later consistent on the warned field: 62%, the
same as no delivery. Of 117 warned steps: mentions 62, rejects 16, silent 39. Reached questions: 51 right (B: 50).

**P (same warnings after the run).** Round 1 is a second baseline replicate: 69 right (B: 67). Round 2 ran on 70
questions as a new session that receives the earlier answer and the warnings; median 11 tool calls, so it solves the
question again (agent cost $15.04). Round 1 to final: wrong to right 4 (cve q5, cve q10, usaspending q5,
usaspending q6), right to wrong 1 (stockindex q2), unchanged 65; exact McNemar p = 0.38. This is the only
within-run before/after comparison in the trial. There is no generic second-look control, so the change cannot be
assigned to the warning content.

**S (November sqlverify, unchanged).** SQL found in 103 runs; answer-level SQL selected in 12; all 12 rejected.
Round 2: right to right 10, wrong to right 1 (music_brainz_20k q3), wrong to wrong 1. Round 1 69, final 70.

## 9. Dev traces read (M vs B)

Held-out traces were not opened. Of the 15 questions where M and B differ, 5 are dev:

| Question | B / M | What the trace shows |
|---|---|---|
| imdb q3 | wrong / right | M's step 6 took the minimum of (actress, title) pairs; the warning asked for independent minimums and the agent switched. B was wrong for another reason (a wider title population). G was also right |
| imdb q10 | right / wrong | The warning (an added `subject = 'cast'` restriction) was compared and changed nothing. M's person-id normalisation kept leading zeros, so some names dropped out of the join |
| PATENTS q2 | right / wrong | Same computation and same top result in both. The ground-truth class is not the top one in either. B printed the full ranking and the grader found the name in it; M printed the top two. All three M warnings were false alarms |
| PATENTS q3 | wrong / right | Same three assignees and titles in both. B's table has an extra column and the grader failed to pair them. No warning in M |
| imdb q7 | wrong / right | B did not restrict titles to people with a pseudonym; M did. No warning in M. B's shadow checker flagged exactly this omission |

Other dev traces:

- stockmarket q4 (all right): the warning named a real bug in a draft (`2*up > down`) and the agent fixed it.
- GITHUB_REPOS q1 (all wrong): three warnings at step 9 targeted a diagnostic sub-query and used up the cap. The
  actual error was the source table for README content (0.149 against 0.33); six later would-warns were not delivered.
- googlelocal q4, PANCANCER_ATLAS q3 (all right): warnings on counts made before the final computation.

Of about 15 delivered warnings read in these traces, about 4 named a real problem. The sample is not random.

## 10. What the trial says about the method

- Delivery works: warnings reach the agent in the same session and most are acknowledged (stages 5 and 6).
- Specific warnings move the warned field toward the card more than a generic note does (stage 7).
- The verdict does not separate right steps from wrong ones (stage 3): a would-warn appears in 73% of runs, and runs
  with one are wrong about as often as runs without.
- So following the warnings does not change the number of correct answers (stage 8).
- Answer format moves the official count, so the closing sentence of the warning changes scores on its own.

## Not done

- Reading dev would-warns to measure the false-alarm rate.
- Reaction classification by a judge instead of keywords.
- Why the per-turn context grew.
