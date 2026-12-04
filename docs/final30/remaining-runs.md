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
