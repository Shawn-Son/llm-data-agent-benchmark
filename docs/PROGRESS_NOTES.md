# Progress notes since the midpoint: from the intent card to data-grounded checks

For the team (Minhyeok, Kevin). This is a working write-up, not the final report. It covers what I tried after the
midpoint, in order:

- why the intent-card method we presented did not work;
- what I replaced it with, step by step;
- what each step achieved, and why none of it moved overall accuracy.

Every number comes from a file in this branch (listed at the end).

Setup throughout: Claude Haiku 5.5 as the agent inside Claude Code, on DataAgentBench (101 of the 104 questions scored),
three trials per question and condition unless stated. Claude Sonnet 5.5 under the same harness serves as a reference.
Since 2026-12-01 there has been no API credit, so the later steps (5-8) were validated offline only.

## TL;DR

1. **The card method did not work.**
   - Its warnings fired on right runs almost as often as on wrong ones: 19% against 24%.
   - It could not see failures that live in the data (extraction, joins).
   - Agents kept their own reading when warned.
2. **I rebuilt the checks around the data.** They now re-run the agent's own query with one thing changed, or show the
   agent values read out of the data.
   - This fixes targeted questions reproducibly: music_brainz q1 went from 0/10 to 10/10 and DEPS q2 from 1/5 to 10/10.
   - It does not move overall accuracy beyond noise.
3. **Overall accuracy does not move, for four reasons:**
   - Only about 15 of Haiku's 34 failing questions are fixable at all. The rest are benchmark or ground-truth problems.
   - The gains come mostly from code written for one dataset.
   - Notices are often ignored, and false notices make agents change right answers.
   - Three trials per question are too few to see small effects.
4. **The method does not transfer to other benchmarks.** Offline checks on KramaBench and BIRD show it either finds little
   to check (pandas code) or little to fix (clean data), and the data profile raises harmful false alarms.

## 1. Where we were at the midpoint

The method we presented (`dabcheck/stepcheck/card.py`, `check.py`) had three steps:

1. **Card:** before the agent starts, an LLM writes an intent card from the question. The card records the population,
   date field, window, as-of rule, aggregate and rank. Where the question allows two readings, it records a "fork"
   (e.g. CreatedDate or CompanySignedDate).
2. **Check:** after each SQL or Python step, compare the step with the one card field it touches.
3. **Warn:** at that step, before the answer, tell the agent about a conflict, a fork or something missing.

## 2. Why the card method did not work

### Evidence

- **Warnings do not separate wrong runs from right ones.** Offline replay of 162 recorded runs of 54 questions
  (`experiments/results/stepcheck_replay_pilot.md`):

  | Checker | Wrong runs with a warning | Right runs with a warning |
  |---|---|---|
  | rules | 13 / 55 (24%) | 20 / 107 (19%) |
  | rules + LLM judge | 21 / 55 (38%) | 33 / 107 (31%) |

- **Whole failure categories were invisible to it.** The rules covered none of the wrong runs labelled TEXT_EXTRACTION
  (0 / 9), WRONG_JOIN (0 / 4) or WRONG_DATA_SOURCE (0 / 3). A regex that reads "30,522 forks" as 522, or keys written two
  ways, cannot be seen from the question text.

- **Fork notices were sent and ignored.**
  - crmarenapro q12 is our own midpoint example. The CreatedDate / CompanySignedDate notice was sent in every session,
    and the agents answered with CreatedDate anyway: 0/3 with notices, against 0/3 and 1/3 without, over two rounds
    (`live_probe_round1.md`, `live_probe_round2.md`).
  - Answer-time forks, tried later with ten trials, moved nothing: googlelocal q2 1/10 vs 1/10, and DEPS q1 0/10 vs 0/10
    (`live_small_validation.md`).

- **Absence reminders fired on correct runs.**
  - "No step applies the period" fired on imdb q6 and q10 sessions that had applied it through `production_year`.
  - The agents spent turns defending right answers. The window, as_of, rank and aggregate rules had to be muted
    (`replay_derived.md`; `FULL_MUTE` in `experiments/live_probe.py`).

- **Checking the wording of the final answer hurt.** The probe-answer condition scored 12/24, against 16/24 silent and
  18/24 with step warnings alone. On imdb q6 it went from 3/3 to 0/3: agents changed right answers.

### Why

1. **The card adds no information.** It is another model's reading of the same question. Where card and agent disagree,
   the question is usually ambiguous, and the ground truth can side with either reading.
2. **It checks the plan, not the data.** Most consistent failures come from what the data look like, and the question
   does not reveal it.
3. **A warning without evidence is easy to dismiss.** "The card says CompanySignedDate" gives the agent nothing to look
   at. Agents restated their reading and kept it.

So I moved the checks from the question to the data.

## 3. Step 1: counterfactual data probes, tested live

**What:** I wrote probes (`dabcheck/stepcheck/probe.py`) that re-run the agent's own statement with one change, and
report only if the result changes:

- the join on canonical keys (`'#'`, spaces, case, embedded ids);
- the filter literal grounded in the column's real values (near spellings, the value as an item of a list);
- dates parsed before comparing;
- the LIMIT removed;
- the keyword searched in linked text.

Python steps (pandas filters, merges, date predicates) are emulated from the code. The notice carries the evidence, for
example "4 rows hold 'GetMe Bodied' and your filter misses them".

**Result (live, `live_probe_round{1,2,3}.md`):**

- music_brainz q1 went from 0/10 silent to 10/10 with notices. The probe finds the record the filter missed, and the
  agent adds it.
- Overall the gains were small: 18/24 vs 16/24 in round 2, and 14/16 vs 11/16 in round 3.

**Why it did not go further:**

- Few questions have a defect of the kind a probe can find in a statement.
- Fork-type notices were still ignored (crmarenapro q12).

## 4. Step 2: derived tables

**What:** I gave the agent an extra database of values a program search read out of the data and checked
(`dabcheck/derive.py` for generic tables, `experiments/derive_tables.py` for tables written for one dataset):

- fork counts parsed from prose (DEPS);
- decoded CVE keys (cve);
- report counts and sample labels (krama);
- business categories (yelp).

**Result (live, against the silent baseline on the same questions):**

| Condition | Questions | Gain (questions) |
|---|---|---|
| tools (tables written for one dataset) | 10 | +2.67 |
| derived (generic tables) | 69 | +1.60 |

DEPS q2 went from 1/5 to 10/10, cve q9 from 1/3 to 3/3, imdb q6 and bookreview q2 from 1/3 to 3/3.

**Why it did not go further:**

- The large effects come from tables written for one dataset, which do not exist for a new one.
- The generic tables give about +2 points over 69 questions, which is not significant.

## 5. Step 3: data profile and answer-time forks

**What:**

- **M1, profile:** before the question, the agent sees what each column looks like: placeholders, mixed spellings and
  numbers written as text (`dabcheck/profile.py`).
- **M2 + M3, answer-time forks:** fork notices are held back and sent only if the final answer rests on that reading
  and the other reading would change it (`answer_fork` in `check.py`).

**Result (`live_small_validation.md`):**

| Group | probe-silent | profile | forks | all |
|---|---|---|---|---|
| 7 target questions | 2/21 | 0/21 | 4/21 | 4/21 |
| 7 controls | 21/21 | 21/21 | 20/21 | 20/21 |

Confirmed with ten trials on the questions that improved: 11/30 vs 11/30 (Fisher p = 1.0). The 0/3 to 2/3 on
googlelocal q2 had been variance.

**Why it did not work:**

- Agents did not act on the profile.
- The fork notices were again kept or overridden.
- One false keyword notice on a control (googlelocal q1) cost a pass in each of two conditions, until the rule was
  fixed.

## 6. Step 4: why nothing moves the aggregate (failure taxonomy with Sonnet)

To understand the ceiling, I ran Sonnet 5.5 on all questions as a reference. Then I classified every question Haiku
fails (`experiments/failure_taxonomy.py`, `results/failure_taxonomy.md`):

| Class | Questions | Meaning |
|---|---|---|
| Haiku passes | 67 | |
| benchmark | 10 | data, ground truth or grader defect (usaspending amounts as prose; a grader that reads 10 characters, not 50) |
| shared | 9 | Sonnet fails with the same values |
| capability | 8 | Sonnet passes |
| beyond both | 7 | neither (6 are cve) |

Pass@1 at baseline is 0.663 for Haiku and 0.730 for Sonnet.

Other findings:

- **Most failures are silent.** 83 failed Haiku sessions answered wrong, and 19 abstained.
- **Reading the shared class against the data found more ground-truth problems:**
  - PANCANCER q1 groups by ICD-O codes, while the question's wording fits the type names.
  - crmarenapro q2 names a policy article the quote does not break as the data are written.
  - DEPS q1 ranks dependency paths as packages.
  - civic q9 is graded as passing although every answer says "none".

**Consequence:** only about 15 of the 34 failing questions are fixable. Fixing all of them gives about 0.81. Realistic
fixes on a few questions are inside the noise: the two original baseline trials disagree on 15 questions, and with
three trials a one-trial change is worth 0.33 questions.

## 7. Step 5 (offline): cve key decoding

**What:**

- I added two key encodings the decoder missed: the sum of two parts written in base 36, and a check digit.
- I added training pairs mined from the descriptions table, whose reference URLs often name the CVE.

**Result (`cve_keysearch_desc.json`):**

- Held-out accuracy went from 390 to 423 of 456 (85.5% to 92.8%).
- Unreadable KEV keys fell from 96 to 14.
- Answers computed from the decoded keys: q8 is now exact (58). q1 (3 vs 4), q3 (1281 vs 1262) and q9 (10 vs 8) are
  still off.

**Why it is not enough:** the remaining errors are ambiguous strings, where an inserted noise fragment swallows digits.
Count questions over the join need nearly every key right, so 93% still gives wrong answers.

## 8. Step 6 (offline): civic traps, profile rules, civic derived tables

**What:** reading the shared civic sessions (q2-q7, q10) found three silent traps that both models fall into:

1. **Name variants.** One project is funded under several names (FEMA / CalOES suffixes, a leading year, a typo). But
   `citywide_guardrail_replacement` and `guardrail_replacement_citywide` are two different projects.
2. **A stale report date.** Report rid_0010 is headed 2021-10-27 but reports a 2022-01-20 meeting as past. Sorting by
   the header date changes the "most recent report".
3. **Renames between reports.** One roof project is listed under two names whose descriptions match.

**What I built:**

- Two profile rules, generic and data-only: name variants, and documents whose text reports later events as past.
  - Checked on all 17 DAB datasets (`profile_rules_check.txt`): the stale-document rule fires only on civic rid_0010.
  - The name-variant rule also fires on a few columns of agnews, crmarenapro and krama, one of them a false alarm (job
    titles).
- civic derived tables: report dates corrected, project keys over variants and renames, with the evidence for each.

**Result (offline):** computing from the derived tables alone gives q2, q3, q7, q8 and q10 exactly. Baseline Haiku
fails q2, q3, q7 and q10. q5 and q6 stay off, because the 2023 reports have no descriptions, so renames there cannot be
seen.

**Why it may not help:**

- It is untested live.
- The civic tables are written for one dataset.
- In an earlier run, the agent rejected a precomputed civic cluster file ("merges genuinely different projects").

## 9. Step 7 (offline): group-by column fork

**What:** at answer time, if the answer's group labels are values of one column, and a sibling column with a similar
name splits the same rows more finely, the agent is told. One example is `histological_type` against
`icd_o_3_histology` in PANCANCER q1. No notice is sent when the question's wording names one of the columns
(`group_column` in `probe.py`).

**Result (`group_column.md`):** over 617 recorded baseline answers, it fires on 8, all of them PANCANCER q1 (failing),
and on none of the other 609.

**Why it may not help:** it is a fork notice, and fork notices have been ignored so far (Section 2). The ground truth
there is itself one of two defensible readings.

## 10. Step 8 (offline): does it generalize? KramaBench and BIRD

I froze the method first: the checker code was hashed before either benchmark was opened, and I did not change it.

Without an agent, I replayed each benchmark's reference solutions through the checker. A warning on a correct reference
is a false alarm. I also profiled every table the tasks read.

|  | DAB | KramaBench (104 tasks) | BIRD Mini-Dev (500) |
|---|---|---|---|
| Agent interface | SQL + Python | pandas over files | SQL |
| Probe checks on references | (live) | 19 | about 900 |
| Warnings on references | low | 0 tasks | 8 questions (1.7%) |
| Traps in the data | many (injected) | some (real messy files) | few (the evidence spells out literals) |
| Profile false alarms | moderate | many | many, some harmful |

KramaBench (`kramabench_offline.md`):

- DAB's krama reuses five of its six domains; only archeology is unseen.
- The probes rarely find anything to check: the references read files with pandas, so columns cannot be traced to a
  table.
- The profile finds real traps: a `'Mean'` row inside a `Year` column, `'White'` next to `' White'`, and `'4 or 5'` in a
  rank column.

BIRD (`bird_offline.md`):

- **The 8 warnings split three ways:**
  - Three point at plausible gaps in the gold SQL (`types = 'Creature'` misses `'Artifact,Creature'`).
  - Four contradict BIRD's evidence string, which fixes the literal.
  - One is a group_column false alarm on an id column.
- **The profile calls meaningful values placeholders:** `'-'` is a negative test result, `'na'` is sodium, and `'NA'` is
  Namibia. It also reads `country` as a quantity column, because the name contains "count".
- **28 questions were not checked:** their gold SQL uses `IIF`, which our SQLite build lacks.

**Why it would not transfer:** the method needs SQL-shaped steps and messy data at once, and only DAB has both.
KramaBench has the messy data but pandas steps. BIRD has SQL steps but clean data.

## 11. Where this leaves us

What the evidence supports:

1. Silent failures dominate, and a large share of DAB "failures" are benchmark or ground-truth problems.
2. A check that restates the question (the card) does not help.
3. Checks that bring evidence from the data fix the failures they target, reproducibly. Their reach is narrow, and most
   of it comes from code written for one dataset.

What it does not support: an aggregate accuracy gain, on DAB or predicted elsewhere.

Not done yet:

- Live runs of steps 5-8 (no API credit).
- An agent run on KramaBench archeology.
- A v2 with the fixes found in step 8. This includes deferring to evidence strings, placeholders judged in context,
  skipping key-like columns, `IIF`, and tracing pandas file reads to tables. Once KramaBench and BIRD have been looked
  at, they no longer count as unseen tests for a v2.

Disclosure: to confirm civic q2, I opened that question's grader file (`validate.py`), which lists the project's name
variants. The merging rule had already been derived from the funding table. No other grader or ground-truth file was
used to build anything.

## Files

| Step | Code | Results |
|---|---|---|
| Card replay | `experiments/exp_stepcheck_replay.py` | `experiments/results/stepcheck_replay_pilot.md` |
| Live probe rounds | `experiments/live_probe.py` | `experiments/results/live_probe_round{1,2,3}.md`, `live_derived.md` |
| Profile / forks validation | `experiments/live_probe.py` (profile, forks, all) | `experiments/results/live_small_validation.md` |
| Offline replay of live sessions | `experiments/replay_live_steps.py` | `experiments/results/replay_derived.md` |
| Failure taxonomy | `experiments/failure_taxonomy.py` | `experiments/results/failure_taxonomy.md` |
| cve decoder | `dabcheck/keysearch.py`, `experiments/exp_cve_keysearch.py` | `experiments/results/cve_keysearch*.json` |
| Profile rules | `dabcheck/profile.py`, `experiments/profile_rules_check.py` | `experiments/results/profile_rules_check.txt` |
| civic derived tables | `experiments/derive_tables.py civic_unstructured` | README in `~/dab-live/derived/civic_unstructured/` |
| group_column fork | `dabcheck/stepcheck/probe.py`, `experiments/exp_group_column.py` | `experiments/results/group_column.md` |
| KramaBench | `experiments/kramabench_adapter.py`, `experiments/exp_kramabench_offline.py` | `experiments/results/kramabench_offline.md` |
| BIRD Mini-Dev | `experiments/exp_bird_offline.py` | `experiments/results/bird_offline.md` |
