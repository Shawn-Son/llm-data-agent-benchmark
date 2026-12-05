# Experiment plan (from 2026-12-04)

Goal: a method that beats the Haiku baseline on DataAgentBench (pass@1 0.663 over 101 questions) and holds up when
checked. Agent: Claude Haiku 5.5. Baseline attempts: `runs-derived/probe-silent`, trials 1-3.

## Result so far

Adjudication of disagreeing attempts: three attempts per question; where their final answers differ (judged from the
answers alone), one more session at high reasoning effort reads the three attempts, checks the point of divergence on
the data and answers. Tables: `experiments/results/final_*.md`, `replication.md`; write-up for the team: `docs/report/report.pdf`.

| Setting | one attempt | pipeline | difference | up / down | sign test p |
|---|---|---|---|---|---|
| DAB, attempts 1-3 (101 questions; developed here) | 0.663 | 0.713 | +0.050 | 15 / 4 | 0.019 |
| DAB, attempts 4-6, early-stopping form (not used in development) | 0.614 | 0.670 | +0.056 | 13 / 3 | 0.021 |
| DAB, diverse attempts (baseline + SQL-first + pandas-first) | 0.657 | 0.706 | +0.050 | 17 / 4 | 0.007 |
| KramaBench (104 tasks; unchanged pipeline) | 0.696 | 0.715 | +0.019 | 9 / 4 | 0.27 |
| DAB + KramaBench (205) | 0.680 | 0.714 | +0.034 | 24 / 8 | 0.007 |

Controls: vote over 3 gives +0.005 on DAB and +0.037 on KramaBench (+0.021 pooled, p = 0.05); vote over 5 gives +0.009 on
DAB; a fourth attempt at high effort without adjudication +0.020; a third attempt without adjudication on fresh
attempts +0.020. The five baseline trials on DAB score 0.653, 0.653, 0.683, 0.584, 0.644 (mean 0.644).

## Done

| # | Experiment | Result |
|---|---|---|
| 1 | Adjudication, 101 questions, 3 trials (`runs-adj1`) | 0.693 vs 0.663 |
| 2 | Shared notes (`runs-notes1`) | 0.683 vs 0.663, one trial, inside noise |
| 3 | Agreement as an alarm; early stopping (offline, `results/stability_adj1.md`) | accuracy 0.79 when attempts agree, 0.47 when not |
| 4 | Checklist prompt, 2 trials (`runs-check1`) | 0.639 vs 0.663; lowers questions the baseline always gets right (0.90); dropped |
| 5 | SQL-first and pandas-first attempts (`runs-style1`) | 0.644 and 0.673; any-of-3 over diverse attempts 0.752, the same as over three same-prompt attempts |
| 6 | Baseline at high reasoning effort, 2 trials (`runs-efforthigh`, 201 sessions) | 0.658 vs 0.663; 12 questions up, 15 down; no gain for a single attempt |
| 7 | Adjudication at high effort (`runs-adjhi`) and with evidence probes (`runs-adjprobe`), 40 questions, 3 trials | high effort 0.713 (p = 0.019); probes 0.696, no gain over plain adjudication (0.693) |
| 15 | Adjudication with the dataset's derived tables (`runs-adjtools`; 39 questions of 5 datasets, every question adjudicated, 3 trials) | 0.735 vs baseline 0.598 and plain adjudication 0.632 on the same questions; civic 0.57 vs 0.37, cve 0.53 vs 0.30; 11 up, 4 down against the baseline (p = 0.12). Reported apart: the tables are written per dataset |
| 9 | Adjudication over diverse attempts (baseline + SQL-first + pandas-first; `runs-adjdiv`, high effort, 45 disagreeing questions, 3 trials) | 0.706 vs 0.657 for one of those attempts (17 up, 4 down, p = 0.007); the same gain as over same-prompt attempts (0.713 vs 0.663), so diversity of prompts adds nothing, and the gain holds on a second set of attempts (two of the three are other sessions) |
| 10 | Agreement alarm on the Sonnet runs (offline) | Sonnet: accuracy 0.87 when its attempts agree, 0.55 when not; 72% of wrong answers flagged (Haiku: 62%) |

## Finished since the first version of this plan

| # | Experiment | Result |
|---|---|---|
| 8 | Baseline trials 4-5 (three timed-out imdb sessions rerun; the originals are kept in `dab-live/timeouts-base45`) | 0.584 and 0.644; vote over 5: 0.652 against a five-trial mean of 0.644 |
| 9 | Adjudication over diverse attempts (`runs-adjdiv`) | 0.706 vs 0.657; the same gain as with same-prompt attempts |
| 12 | Replication on fresh attempts (`runs-adjrep`, trials 4-6, early-stopping form) | 0.670 vs 0.614 |
| 13 | KramaBench with the unchanged pipeline (`krama-live`; grader `experiments/krama_grade.py`) | adjudication 0.715, vote 0.732, one attempt 0.696 |
| 15b | Derived tables without adjudication (`runs-tools2`, the 39 questions of item 15) | 0.684; adjudication alone 0.632; both 0.735; baseline 0.598 |

## To add

| # | Experiment | Why | Cost |
|---|---|---|---|
| 11 | Clarification: where attempts diverge on the reading of the question, ask one question and answer with the reply (reply simulated from the ground-truth reading; reported separately) | The part adjudication cannot fix; AmbiSQL detects ambiguity from the prompt only | about $2 |
| 14 | Sufficiency check inside a session (as in DS-STAR) | Reported to help on DABStep; risk of changing right answers, as the checklist does | about $3; last |

Not planned: Sonnet as adjudicator or Sonnet attempts (cost; the recorded Sonnet baseline, 0.730, serves as the
reference), pairwise selection (CHASE-SQL reports 58% pairwise accuracy without fine-tuning), intent card, profile,
fork notices.

## Final table (what the report needs)

Per policy: pass@1 with a bootstrap interval over questions, cost per question, and the split into questions whose
attempts agree and disagree. Policies: one attempt; vote over 3 and over 5; adjudication; early stopping; the recorded
Sonnet baseline. Both on all 101 questions and without the 10 questions with known benchmark defects.
