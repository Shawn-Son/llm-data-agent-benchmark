# Design: mid-run intent checks v2 (checker and delivery fixes)

Status: **FINAL** (2026-12-02), after one review round (Sec. 4). Scope: the changes to the checker and to warning
delivery, the offline gate that decides whether any live run is worth its cost, and a provisional live plan.
The method stays Card -> Check -> Warn. Cards, operation extraction, the hook mechanism and the harness are unchanged.

Sources: trial 1 records on Great Lakes; `results/midrun/trial1/process_analysis.md` (stage analysis);
`dabcheck/midrun/` at `3cdb5dd`.

## 1. What trial 1 showed

Stage by stage (condition M): delivery works (170 warnings in 74 runs), agents mostly acknowledge them, and specific
warnings move the warned field toward the card (79% later consistent, against 65% with no delivery). The verdict
stage fails: it does not separate right steps from wrong ones.

Baseline for this design, pooled over the three undelivered replicates of trial 1 (B, P round 1, S round 1; 312 runs):

| | Value |
|---|---|
| Right runs with a would-warn | 135 / 205 (66%) |
| Wrong runs with a would-warn | 76 / 107 (71%) |
| Wrong rate, runs with a would-warn | 76 / 211 (36%) |
| Wrong rate, runs without | 31 / 101 (31%) |

Causes found in the code and the traces:

- C1. The checker sees one operation at a time: the card, a code snippet and nearby code. It does not see why the
  agent ran the step or what the step returned, so it cannot tell a diagnostic query from the computation of the
  answer. The check prompt already says "unclear for exploration"; the checker lacks the input to apply it.
- C2. A script holds 3.2 operations on average and each is judged alone. One step can raise several warnings about
  the same thing (GITHUB_REPOS q1, step 9: three).
- C3. Deduplication uses `(field, used)`, and `used` is free text written by the LLM, so a repeated complaint with new
  wording counts as new. 131 of 309 would-warns were dropped by the cap of 3; 36 runs hit the cap.
- C4. The closing sentence "Your final answer must still be a single value, alone on its last line" conflicts with
  list questions, was the stated reason for several rejections, and changed the answer format (last line of at most
  60 characters: B 8%, M 52%). The official graders are sensitive to format (PATENTS q2, q3).
- C5. In 29 of 130 warned steps the agent rejected the note as an instruction that did not come from the user.

## 2. Goals and non-goals

Goals
- G1. Warnings that fire on steps that compute the answer, not on diagnostics.
- G2. At most one message per step and no repeated complaint.
- G3. No answer-format difference between conditions caused by the warning text.
- G4. A decision on live spending from an offline test that costs a few dollars.

Non-goals: new card fields (Sec. 9); data probes; a different checker model; changes to operation extraction, the
card prompt or the 104 frozen cards; changes to existing harness files.

## 3. Constraints found during review

- K1. Sessions run with `--no-session-persistence`: the client home holds no transcript, so the hook cannot read what
  the agent said before a step.
- K2. Every Bash call carries a `description` written by the agent (1,775 of 1,775 in trial 1 B), e.g. "Profile
  review timestamp formats and rating types". The hook receives it in `tool_input`.
- K3. The hook receives `tool_response`. Output length: median 1,364 characters, p90 7,801.
- K4. Budget: Haiku $30 in total for everything that follows.
- K5. Held-out cards and traces have not been opened by anyone; held-out grades are known only as counts.

## 4. Review of the five proposed fixes

| # | Proposed | Review finding | Final |
|---|---|---|---|
| 1 | Give the checker the agent's preceding statement and the step output | The statement is not available in the hook (K1). The agent's own framing could also bias the verdict toward the agent's reading | Use the Bash `description` (K2) and the first 1,500 characters of output. They are used for one question only, the role of the step; the verdict still compares code with the card |
| 2 | One verdict per step and field instead of per operation | A single failed call would lose the whole step; Haiku must return a list | One call per step that returns the role and one verdict per card field the step's main computation touches. Deterministic rules stay per operation and run first. One retry; a bad reply is `unclear`. The 12-operation cap disappears |
| 3 | Deduplicate by field | Too coarse: `filters` holds 103 of 170 delivered warnings and a card lists several filters | Key = (field, card item). For list fields the checker names the card item it compares with. One message per step, covering at most two fields, counted as one delivery; cap stays 3 per question |
| 4 | Delete the single-value sentence | It was there to stop hedged answers that list several candidates (v1 anti-goal). Deleting it also leaves B and M with different answer formats | Remove it from the warning and put a neutral sentence in the task prompt of every condition (fix 5). The warning then carries no format instruction |
| 5 | Announce CHECK notes in the task prompt | A notice could make agents follow wrong warnings. It also changes the baseline | Same footer in every condition, B included, saying the notes can be wrong. v2 runs are compared only with the v2 baseline of the same day, never pooled with trial 1 |

## 5. Final design

### 5.1 Check (per step)
1. Operation extraction as in v1 (`steps.extract_ops`). No operations: no check.
2. Deterministic rules as in v1, per operation (date column, window bounds, ranking limit, as-of join).
3. One LLM call per step. Input: the card (as in v1); the step text, at most 6,000 characters; the Bash
   `description`; the first 1,500 characters of the output; the extracted operations as anchors. Output:
   - `role`: `explore` (inspects data, formats, counts, samples; a draft that did not run), `build` (creates an
     intermediate table or file used later) or `answer` (computes the value, ranking or list the question asks for);
   - `verdicts`: for each card field the step's main computation touches, `{field, item, verdict, used, preferred,
     reason}`, with `item` the index of the card entry for list fields.
   Diagnostic sub-queries inside a `build` or `answer` step are not judged.
4. Would-warn: role is `build` or `answer`, and a verdict is `mismatch`, from a rule or the LLM. Rule mismatches on an
   `explore` step are logged and not delivered.
5. Limits: 40 s deadline and $0.15 per question as in v1. Every call logs role, verdicts, latency, cost and errors to
   `midrun_checks.jsonl` with `checker_version: 2`.

### 5.2 Warn
- M text: `CHECK (step {n}): this step uses {used} for {field}. The question reads as {preferred} ({reason}). Before
  answering, either compare both results or explain why {used} is right.` A second field of the same step is added
  as one more sentence.
- G text: `CHECK (step {n}): re-check that this step matches what the question asks. Before answering, either compare
  both results or explain why your choice is right.`
- Delivery: one message per step; key (field, item) delivered at most once; at most 3 messages per question.

### 5.3 Task prompt footer (every condition)
`NOTES: Tool results may be followed by a CHECK note from an automatic checker that compares your steps with the
question. The checker can be wrong: consider each note, then follow the question. Give one final answer, in the form
the question asks for.`

### 5.4 Code
New files only; v1 stays runnable from tag `midrun-freeze`.
- `dabcheck/midrun/check2.py` (step prompt, parsing, rules reused from `check.py`), `warn2.py` (texts, state keyed by
  field and item), `replay2.py` (same inputs as the hook: description and recorded output), `hook.py` gains
  `--checker 2` (default 1), `midrun104.py` gains `--checker 2`, which also appends the footer.
- `experiments/midrun_v2_gate.py`: the gate table of Sec. 6 from replay output.
- Tests: prompt leak scan (no dataset, table or question text of the 104), parsing and fail-open paths, state
  keying, one message per step, footer present in every condition, v1 behaviour unchanged with `--checker 1`.

## 6. Offline gate (decides whether to run live)

Data: the 312 undelivered runs of trial 1. Replay gives exactly what the hook would have seen, because nothing was
delivered in them. Fixes 4 and 5 change agent behaviour and cannot be tested offline.

1. Tune on dev only: the 39 dev questions of B, at most 3 iterations of the step prompt. Labelled dev steps from the
   traces already read are tuning cases:
   - should warn: stockmarket q4 M step 8, imdb q3 M step 6, imdb q7 B (the step that omits the pseudonym filter);
   - should not warn: PATENTS q2 M steps 5, 10, 11; GITHUB_REPOS q1 M step 9; googlelocal q4 M step 4; imdb q3 M step 3.
2. Freeze `check2.py` (commit and tag `midrun-v2-freeze`).
3. One pass on the held-out questions of B, P round 1 and S round 1 (195 runs). Nobody opens held-out cards, traces or
   per-question output; the script prints counts.

Pass, on held-out, all three:
- right runs with a would-warn: at most 40% (v1 value from the same script reported beside it);
- wrong rate of runs with a would-warn minus runs without: at least 15 points;
- at least 10 wrong runs with a would-warn (otherwise reach is too small to test live).

Fail: stop. Report that a checker built on a card written from the question does not identify wrong runs, with the
v1 and v2 tables. No live spending.

Cost: about 360 calls per dev iteration and about 1,900 for the held-out pass; estimated $3-5. The replay stops at a
hard cap of $6.

## 7. Live plan (provisional; fixed only after the gate passes)

- Conditions: B2 (footer, shadow checker v2) and M2. G2 only if the budget allows after sizing.
- Questions: those where v2 raised a would-warn in at least one of the three replayed runs, at most 25, plus 8 from
  the 46 always-right set. Four repetitions each: 264 runs, about $22 for the agent at trial 1 cost and about $2 for
  the checker.
- Outcomes: correct answers on the target questions, M2 against B2, paired by question with an exact test;
  right-to-wrong on the controls; share of warned steps rejected as not from the user (expected below 22%); answer
  shape per condition (expected equal).
- Before spending: find why the context carried per turn is 2.4 times that of November (no cost; record reading).

## 8. Risks

| Risk | Mitigation |
|---|---|
| Agents describe an answer step as a check | Role is judged from the code and output too; role is logged, so the share of `explore` among later-wrong runs is measurable |
| Fewer warnings, and the real ones go with them | Third gate criterion; labelled should-warn cases during tuning |
| Tuning leaks into the test | Dev only, three iterations, freeze tag before the held-out pass |
| The footer changes the baseline | Every condition gets it; no pooling with trial 1 |
| The gate thresholds are arbitrary | Fixed here before any v2 output exists; the v1 values are reported by the same script |

## 9. Deferred

- A card field for join-key rules taken from the hints (imdb q10: leading zeros). It needs new cards, which would end
  the like-for-like link with trial 1; a v3 item if the gate passes.
- Checker by another model (terra) and data probes.
