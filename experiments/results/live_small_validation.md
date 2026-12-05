# Small live validation of M1 (profile), M2+M3 (forks checked at the answer) and all (2026-12-01)

Tag `derived`; 3 trials per question and condition; baseline = the probe-silent sessions of the same tag (trials 1-3).
Methods: `dabcheck/profile.py` (M1), `answer_fork` in `dabcheck/stepcheck/check.py` with DABCHECK_DEFER_FORKS (M2+M3),
`all` = profile + generic derived tables + forks. Warnings muted in forks/all: window, as_of, rank, aggregate, date_field:fork.

| Group | probe-silent | profile | forks | all |
|---|---|---|---|---|
| 7 target questions (PANCANCER q1, DEPS q1, googlelocal q2, crmarenapro q7, q12, GITHUB q1, krama q8) | 2/21 | 0/21 | 4/21 | 4/21 |
| 7 controls (crmarenapro q5, q10, googlelocal q1, yelp q7, imdb q3, krama q1, bookreview q1) | 21/21 | 21/21 | 20/21 | 20/21 |

Reading the sessions:
- googlelocal q2: the keyword_scope notice at the answer ("J B Oriental Inc mentions massage only in its reviews") made
  the agent include it; all 0/3 -> 2/3. A real correction.
- googlelocal q1 (control): the same notice fired for 'Los Angeles' mentioned in reviews; one failure each in forks and
  all. A false positive that hurts.
- crmarenapro q12: the date-column notice was sent; the agents kept the CreatedDate reading ("I kept the CreatedDate
  reading"). The one pass names the right id in passing (grader leniency), not a correction.
- crmarenapro q7: the gains come with unrelated or no notices (all t1 passed with none): variance.
- DEPS_DEV_V1 q1: after the exclusion notice the agent kept the '>' names, but ranks 3-5 were still wrong; the pass had
  no exclusion notice.
- M1 (profile): no gain (0/21 on targets), no harm on controls.
- PANCANCER q1: icd_o_3_histology has no bracketed values (only histological_type has '[Discrepancy]'); the question's
  bracket clause does not point at the graded column, so no data check settles it.

Not significant at this size (targets 2/21 vs 4/21, Fisher p ~ 0.66).

## Confirmation, 10 trials per condition (tag `confirm`, after the keyword_scope fix: a share of >= 30% of the
## entity's linked rows must mention the keyword, free-text columns only)

| Question | probe-silent | forks (M2+M3) | answer-time notices sent |
|---|---|---|---|
| googlelocal q2 (as graded) | 1/10 | 1/10 | 3 |
| googlelocal q2 (grader's documented 50-character window) | 6/10 | 6/10 | |
| googlelocal q1 (control) | 10/10 | 10/10 | 0 |
| DEPS_DEV_V1 q1 | 0/10 | 0/10 | 2 |

No effect (11/30 vs 11/30, Fisher p = 1.0). The earlier 0/3 -> 2/3 on googlelocal q2 was variance: in this run 8/10
baseline answers already name J B Oriental Inc. The false positive on googlelocal q1 is gone.

Grader defect found: googlelocal q2's validate.py documents a 50-character window after each name but reads 10
characters, so a correct answer written as a table (name | gmap_id | rating) fails. Rescored with the documented
window, both conditions pass 6/10.
