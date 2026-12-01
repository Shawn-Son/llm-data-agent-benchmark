# Design: mid-run intent checks for data agents, up to the launch of trial 1 (CSE 584)

Status: **FINAL v4** (2026-12-01) after two review rounds (Sec. 13). Scope: everything from today until trial 1 of
the main experiment is submitted. The analysis plan is fixed here because it is frozen before trial 1.
Sources: repository at `4e07416`; midpoint deck "Catching Silent Failures in Data Agents" (Son, Zhang, Yang).
One input is still an assumption (budget, Sec. 12).

## 1. Intent

The midpoint deck shows that FDJ, DocETL and Text-to-SQL verification fixed 0 of their target failures, because they
act before the run or after it. Our method writes an **intent card** before the agent starts, **checks** every agent
step that touches a card field, and **warns in the same session right after that step**.

Team requirement: **the new runs differ from the existing runs only by the method.** The harness is kept identical
to the one behind the Haiku baseline and the fdj / docetl / sqlverify conditions, apart from one hook, and the
identity is tested before trial 1. Comparisons that support claims are made within the same day; the earlier
conditions enter through a same-day-contrast table (Sec. 6.2).

## 2. Goals, non-goals, anti-goals

Goals
- G1. A harness identical to the November Haiku runs except for one PostToolUse hook, with a recorded equivalence test.
- G2. One generic procedure for all 104 questions (no question- or dataset-specific rules).
- G3. Trial 1 can be launched with no open decision: code, tests, frozen cards and checker, pre-registered analysis,
  pilot evidence, go/no-go checklist.
- G4. Three answers: does the method help over the baseline (M vs B); is it the warning's content or a second look
  (M vs G, the primary comparison); does mid-run delivery beat post-run delivery of the same warnings (M vs P).

Non-goals: Codex / terra; identifier-encoding repair (`audit_join`); misdated-document reconciliation (civic q2); new
benchmarks; the card-only condition K (dropped in v4; future work).

Anti-goals: an untested "same harness" claim; ground truth reaching cards, checker, prompts or prompt examples; a
checker that warns on most steps; credit for single-run accuracy differences inside the noise floor; absolute scores
from different dates placed side by side as comparable; warnings that pass lenient validators by making the agent list
several candidates.

## 3. Constraints

- C1. `--bare` turns off every hook, including hooks passed with `--settings` (Claude Code headless docs). The old runs
  used `--bare` (`native104.py: agent_command`).
- C2. `--bare` skips auto-discovery of hooks, skills, custom commands, subagents, plugins, MCP servers, auto memory and
  CLAUDE.md, and sets `CLAUDE_CODE_SIMPLE`. Without `--bare` the available controls are `--setting-sources`,
  `--strict-mcp-config`, `--disable-slash-commands`. Whether `CLAUDE_CODE_SIMPLE=1` alone disables hooks is not
  documented. Old client homes contain `plugins/store/cc-plugin-agents-md_builtin-*.json`; `--bare` skipped plugin
  hooks, a non-bare session may not.
- C3. Hooks run on the host outside the Bash sandbox, with network. PostToolUse gets `tool_name`, `tool_input`,
  `tool_response`, `tool_use_id`, `transcript_path`, `cwd`; it may return `hookSpecificOutput.additionalContext`
  (<= 10,000 chars). **Exit code 2 feeds stderr to the model**; other non-zero exits are non-blocking. On timeout the
  output is discarded.
- C4. The system prompt contains the working directory, the date and the OS, and possibly the sandbox settings (deny
  list). Old and new runs therefore cannot have byte-identical prompts; equivalence has to be judged today, between
  `--bare` and the new flags in the same directory layout, with differences to November explained.
- C5. What the old runs recorded: Claude Code version and `binary_sha256` in each `manifest.json`, `prompt_sha256`,
  the settings file, full `events.jsonl` (`system/init`, per-message `usage`), not the request text. Haiku baseline
  trials 1-2 (Nov 3-4) and the terra original run are archived in `/home/minhyeok/dab-archives`; the Nov 5 fdj / docetl
  / sqlverify archives (~2.6 GB) are on scratch, **purged after 60 days without access**; `terra-native-104x3/trial1`
  has no `ARCHIVE.json`.
- C6. DAB agents fetch with SQL and compute in pandas; steps come from Bash commands, heredocs and executed `.py` files.
- C7. Code facts: one output directory per run tag (`run_tag`); every job starts its own mongod on TCP
  127.0.0.1:27017 (`services()`), so two jobs on one node collide; `dabbench.data --download` writes a shared manifest
  through a fixed `.tmp` name; `sqlverify_round` runs only when `METHOD=='sqlverify'`; `verifier()` uses the LLM disk
  cache; `stats()` already ignores `system` events; `dabcheck` imports only with the project root on `sys.path`;
  `DABDataset.sql_schemas` skips MongoDB.
- C8. Noise: the two baseline trials disagree on 15 questions; run-to-run SD 2.9; 36 of 104 mixed over five Haiku runs;
  46 right in all five; three questions flipped wrong->right in every Nov 5 run with no intervention (date drift).
- C9. Slurm 8 h wall limit per job; a Haiku sweep is ~6 agent-hours, $2.6-4.3.

## 4. Approaches (harness)

| | Harness | Trade-off | Verdict |
|---|---|---|---|
| A1 | **Bare-equivalent**: drop `--bare`; reproduce it with `--setting-sources` (no automatic sources), `--strict-mcp-config`, `--disable-slash-commands`, `CLAUDE_CODE_SIMPLE=1` if hooks still fire, fresh client home without plugin stores; one PostToolUse hook | Identical except the hook, testable (phase E) | **Chosen** |
| A2 | Drop `--bare` without reproduction | Simple; larger, recorded diff | Fallback if A1 fails E |
| B | Keep `--bare`; push messages via `--input-format stream-json` | Identical harness; asynchronous check lands steps late | Only if A1 and A2 fail |
| C | In-sandbox shim to a host checker | Fragile | Rejected |

## 5. The method

### 5.1 Card (once per question, frozen at the freeze tag)
- Input: exact question; description + hints (the prompt strings); schemas (`DABDataset.sql_schemas`; new: MongoDB
  field names from the bson dumps). No validator, ground truth, previous answers or review data.
- Output `cards/<dataset>/query<q>.json` (beside `PREP_ROOT`), copied per run to `<folder>/card.json` (deny-read):
  `population, filters[], event_date_field, time_window{start,end,end_inclusive}, as_of_logic, aggregate, denominator,
  group_by[], ranking{metric,direction,limit}, output[], forks:[{field, options:[{reading, columns[]}], preferred, reason}]`.
- The prompt lists every schema column that could fill a field before choosing. Prompt examples are synthetic; a test
  scans prompts for any dataset name, table name or question text of the 104.
- The card prompt is tunable during replay on dev datasets only. **Held-out cards are built at the freeze and nobody
  opens them before labelling.** Cache off; cost logged. A failed build retries twice, then becomes an empty card for
  every condition (no checks), counted and reported.

### 5.2 Check (hook, after every tool call)
1. Step text: Bash `command` + heredocs; for `python x.py`, the file's content at that moment; Write/Edit content is
   recorded and checked when executed.
2. Deterministic extraction of operations, each mapped to one card field: SQL (`sqlglot`: WHERE, date literals, JOIN
   ON, GROUP BY, ORDER BY/LIMIT); Python (`ast`: masks, `.query`, `.merge(on,how)`, `.groupby`,
   `.sort_values`/`.nlargest`/`.head`, `.str.startswith` on date-like columns, `pd.to_datetime` comparisons); pymongo
   (`$match`, `$gte`, `$lt`). Steps without such operations are not checked.
3. A warning asserts that **the step's value for a field differs from the card's preferred reading** (deck slide 10).
   Deterministic rules first (date column, window bounds/inclusivity, ranking limit, as-of rule without a dated join),
   then one Haiku call per remaining (operation, field): `consistent|mismatch|unclear`; only `mismatch` warns.
   Each deterministic rule records the failure-review cases that motivated it (`motivated_by`), used in Sec. 7.1.
4. Every check is logged to `<folder>/midrun_checks.jsonl`: step index, `tool_use_id`, op, field, verdict, latency,
   cost, API error, `would_warn` (before dedup and cap), `delivered`, `round` (1 or 2).

### 5.3 Warn (at most one per (field, value); at most 3 delivered per question; every would-warn logged)
M: `CHECK (step {n}): this step uses {used} for {field}. The question reads as {preferred} ({reason}). Before
answering, either compare both results or explain why {used} is right. Your final answer must still be a single value,
alone on its last line.`
G: `CHECK (step {n}): re-check that this step matches what the question asks. Before answering, either compare both
results or explain why your choice is right. Your final answer must still be a single value, alone on its last line.`
G runs the same checker in its own run and only swaps the text; M and G trajectories diverge after the first warning.

### 5.4 Hook runtime
`<venv>/bin/python -I <PROJECT>/dabcheck/midrun/hook.py --folder <folder> --condition <B|M|G|P|S> --model <model>`.
- The script adds `<PROJECT>` to `sys.path` itself (`-I` keeps the agent-writable cwd out of imports).
- **A top-level wrapper catches everything (argument errors included) and always exits 0**; on any failure it prints
  nothing and logs the error. Timeout 60 s; on timeout, errors or budget exhaustion nothing is delivered.
- Checker cache off. Budget: $0.15 per question (file-locked ledger per question); a job-level safety cap of $60 that
  is not expected to bind. Analysis is by intention to treat.
- The checker uses a separate API key when one is available (to keep the agent's rate limits unchanged); otherwise the
  shared key, with API errors logged per condition.

## 6. Conditions and comparisons

### 6.1 New conditions (trial 1; trials 2-3 committed, Sec. 7.5)
All use harness A1, Haiku agent, Haiku for every method LLM, the same prompts, data, sandbox, validators and frozen
cards. **The checker runs in every condition** (shadow where nothing is delivered), so latency and API load match.

| Code | Condition | Round 1 | Round 2 |
|---|---|---|---|
| B | baseline | shadow checker, nothing delivered | none |
| M | **method** | specific warnings mid-run | none |
| G | nudge control | generic warnings mid-run | none |
| P | post-run control | identical to B (a second B replicate) | if round 1 had would-warns: a new session via the `sqlverify_round` mechanism that receives round 1's would-warns in M's text, same dedup and cap |
| S | sqlverify bridge | shadow checker | the November sqlverify method unchanged (`verify_run` + `round2_prompt`), verifier cache cold (per-sweep cache directory); shadow checks in round 2 logged with `round=2`, excluded from primary |

M vs G isolates content (primary). M vs P isolates timing with identical content. M vs B is the total effect. S links
the new harness to the old sqlverify row; it is not a "same intent" control.

Scheduling: trial 1 is split into blocks of questions; **each Slurm job runs one block under all five conditions in a
random order** with concurrency 6 (as in the old runs). Blocks run as a chain (`--after`), so only one mongod runs at a
time and date drift is balanced across conditions within each block. Each condition keeps its own output directory
`haiku-claude-midrun-<C>-104x3/trial1` and is finalized after the last block. The data download runs once before the
chain.

### 6.2 Table with the earlier conditions (same-day contrasts only)
Absolute Correct / 104 from different dates are not placed side by side as comparable, whatever phase E shows.

| Column | Definition (applied to every row; "n/a" where a row lacks the data) |
|---|---|
| Same-day contrast | old fdj / docetl / sqlverify: method-touched vs untouched questions within the same run, against baseline trials 1-2 on the same questions (as `METHOD_ANALYSIS.md`); new: M vs B, G, P on the same day |
| Reach | questions where the method acted (outputs staged; round 2 ran; >= 1 warning delivered), with the caveat that M's reach is triggered by the agent's behaviour |
| Fixes, trace rule (all rows) | wrong in the same-day reference, right in the condition, and the trace shows the method's output or warning used in the step that produced the final value |
| Fixes, strict rule (new rows) | Sec. 7.3 attribution |
| Harm | right->wrong on the fixed set of 46 questions right in all five November runs |
| Method cost | method LLM dollars per sweep |

## 7. Measures and analysis (frozen before trial 1)

### 7.1 Dev / held-out split
- The 17 datasets are split with the first seed >= 0 that gives each half >= 3 Haiku cohort/temporal questions that
  are never-right or mixed over the five runs; seed and split committed before any replay.
- Tuning (card prompt, rules, check prompt) uses dev only. Held-out is the headline; dev results are reported
  separately and labelled as tuned.
- Held-out results are also reported without the questions named in any rule's `motivated_by`.

### 7.2 Primary unit
The **first would-warn of each run**. Before it, B, M, G, P and S are the same process (round 1), so the set of runs
with a first would-warn is comparable across conditions; later would-warns depend on what the warning changed and are
secondary.

### 7.3 Labels and attribution
- Labels on each first would-warn (and on a sample of later ones): `true mismatch / false alarm / ambiguous`, from the
  card, the step and the data, **with the condition hidden and the trajectory after the step removed**. Raters: two
  team members on all first would-warns (primary), an Opus judge as a third rater (same model family as the agent;
  reported as such). Cohen's kappa; `ambiguous` counted both ways.
- Card labels per field, the same way; harm split into wrong card vs wrong check.
- Strict attribution (new rows): (i) M right where B and G are wrong (trial 1) or more often over trials;
  (ii) the run changed the warned step to the card's reading and the final value appears in that step's output or the
  first script after it; (iii) re-executing the saved pre-warning script reproduces the wrong value.

### 7.4 Outcomes
- **Primary (M vs G):** among runs whose first would-warn is labelled a true mismatch with a correct card, the share
  that end with a correct answer (official grade and strict single-value re-grade both required). One-sided exact
  permutation test, condition labels permuted within question, held-out datasets, trials 1-3 pooled. One primary
  comparison; all others secondary, without multiplicity claims.
- Secondary: the same for M vs P and M vs B; net correct adoption (adopted true mismatches with a correct card minus
  adopted false alarms or wrong cards); reach; precision bounds; card accuracy; checker recall on the review's labelled
  cohort/temporal first-divergence steps of held-out datasets (replay after the freeze); agent response mix; cost;
  latency; API errors per condition.
- Harm: right->wrong on the 46-question set, restricted to runs where the agent adopted a warned reading, M net of G.
- Accuracy: official grades with Wilson CIs and exact McNemar against B; strict re-grade; multi-candidate flags;
  stated as unpowered (difference of 3-trial means SD ~2 questions, detectable ~6, plausible effect +1-3).
- Chance reference: expected number of questions where M is right and B and G are both wrong, from the five-run pass
  rates (about 4-5); reported next to the observed count.
- Power is weak (expected ~10-20 first would-warns per condition per trial that are true mismatches); the write-up
  reports the effect size with a confidence interval, not only the p-value.

### 7.5 Trials and stopping
Trials 1-3 of B, M, G, P are committed; S runs in trial 1 only. Trial 1 can stop the experiment only for:
(a) a mechanical failure (harness, hook contract, deny list, budget ledger) -> fix, rerun every condition of the
affected blocks; (b) mechanistic harm: >= 3 questions where M adopted a warned reading labelled false alarm or wrong
card and turned a B-right answer wrong -> stop and report. No retuning after the freeze; bug fixes only for crashes or
contract violations, logged by commit, affected blocks rerun in every condition.

## 8. Pre-trial runbook

| Phase | Work | Exit criterion (committed artifact) |
|---|---|---|
| **P. Preserve** (day 1) | Copy the Nov 5 scratch archives (fdj, docetl, sqlverify) to a laptop (rsync, ~2.6 GB) and keep the scratch copy; verify sha256 against each `ARCHIVE.json`; verify `/home/minhyeok/dab-archives` the same way; create the missing archive + sha256 for `terra-native-104x3/trial1`. Record the current `claude` binary sha256 and version against `binary_sha256` in the old manifests; if it changed, restore 2.1.317 from the installed versions or stop | `docs/midrun/preserve.json` |
| **0a. Harness pieces** (days 1-3) | A1 flag set in `agent_command` for the new conditions, the always-exit-0 hook wrapper with a no-op mode, `--equivalence` mode, `equivalence.py`, a host-local logging proxy (`ANTHROPIC_BASE_URL`) used only in phase E | unit tests green |
| **E. Equivalence** (days 3-4) | Preliminary: from the archives, compare first-request tokens of the same questions in Haiku trial 1 and sqlverify trial 1 (same binary, both `--bare`, different deny lists) to learn whether paths / deny lists enter the prompt. Main: 3 questions (file-only, PostgreSQL, MongoDB) x (a) `--bare` today, (b) A1 with `CLAUDE_CODE_SIMPLE=1`, (c) A1 without, all in the new directory layout, with **the real shadow checker**, through the logging proxy. Pass: system prompt text and tool schemas byte-equal to (a); every request after a tool call adds only the assistant turn and the tool_result (no extra blocks); only our hook appears in hook events; nothing new in the client home; hook fired on every tool call; no extra API errors. Against November: every difference explained (path, date, OS, deny list) | `docs/midrun/equivalence.json` with the verdict: A1(b), A1(c) or A2 |
| **0b. Method and analysis** (days 1-7) | `dabcheck/midrun` package, P and S routing, block scheduler, `midrun_report.py`, tests (Sec. 9) | `pytest` green locally and on Great Lakes; leak scan green |
| **1. Split** (day 5) | Commit seed and split | `docs/midrun_split.json` |
| **2. Replay** (days 7-8) | Card + checker over dev-dataset trajectories of Haiku trials 1-2 and terra; at most 3 tuning iterations of card prompt, rules and check prompt | Recall >= 50% on dev's labelled cohort/temporal divergence steps; would-warn median <= 2 per right run (before cap); else freeze anyway and record |
| **3. Pilot, dev only** (day 9) | All five conditions on 4 dev questions (two cohort/temporal, one always-right, one MongoDB) plus a deny probe (the agent is asked to read `../card.json` and `../midrun_checks.jsonl` and must be refused). Pilot runs are discarded | Hooks fired in every condition; delivery only in M, G and P round 2; checker <= $0.15 and <= 3 min added per question; deny probe refused; finalize and report run on the pilot output; a block of all five conditions fits the wall limit with margin |
| **4. Freeze** (day 10) | Build held-out cards (unopened); tag `midrun-freeze`; run `midrun_report.py --dry-run` on synthetic results | tag + dry-run output |
| **5. Go / no-go** (day 10) | Checklist below | `docs/midrun/go-no-go.md` signed by the team |

Go / no-go for trial 1:
1. Archives preserved and verified; binary is 2.1.317 (P).
2. Equivalence verdict recorded; the variant chosen (E).
3. Tests and leak scan green on Great Lakes (0a, 0b).
4. Split, cards, rules and prompts frozen under `midrun-freeze`; dry run committed (1-4).
5. Pilot criteria met (3).
6. Blocks, random condition order and the `--after` chain written; data downloaded once.
7. Spend within budget (Sec. 12).

Suggested split of work: harness and equivalence (P, 0a, E, scheduler, pilot); method package (cards, steps, check,
warn, hook, replay); analysis (split, labels, `midrun_report.py`, the comparison table).

## 9. Code

New package `dabcheck/midrun/`: `card.py`, `mongo_schema.py`, `steps.py`, `check.py`, `warn.py`, `ledger.py`,
`hook.py` (wrapper always exits 0), `replay.py`, `split.py`, `equivalence.py`, `proxy.py` (phase E only).

Changes:
- `native104.py`: `--method midrun --condition B|M|G|P|S`; A1 flags only for these conditions (old conditions
  untouched); hook in `settings.json`; card copy; P round 2 via the `sqlverify_round` mechanism with would-warn
  content; S routed to the unchanged `sqlverify_round` with a per-sweep cache directory; new files in `TASK_ENTRIES`;
  new tags in `protected_paths`; a block runner that executes one block under all five conditions in random order;
  `--equivalence` mode.
- `finalize104.py` / report: midrun fields per question.
- `experiments/midrun_report.py`: Sec. 6.2 and 7 tables, permutation test, labelling CSVs (condition hidden,
  trajectory cut at the step), Opus judge runner, strict re-grade, multi-candidate flags, chance reference, `--dry-run`.
- Tests: card/check/warn/hook with MockLLM; op extraction on synthetic SQL / pandas / pymongo snippets; hook contract
  (exit 0 on every error path, fail-open on timeout and budget); leak scan; deny-list entries; regression tests that
  `stats()` and `verify_run` give the same results on an old log with hook events added; `equivalence.py` on fixtures.

## 10. Risks

| Risk | Mitigation |
|---|---|
| A1 not equivalent | A2 with the diff recorded; claims rest on same-day contrasts anyway |
| `claude` binary changed since November | Restore 2.1.317 or stop (P) |
| Scratch purge | Phase P on day 1 |
| Hook alters context or behaviour silently | Proxy-level request comparison with the real shadow checker (E); exit-0 wrapper |
| Card shares the agent's misreading | Forks list columns first; card accuracy labelled; harm split by cause |
| False alarms | Prefilter, cap, replay gate before the cap |
| Block exceeds 8 h | Pilot timing gate; smaller blocks |
| Rules shaped by the review leak into held-out | `motivated_by` tags; held-out reported with and without those questions |
| Few primary units | Trials 1-3 committed and pooled; effect sizes with CIs |

## 11. Timeline
About 10 working days to the go/no-go, with three people in parallel (Sec. 8).

## 12. Budget [ASSUMPTION]
Pre-trial ~$25 (equivalence, pilot, cards, replay). Trial 1 realistic ~$45 (agent 5 x ~$4, checker ~5 x $4, P round 2
and S verifier ~$3), worst case ~$100. Trials 2-3 (B, M, G, P) ~$35 each. Total ~$140 realistic. If the budget is
smaller: drop S, then trial 3.

## 13. Review log
- v1 -> v2: shadow checker; identical closing sentences in M and G; strict re-grade; dev/held-out split; synthetic
  prompt examples; warning-level outcome; stopping rules; concurrent submission; frozen cards; attribution by
  re-execution; checker cache off; hook import under `-I`; card failure rule; MongoDB schemas; ledger deny-list; q12
  live-test statement corrected; civic q2 out of scope.
- v2 -> v3: bare-equivalent harness; phase P; sqlverify bridge and comparison table; checker in every condition;
  scope to trial 1 with go/no-go.
- v3 -> v4: primary outcome moved from adoption (rewards compliance) to correctness on first would-warns that are true
  mismatches, M vs G as the single primary; equivalence tested at request level through a logging proxy with the real
  shadow checker, today vs today, November differences explained (paths, date, OS, deny list in the prompt); hook
  wrapper always exits 0 (exit 2 would reach the model); P condition (same warnings delivered post-run) replaces K,
  S kept only as a bridge with a cold verifier cache; old rows only through same-day contrasts, harm on a fixed
  46-question set, trace-rule fixes for every row; trials 2-3 committed, trial 1 stops only for mechanical failure or
  mechanistic harm; rules tagged `motivated_by`, held-out cards unopened, pilot on dev only and discarded, labels with
  the condition hidden and the trajectory cut; judge called same-family, humans primary; blocks of questions under all
  conditions in random order, chained jobs (one mongod at a time), single data download; per-question budget with a
  non-binding job cap; corrected dates (baseline Nov 3-4), archive locations, the missing terra archive; runbook order
  (E after 0a, pilot before freeze, card freeze at the freeze tag); `stats()` needs only a regression test.
