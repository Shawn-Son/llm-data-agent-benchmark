# final30: design of the remaining runs (2026-12-04)

Status at writing: phase A ran 68 of 90 sessions (INT 23, PRB 22, DER 23 completed). 22 sessions ended with
`runtime_error` because the second toolkit key reached its usage limit (HTTP 412, code 04). Those sessions used no tokens.
Phase B did not run: the scratch fileset hit its file-count quota (Codex plugin cache, about 5,500 files per session),
which has since been cleaned. Spend so far: $41.0 nominal (agent $40.3, method LLM $0.7).

## 1. What stays fixed

- Agent, harness, prompts, validators, cards, prep outputs: as tagged `final30-freeze` (b739711).
- Baseline BL = the two November terra runs on the 30 questions (unchanged, pre-registered).
- The 68 finished phase A sessions are kept as they are.

## 2. Shared base run (the cost saving)

Three conditions give the agent exactly the baseline prompt and harness on some questions:

| Condition | Prompt and harness equal to the baseline when |
|---|---|
| SQV | always in round 1 (the verifier acts after the agent's answer; `task_prompt` adds nothing for sqv) |
| FDJ | the dataset has no FDJ output staged (no note, no files) |
| DOC | the dataset has no DocETL output staged |

So one **base** run per question (baseline prompt, no hook, no staged files) serves all three there:

| Result | Taken from |
|---|---|
| SQV round 1, all 30 questions | base run |
| SQV final answer | base answer, or the round-2 answer when the verifier rejects |
| FDJ, 22 questions without FDJ output | base run |
| FDJ, 8 questions with FDJ output | own FDJ run |
| DOC, 21 questions without DocETL output | base run |
| DOC, 9 questions with DocETL output | own DOC run |

Reach sets are fixed now from the prep MANIFESTs, not from any result:

- FDJ (8): civic_unstructured q2, q4, q6, q10 (`funding_project_names`); usaspending q2, q4, q5, q8
  (`amounts_to_contracts`, `documents_to_contracts`).
- DOC (9): DEPS_DEV_V1 q2 (`project_metrics`); usaspending q2, q4, q5, q8 (`award_amounts` partial,
  `recipient_totals`, `agency_totals`); cve q6, q7, q9, q10 (`cvss_scores`).

## 3. Code changes before running (no API cost)

1. Delete `client/.tmp/plugins` when each session ends (Codex cache; the agent's run is unchanged).
2. New run kind `base`: baseline prompt, no hook, no staging, opaque folder like the others.
3. `sqv` becomes a post-step on the base run: the verifier reads the base run's events; round 2 runs only on rejection,
   in its own folder, starting from the same work state as the existing round-2 code.
4. `fdj` and `doc` run only on their reach sets; finalize fills the other questions from the base run and marks them
   `source: base`.
5. Preflight check: for every question outside a reach set, the rendered FDJ/DOC prompt must equal the base prompt
   byte for byte; if not, that question needs its own run.
6. Tests for 2-5, one review, then the run.

## 4. Run order and cost (nominal, $0.40 per session measured in phase A)

| Step | Sessions | Cost |
|---|---|---|
| 0. Mini pilot: 1 base session + SQV post-step on a non-study question | 1-2 | $1 |
| 1. Phase A reruns (INT 7, PRB 8, DER 7): our methods first | 22 | $9 |
| 2. Base run on 30 questions | 30 | $12 |
| 3. SQV post-step on the 30 base runs (verifier + round 2 on rejections, ~20%) | ~6 | $3 |
| 4. FDJ on 8 + DOC on 9 | 17 | $7 |
| **Total** | **~76** | **~$32** |

Spend stop at $35 nominal for steps 0-4 together. Each step starts only after the previous one is finalized.

## 5. What changes in the analysis

- Every method has a result on all 30 questions; per-method comparison with BL is unchanged (d(q) = 2 s_m(q) - s_BL(q),
  sign-flip test, funnel).
- On shared questions, SQV round 1, FDJ and DOC come from the same session, so their results there are not independent.
  Method-vs-method contrasts among SQV/FDJ/DOC are reported on the reach sets only.
- The base run is also a third baseline-condition run; it is reported for the noise floor only, BL stays the two
  pre-registered runs.
- Date drift: the 22 phase A reruns and all of phase B run later than the 68 finished sessions. Reported as a threat.

## 6. Change (user, 2026-12-04, before any remaining run): the base run comes from November

The base run is not run again. The November terra baseline already gives the agent the same prompt (byte for byte, all
30 questions: `check_base_source`), the same Codex binary (`b8a11fedf24b...`) and the same harness, and its session folders
keep `work/` as the agent left it. Cost check behind the change: the $0.40 per session in Sec. 4 was the mean over phase A
folders including sessions that ended on HTTP 412 with no tokens; the 68 sessions that ran cost $0.59 on average, so the
plan was about $43-48 nominal, not $32.

- **Source:** `terra-native-104x3/trial1` (the later of the two pre-registered BL runs). Fixed by this rule before any
  remaining result.
- **Import (`import_base`, stage `c0`, one job, no services, no API call):** each base folder is a copy of the November
  session folder without `client/` (Codex home), with `imported.json` (source path, sha256 of result, grading, events,
  prompt, answer). A base folder without `imported.json` is not accepted (`stale_result`).
- **Spend:** the November tokens are not study spend and the imported folders are not finished sessions (reserve mean).
  The SQV round 2 and the verifier in a base folder are counted as sqv.
- **SQV:** the verifier reads the November events; on a rejection round 2 runs in the copied folder on the November
  `work/` (in place, as in November), in December. Round 1 and round 2 are a month apart (reported).
- **FDJ/DOC outside their reach sets (22 and 21 questions):** the November trial1 result.

What changes in the analysis (replaces the noise-floor bullet of Sec. 5): the base run is BL trial1 itself, not a third
baseline run, so it gives no noise-floor information. On a filled question s_m(q) = s_trial1(q), so d(q) = 2 s_m(q) -
s_BL(q) = s_trial1(q) - s_orig(q): the baseline run-to-run difference, mean zero. SQV round 1 equals BL trial1 on every
question; only questions where round 2 ran can differ.

| Step | Sessions | Cost (nominal, $0.59 mean, per-question where measured) |
|---|---|---|
| 0. Mini pilot: import + SQV post-step on a non-study question | 0-1 | under $1 |
| 1. Phase A reruns (INT 7, PRB 8, DER 7) | 22 | ~$11 |
| 2. Base: import from November | 0 | $0 |
| 3. SQV post-step (verifier ~$0.03 x 30 + round 2 on rejections) | ~6 | ~$3-4 |
| 4. FDJ on 8 + DOC on 9 | 17 | ~$11.5 |
| **Total** | **~45** | **~$27** |
