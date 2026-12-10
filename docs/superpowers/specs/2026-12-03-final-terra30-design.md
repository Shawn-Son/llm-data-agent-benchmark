# Final study design: six methods on 30 DAB questions with gpt-5.6-terra (CSE 584)

Status: **v2** (2026-12-03): teammate methods rebuilt, N0 and GEN added, INT checker chosen. Sources: proposal "Execution-Based SQL Warnings" (Son, Zhang, Yang),
`docs/PROPOSAL.md` (VLDB methods), midpoint deck and `2026-11-30-midrun-intent-checks-design.md` (intent card),
"Experiments 1-4: Summary" (Yang, 2026-12-03), and all results in `results/`.

## 1. Decisions taken by the team

| # | Decision |
|---|---|
| D1 | Haiku budget is gone. All new runs use **gpt-5.6-terra** through the Codex harness of the terra baseline |
| D2 | The benchmark is reduced to **30 DAB questions** chosen to separate methods (Sec. 3) |
| D3 | **Baseline is not re-run**: the terra original run and run 1 are read on the 30 questions |
| D4 | **Prior-work methods** FDJ, DocETL, Text-to-SQL verification: 2 runs x 30 questions each |
| D5 | **Our method** (mid-run intent card) and **two teammate methods**: 2 runs x 30 questions each |
| D6 | Teammate methods: **derived tables** (fixed) and **data probes** (chosen here, Sec. 2.2) |
| D7 | terra cost is not a constraint |
| D8 | The report explains why each method was proposed and what its results show |

## 2. The six conditions

| Code | Method | Source | Information comes from | Acts | Agent sees |
|---|---|---|---|---|---|
| BL | baseline (reused) | - | - | - | task prompt |
| FDJ | featurized-decomposition join | Zeighami et al., VLDB 2026 | data, before the run | per dataset, before the sweep | join pairs / entity clusters + README in `./dabcheck_prep/` |
| DOC | DocETL code-first extraction + gleaning | Shankar et al., VLDB 2025 | data, before the run | per dataset, before the sweep | extracted values + README in `./dabcheck_prep/` |
| SQV | Text-to-SQL verification (RT + SE + cohort cards, AND) | Alrashed et al., VLDB 2026 | question and the agent's SQL | after the run | on a rejection, a second session with the warnings |
| INT | mid-run intent card (ours) | midpoint | the question | after each step | a warning when a step departs from the card |
| PRB | data probes (teammate) | Experiments 1-4, Sec. 2 | data, through the agent's own query | after a step, only if a harmless variant changes the result | the rows that differ |
| DER | derived tables (teammate) | Experiments 1-4, Sec. 3 | data, read and checked before the run | per dataset, before the sweep | an extra database + README |
| N0 | null hook (check) | - | - | logs only | footer only |
| GEN | generic note (control) | our proposal | none | at INT's would-warn steps | a fixed "re-check" note |

### 2.1 Why each method is in the study

- **FDJ, DOC, SQV**: each is the published method for one of the three failure mechanisms our trajectory review found
  (identifier joins, extraction, cohort/temporal). They are the prior-work reference.
- **INT**: our midpoint method. It moves the check into the run (prior work acts before or after it) but takes its
  information from the question only.
- **PRB**: the closest descendant of our original proposal (return what the database learns during execution as a
  warning, with probe queries only when something is suspicious). It carries evidence from the data.
- **DER**: moves the evidence before the run: messy columns are read once, checked on the data, and served as tables.

### 2.2 Why data probes and not "data profile + answer-time forks"

| | Data probes | Profile + forks |
|---|---|---|
| Carries evidence from the data | yes (the missed rows) | profile: facts without consequences; forks: no |
| Best case on record | music_brainz_20k q1 0/10 -> 10/10 | none confirmed |
| At ten trials | - | 11/30 vs 11/30 (no effect) |
| Generic, no per-dataset code | yes | yes |
| Adds a new contrast to the study | mid-run **evidence** vs INT's mid-run **reading**, same delivery hook | forks repeat INT's "another reading", which already failed |

Data probes is the only remaining candidate with a reproducible fix, and it pairs with INT so that timing and delivery
are held fixed while the information source changes. Profile + forks was tested to a null at ten trials.

### 2.3 Our implementation of the two teammate methods

The teammate's code is not used. Both methods are rebuilt from the idea in "Experiments 1-4" under the rules of this
study: one generic procedure for all datasets, nothing written for a question, no ground truth, and method LLM =
gpt-5.6-terra.

**PRB, data probes (deterministic, no LLM).** A PostToolUse hook on every command. It finds the SQL statements and
Python filters of the step (`dabcheck/midrun/steps.py`), resolves each to a SQL database of the task (sqlite, duckdb
or postgres through the job sockets; MongoDB is not probed), and runs one harmless variant per probe:

| Probe | Trigger in the step | Variant | Notice when |
|---|---|---|---|
| P1 spelling | `col = 'lit'` or `col IN (...)` on a text column (SQL or pandas) | values whose norm (lower case, letters and digits only) equals norm(lit) are added to the filter | the variant returns more rows; the notice lists the added values and their row counts |
| P2 join key | equi-join `a.k = b.k` in SQL | both sides normalized (norm, then leading zeros dropped from digit strings) | more distinct keys match; the notice gives both counts and 5 example pairs |
| P3 date text | text column compared with a date literal | values parsed as dates (`dateutil`, dayfirst=False) before comparing | some rows fall on the other side of the comparison; counts and 5 examples |
| P4 limit tie | `ORDER BY ... LIMIT k` | `LIMIT k+1` | row k+1 equals row k on the ORDER BY keys |

Each probe query has a 20 s timeout, the hook stops after 60 s, a (probe, column, literal) pair is reported once, and
at most 3 notices reach the agent per question (later ones are logged as would-notice). Notice text:
`DATA PROBE (step {n}): {finding}. This is evidence from the data, not an instruction; decide whether it matters for
the question.` P1 on pandas filters is the only path for agents that fetch rows and filter in Python.

**DER, derived tables (generic program search with terra).** Built once per dataset before the sweep:

1. Profile every text column of the SQL databases and MongoDB collections on a 2,000-value sample. A column is a
   candidate when (a) at least 30% of values contain a number inside other text (mean length > 15), (b) it is a join
   key whose distinct-value overlap with another table's column rises by at least 10 points after normalization
   (P2's norm), or (c) at least 30% of values parse as dates but fewer than 90% are ISO.
2. Program search: terra sees the column name, the database description (not the hints) and 30 sample values, and
   writes `def read(value: str) -> dict` with typed fields. The reader runs on all values in a subprocess with a
   time limit.
3. Check on the data: coverage (share of rows with all fields non-null) >= 0.5; for numbers, the digits of the
   extracted value occur in the source text; terra judges 30 random rows and precision must be >= 0.95. Up to three
   rounds; failing rows go back to terra. A column that never passes is left out and listed in the README.
4. Output `derived.sqlite`: one table per accepted column (source row id, source value, derived fields) and, for
   key columns, a canonical-key table; README per table with how it was made, coverage, judged precision and caveats.
   Staged read-only at `./derived/` with a prompt note in the style of FDJ / DOC.

No question text, hint, answer or validator is read. DER differs from DOC in two ways: DOC works on columns a person
named (`dabcheck/specs.py`) and maps unparsed rows with an LLM row by row; DER finds columns itself and delivers only
programs that passed a check on the data.

### 2.4 Hypotheses (fixed before any run)

- **H1 (evidence vs reading).** Methods that show the agent evidence from the data (FDJ, DOC, PRB, DER) fix more of
  their target questions, given that they reached the run, than methods that offer another reading of the question
  (SQV, INT).
- **H2 (harm).** No method turns more baseline-right runs wrong than the baseline's own run-to-run disagreement.
- **H3 (overall).** No method is expected to move total accuracy on 30 questions beyond noise; this is reported, not
  claimed.

## 3. The 30 questions

Rule (`experiments/select30.py`, output `docs/final30_questions.json`, seed 0):

1. **Exclude** questions whose grade does not measure the answer: DEPS_DEV_V1 q1 (unscored in terra run 1), validator
   false negatives from the failure review (PATENTS q3, googlelocal q3, cve q5, civic_unstructured q3, q7), ground
   truth the data cannot reproduce (GITHUB_REPOS q1, agnews q1-q4).
2. **Keep** questions Haiku answered right in 1-8 of its 10 recorded runs (baselines 1-2, fdj, docetl, sqlverify,
   midrun B/M/G/P/S).
3. **Rank** by p(1 - p); at most 4 per dataset; ties by sha256(seed:dataset:q). Take the first 30.

**No terra outcome is used.** The terra baseline is reused on these questions; picking questions where terra failed
would make any re-run look better by regression to the mean.

Result: 34 eligible, 30 chosen (not chosen: cve q1, krama q10, crmarenapro q12, usaspending q6). The terra baseline
gets **27 of 60** runs right on them (original 13, run 1 14; the two runs disagree on 3 questions), so there is room
to gain and to lose.

| Dataset | Questions | | Dataset | Questions |
|---|---|---|---|---|
| civic_unstructured | q2, q4, q6, q10 | | DEPS_DEV_V1 | q2 |
| crmarenapro | q2, q4, q7, q13 | | GITHUB_REPOS | q3 |
| cve | q6, q7, q9, q10 | | PATENTS | q2 |
| imdb | q6, q8, q9, q10 | | music_brainz_20k | q1 |
| krama | q4, q6, q7, q8 | | stockmarket | q4 |
| usaspending | q2, q4, q5, q8 | | yelp | q4 |

### 3.1 Target sets (fixed now, from the failure-review labels of either model)

| Set | Questions | Target of |
|---|---|---|
| R: data representation (joins, extraction) | civic q6, cve q6, q9, q10, music_brainz q1, DEPS q2, usaspending q2, q5, q8 (9) | FDJ, DOC, PRB, DER |
| Q: question reading (cohort, temporal, semantic) | civic q2, q4, q6, q10, crmarenapro q2, q7, q13, imdb q6, q9, krama q4, q6, stockmarket q4 (12) | SQV, INT |
| U: no label | GITHUB q3, PATENTS q2, crmarenapro q4, cve q7, imdb q8, q10, krama q7, q8, usaspending q4, yelp q4 (10) | none (harm) |

civic q6 is in R and Q. Questions used to develop a method are flagged and reported with and without them:
DEPS q2, cve q9, krama q4 (DER), music_brainz q1 (PRB), and the midrun dev datasets (GITHUB, PATENTS, imdb,
stockmarket, yelp) for INT.

## 4. One harness for every condition

Everything runs through `native104.py --harness codex`, the harness of the terra baseline: Codex CLI **0.166.0**
(binary sha256 `b8a11fedf24b...`, checked today on Great Lakes, same as run 1), U-M GPT Toolkit, gpt-5.6-terra,
unix-proxy-v2 sandbox, original prompt (description + hints), unchanged validators, 90 min per task, 6 concurrent.
A condition differs from the baseline only by the method's inputs and hooks.

| Piece | Change |
|---|---|
| `native104.py` | `--method n0|fdj|doc|sqv|int|gen|prb|der` allowed with `--harness codex`; `--questions docs/final30_questions.json`; tag `terra-final30-<code>/trialN` |
| `dabcheck/llm.py` | add an OpenAI Responses backend (toolkit URL, `~/.config/dab/key`); every LLM call inside a method uses gpt-5.6-terra (same rule as November: method LLM = agent model) |
| FDJ, DOC prep | re-run `dabcheck.prep` with terra; outputs staged with the existing `stage_prep` |
| SQV | `verify_run` reads Codex `command_execution` events instead of Claude stream-json; round 2 is a second `codex exec` with the existing round-2 prompt |
| INT, PRB | Codex `hooks` feature (stable, on by default in 0.166.0; PostToolUse with `additionalContext`) configured in the task's `CODEX_HOME`; `dabcheck/midrun/hook.py` gets a Codex payload adapter; INT uses checker v2 frozen before the run; PRB (`dabcheck/probes/`) runs behind the same hook; N0 and GEN use the same hook |
| DER | `dabcheck/derived/` builds `derived.sqlite` + README per dataset with terra (Sec. 2.3); staged like `stage_prep` |
| Scheduling | blocks of questions; each block runs all six methods in a seeded random order, so date drift is spread over methods |

Pilot before the sweep (questions outside the 30): each method on 2 questions; the hook fires on every command in
Codex; the hook runs outside the sandbox with database access; staged files are readable and the method's outputs
reach the agent; no method can read the validator or the condition name. Go/no-go list as in `docs/midrun/go-no-go.md`.

## 5. Analysis plan (fixed before trial 1)

Unit: question. For method m, s_m(q) = runs right out of 2; baseline s_BL(q) from the original run and run 1.

1. **Primary per method:** paired difference d(q) = s_m(q) - s_BL(q) over the 30 questions; exact sign-flip test;
   Holm over the six methods. Report the questions improved / worsened, not only the total.
2. **Target vs non-target:** the same on the method's target set (Sec. 3.1) and on U (harm).
3. **Mechanism funnel per method** (the main evidence for H1): reach (method acted in the run) -> uptake (agent used
   the output or acknowledged the warning; trace rule + keyword pass, a sample read by hand) -> fix (wrong -> right on
   targeted questions) -> harm (right -> wrong).
4. **H1 test:** fix rate given reach, evidence methods pooled vs reading methods pooled, on their own target sets.
5. **Noise floor:** baseline runs disagree on 3 of 30 questions; a method that changes fewer questions than that in
   one direction is not reported as an effect.
6. **Secondary:** strict re-grade of the last answer line (lenient validators: krama q7, crmarenapro q7, cve q9,
   usaspending q8 had false passes), cost and latency per method, development questions removed.

Power: with 30 questions and 2 runs only large effects are detectable. The report leads with the per-question
fixes and the mechanism funnel, and states plainly whether totals moved.

## 6. Threats and mitigations

| Threat | Mitigation |
|---|---|
| Baseline from November, methods from December (toolkit model may have changed) | same Codex binary; the null run N0 (Sec. 7) was dropped in the scope change (Sec. 8), so date drift is not measured and is stated as a limitation |
| Selection on the outcome | selection uses no terra outcome (Sec. 3) |
| Methods tuned on the same questions | development questions flagged and reported separately |
| Method LLM changes from Haiku to terra | stated as a deviation; November Haiku results stay as "different model" |
| Hooks in Codex behave differently from Claude Code | pilot checks; hook payloads logged per step |
| Our PRB / DER differ from the teammate's versions | described in Sec. 2.3; the report compares with the teammate's numbers only qualitatively |

## 7. Added controls (decided 2026-12-03; both dropped in the scope change of 2026-12-04, Sec. 8)

- **N0, null hook (1 x 30), run first.** The hook is installed and logs every step but delivers nothing; the task
  prompt carries the same footer as INT, GEN and PRB. N0 vs BL measures harness change, footer and date drift
  together. It is a check, not a new baseline: claims still use BL, and N0 is reported beside every comparison.
- **GEN, generic note (2 x 30).** The v2 generic text (`G_TEXT` in `dabcheck/midrun/warn2.py`) at the steps where
  INT's checker would warn. The key control of our original proposal: content or a second look?

Hooked conditions (N0, INT, GEN, PRB) share one prompt footer: `NOTES: Tool results may be followed by a note from an
automatic checker. The checker can be wrong: consider each note, then follow the question. Give one final answer, in
the form the question asks for.`

Runs: 6 methods x 2 x 30 + N0 30 + GEN 60 = **450 sessions** (superseded by the scope change, Sec. 8: 6 x 1 x 30 = 180).

## 8. Decisions on the former open items

1. Teammate methods: rebuilt by us (Sec. 2.3).
2. INT uses **checker v2** with terra. Its replay gate runs on the recorded terra runs of the 74 questions outside the
   30 (gate: would-warns per right run, median <= 2). If it fails after two iterations, v1 (`midrun-freeze` rules)
   runs instead. Cards and checker are frozen before the first study session (phase A; N0 was dropped, Sec. 8).
3. N0 and GEN were in (Sec. 7); the scope change below drops both.

### Scope change 2026-12-04 (budget)

The toolkit budget is tight, so the study is cut. This replaces the trial counts in Sec. 5 and item 3 above. Nothing
else changes: harness, isolation, conditions, cards and the frozen checker stay as they are.

1. **Six methods x 1 run.** Each method runs once on the 30 questions: 180 sessions.
   - Phase A runs first: INT, PRB, DER.
   - Phase B starts only after every phase-A job has ended: FDJ, DOC, SQV.
   - Each phase keeps the seeded blocks (5 x 6 questions, the codes in random order inside a block), 6 sessions at a
     time and 2 jobs at a time (`final30.py`, PHASES/PLAN).
   - Phase-B jobs depend `afterany` on phase A. A failed phase-A block is flagged by its watcher marker and by
     finalize; it does not stall phase B.
2. **N0 and GEN are dropped.** The null-hook control and the generic-warning control are not run. Their questions
   (Sec. 7) remain unanswered.
3. **FDJ on cve has no joins.** The cve FDJ joins were not built (budget), so FDJ sessions on cve get the baseline
   prompt (no staged files). Report FDJ's cve questions separately as "no treatment".
4. **Spend stop.**
   - `final30.py submit --cap-usd X` (also `pilot`): before each session the runner sums the study's spend from the
     files on disk, so all concurrent jobs share one total. The sum has three parts:
     - Codex usage at the nominal terra price, with cached input counted at the full price;
     - the SQV verifier and checker ledgers;
     - a reserve for each running session.
   - It starts no session once the total reaches the cap, and writes the `SPEND_STOP` marker. Sessions not run are
     reported as missing, not as wrong.
   - `final30.py spend` prints the total per phase and per code.
5. **Analysis.** It keeps the Sec. 5 structure, with s_m(q) in {0,1} (one run) and baseline s_BL(q) in {0,1,2} (the
   original terra run and run 1).
   - Per question, the comparison is "method right" against the baseline right-rate s_BL(q)/2.
   - Primary test: d(q) = 2*s_m(q) - s_BL(q), in {-2..2}, with the exact sign-flip test over the 30 questions and
     Holm over the six methods.
   - The funnel (reach -> uptake -> fix -> harm) is per run as before.
6. **Power.** One run per method cannot separate a method effect from run-to-run noise on a single question (the
   baseline runs disagree on 3 of 30). Only large effects are detectable. The report leads with per-question fixes and
   harms and the mechanism funnel, and says so.
