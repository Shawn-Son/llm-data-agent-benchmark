# dabcheck: design notes and how to run

`dabcheck` is a Python package (3.12, dependencies in `requirements.txt`) with three paper modules, the step-level
check of our own method (`dabcheck.stepcheck`), a CLI,
offline tests, and experiments on the DataAgentBench data. Every LLM call goes through
`dabcheck.llm.LLM` (Anthropic Messages API, disk cache, usage accounting); `MockLLM` has the same
interface and drives all tests. No API key is needed for the tests or the experiments.

```
python -m pytest tests -q                     # 88 tests, mock LLM only
python experiments/exp_deps_extraction.py     # needs ~/DataAgentBench (DAB_ROOT) with the data downloaded
python -m dabcheck audit-join sqlite:/path.db id sqlite:/path2.db ref --left-table t1 --right-table t2
python -m dabcheck extract duckdb:/project_query.db Project_Information --table project_info --name forks \
       --pattern '(?P<value>\d{1,3}(?:,\d{3})+|\d+)\s+forks?' --parse int --no-llm
python -m dabcheck verify-sql --question "..." --sql query.sql --schema duckdb:/sales_pipeline.duckdb   # needs a key
```

API key (only for `verify-sql`, `fdj`, LLM extraction): `ANTHROPIC_API_KEY` or `~/.config/dab/anthropic_key`
(mode 600). Models: `DABCHECK_MODEL` (default `claude-sonnet-5-5`: featurization generation, critiques,
synthetic data) and `DABCHECK_CHEAP_MODEL` (default `claude-haiku-5-5`: per-row extraction and pair labels).
Replies are cached under `~/.cache/dabcheck`, so re-running an experiment does not spend again.

## Module map and paper fidelity

### `dabcheck.fdj` -- Featurized-Decomposition Join (VLDB 2026, Zeighami et al.)

Checked against the authors' code (github.com/szeighami/FDJ, `fdj/create_fd/*.py`, `fdj/utils/prep_data.py`).

| Paper / reference | Code | Notes |
|---|---|---|
| featurization (d, X_L, X_R), predicates d(X_L(l), X_R(r)) <= theta, CNF | `featurize.Featurization`, `cnf.Scaffold` | distances in `distances.py`; the reference uses one distance (embedding cosine) and LLM extractors only; `register_distance` adds embeddings |
| sampling (reference `get_suffiecient_positives`, `get_train_with_negatives`) | `join.sample_training_pairs` | uniform pairs labelled in batches of 100 until 250 positives; negatives completed to 1500; the first 50 positives / 100 negatives drive discovery, the rest set thresholds. The reference does not label the extra random negatives (`label_random_negatives=False` reproduces that); the paper labels everything (default). `candidates_fn` tops up positives only when the uniform budget is exhausted (logged) |
| initial `sem_sim` featurization | `join.raw_similarity_featurization` | token-Jaccard stand-in for embedding similarity when no embedding distance is registered |
| Alg. 2 generation: walkthrough of the examples, descriptions, per-column operations, the second column told the first column's format | `featurize.walkthrough`, `generate_featurizations`, `_make_extractor(other_spec=...)` | one feature per generation call as in the reference (`max_rules = 1`); the paper's separate "code or LLM?" decision is folded into the extractor call, which returns `{mode, code, prompt, output_format}` |
| code vs LLM extractors | `CodeExtractor`, `LLMExtractor` | generated code runs with a restricted builtins table and a guarded `__import__`; this is a guard against mistakes, not a security sandbox |
| Eq. 1 cost to cover, Alg. 3 evaluate-and-pick-examples, stop when the costliest positive < alpha (`max_cost = 10`) | `featurize.cost_to_cover`, `evaluate_and_pick_examples` | negatives shown to the LLM are those that beat a selected positive (paper Alg. 3); the reference shows random negatives |
| Alg. 1 iterative candidate generation | `featurize.get_candidate_featurizations` | max_iter = 4 |
| Eq. 2 cost, Alg. 4 scaffold | `cnf.best_thresholds`, `cnf.build_scaffold` | `cost_mode='fpr'` is the paper's F_S = FP / (TP + FP); `cost_mode='neg'` is the reference's FP / |S_n|. Candidate thresholds are the (max_miss + 1) largest positive distances for singleton clauses (reference pruning); exhaustive grid when small, coordinate descent otherwise. gamma: reference 0.2 of the negatives; default here 0.1 on the FPR scale. The disjunction loop restarts after every addition as in the reference |
| Sec. 6.3 adjusted target T' | `cnf.adjusted_target_single` (one predicate: the reference's exact binomial test, smallest r/k with P(Bin(k, T) >= r) < delta), `cnf.adjusted_target_high_dim` (several predicates: the reference's worst-case Monte Carlo bound ported single-process with 1000 trials, n_max from the Hoeffding estimate; falls back to the binomial bound with delta / d when the simulation finds no attainable threshold) | the paper's Thm. 6.1 proof is in its technical report |
| Alg. 5 FDJ, refinement with L_p | `join.fdj_join` | `labeler` can be the LLM (`llm_labeler`) or any oracle; `target_feasible=False` reports that no thresholds reached T' on the threshold sample |
| precision target T_P < 1 (Sec. 7.1) | not implemented | we keep T_P = 1 as the paper and the reference do |

`audit_join` is our addition for data agents: match statistics under several canonicalisation rules
plus warnings (rule swing, zero-padded ids, `#` prefixes, unmatched rows, fan-out). It accepts a
`{key: count}` dict for large tables; the first rule is the baseline.

### `dabcheck.extract` -- DocETL (VLDB 2025, Shankar et al.)

Checked against github.com/ucbepic/docetl (`operations/map.py`, `reduce.py`, `resolve.py`, `operations/utils/api.py`,
`optimizers/map_optimizer/*`).

| Paper | Code | Notes |
|---|---|---|
| map / parallel map / filter with schema type checks, Python validations, retry with the failure context, drop after `retries` (Sec. 2.1-2.2) | `ops.map_op`, `validate_output_types`, `parallel_map`, `filter_op` | the retry appends the failed answer and the failure to the conversation (DocETL `api.py`); `parallel_map` runs every prompt against the original document |
| reduce with batched folding and scratchpad (Sec. 2.2.2, Fig. 2) | `ops.reduce_op` | DocETL contract: `fold_prompt` sees `{{ inputs }}`, `{{ output }}` (also `{{ accumulated }}`), `{{ reduce_key }}`; `updated_scratchpad` is null unless counts/lists span batches; a group that fits one batch is not folded; list-valued keys become tuples; no merge step (`associative`) |
| resolve: blocking, pairwise comparison prompt, union of matches, resolution prompt per cluster (Sec. 2.2.3) | `ops.resolve` | DocETL blocks with embedding similarity auto-tuned to 95% recall or Python conditions; here the block is token similarity (`blocking_threshold`) and `blocking_conditions`, every surviving non-identical pair goes to the comparison prompt |
| unnest / split / gather (Sec. 2.3) | `ops.unnest`, `split`, `gather` | DocETL's chunk-size and peripheral-context search is not implemented |
| gleaning, directive (7) (Sec. 3.2.1, Fig. 4) | `gleaning.glean` | as in DocETL: validator messages = original prompt + the answer as an assistant turn + validation instruction -> `{should_refine, improvements}`; the refinement call carries the full history; default 2 rounds |
| chaining (10), isolating (11) | `optimizer.rewrite_map` | step schemas are derived from `output_keys` and the original schema; isolating adds uncovered keys to the last subtask, chaining ends with the full schema |
| validation agent, gate, ratings, pairwise comparison, opportunistic optimisation (Sec. 4) | `optimizer.synthesize_validation` (criteria written from a sample input/output), `needs_improvement` (boolean gate over up to 3 samples), `rate_outputs`, `optimize_map` (top 6, one win per pair) | DocETL rates on a 4-category scale; here 1-5 |
| not implemented | Jinja2 templates (`render` supports `{{ a.b }}` only), chunk-size / fold-batch search, header lineage, embedding blocking, pre-aggregation and pre-joining directives, YAML DSL, parallel execution |

`extract.pipeline.extract_values` is the DAB-specific plan: code first (`numbers.parse_amount`,
`find_numbers`, regex specs), `coverage.coverage_report` (coverage, per-pattern counts, truncation
signal, unparsed samples), LLM map with an *evidence* field that must be a verbatim substring
consistent with the value, one gleaning round, final coverage warning.

### `dabcheck.sqlverify` -- Text-to-SQL verification (VLDB 2026, Alrashed et al.)

| Paper | Code |
|---|---|
| SC direct critique (Sec. 3.1) | `critique.sql_critique` |
| RT round trip: R(s, d) isolated from q, C(q, q') Likert 1-5, tau = 4 (Sec. 3.2) | `roundtrip.back_translate`, `critique_questions`, `round_trip_verify` |
| SE synthetic execution, answer-first and data-first; comparison with inner and outer sorting, or inner sorting only when the query has ORDER BY (Sec. 3.3, 4.2) | `synthexec.synthesize_cases`, `execute_sql` (in-memory sqlite; postgres/duckdb SQL transpiled with sqlglot, which is required for those dialects), `results_match(ordered=has_order_by(sql))`, `synthetic_execution_verify` |
| AND / OR combinations (Sec. 5.2.4), selective generation (Sec. 7) | `verify.verify_sql`, `verify.selective` |
| our addition | `cohort.cohort_check`: intent cards for q and s, deterministic time-window / date-field / as-of / limit checks, LLM field-by-field verdicts |

The paper's artifact (figshare private link) could not be downloaded from the cluster, so prompts
follow the paper text (zero-shot variants; the paper reports few-shot as slightly more permissive).
Schemas come from `schema_from_sqlite`, `schema_from_duckdb`, or `schema_from_ddl` (hand-written DDL
or a pg_dump header). The DAB PostgreSQL dumps can be loaded into sqlite with `dabcheck.util.pgdump`.

### `dabcheck.stepcheck` -- counterfactual probes for a data agent at work (our method)

The three paper methods act before the run (FDJ, DocETL) or on a finished statement (SQL verification). This module
works while the agent runs, and it does not need to know the right answer. A silent failure is a choice whose
alternative would have changed the result; a probe makes that visible by rewriting the statement the agent just ran,
executing both versions on the same database (read-only, harness-side), and reporting only a material difference,
with the numbers.

| Stage | Code | What it does |
|---|---|---|
| 1. Card (before the run) | `card.make_card`, `normalize_card`, `render_card` | One LLM call, from the question and the database description the agent is given: population, date field and the other date columns the period could apply to, window (stated or counted back from a reference date), as-of rule, aggregate, rank, and the forks (two readings that give different answers). |
| 2. Resolve (before the run, no LLM) | `resolve.resolve_forks` | The card cannot be trusted to pick a branch (see the results below), so it does not decide. The period is applied to every candidate date column and the entities each reading selects are compared. Tables are linked through key columns found in the data (normalised values match, one side is a key). Kept as a live fork: readings whose entity sets have Jaccard similarity below 0.9. Dropped: readings that agree, columns that hold no dates, columns with no key link to the base table. |
| (reading a step) | `ops.ops_from_sql`, `ops_from_python`, `ops_from_mongo` | What a step does, read from its code without running it: date filters with the window they imply, other filters, joins and their kind, aggregates, rankings, dated selections, de-duplication. sqlglot for SQL, `ast` for Python (pandas and plain loops; local variables and keys of records the code builds are traced back to their columns). |
| 3. Probe (after each step, no LLM) | `probe.ProbeEngine`, `safeeval` | Defect probes rewrite a step in a way that must not change the result of a sound step: `limit` (the statement without its LIMIT, when the same code computes on the cut rows), `date_parse` (the rows a date predicate keeps vs the rows whose parsed date lies in the window it denotes), `join_keys` (the join as written vs on canonical keys), `join_match` (most keys of the smaller side find no partner and no canonical rule helps), `extract` (a regular expression that reads numbers from text: values that carry its keyword and do not match, captures that are part of a longer number), `filter_values` (a text literal in a filter, grounded in the data: rows that hold the same text in another spelling, or as an item of a longer value, and a literal that matches nothing in its column while another column holds it). The fork probe `date_column` re-runs a statement with the period on another live reading. SQL defects are kept only if repairing them changes what the statement returns (a ranked statement is compared on the entities at its top). Python steps are probed without running the agent's code: predicates are emulated from how the code reads the value, key expressions and the code's own helper functions are interpreted over a whitelist (`safeeval`), and each record variable is traced to the query that loaded it, including positional rows (`r[0]`). Key columns too large to read are sampled by the tail of the canonical key, so both sides of a join keep the same keys. |
| 4. Warn | `check.Monitor`, `Finding.message()` | `Monitor.observe(step)` after each tool call and `Monitor.finish()` before the answer return the warnings to send at that moment, each once per run. A date-filter defect stays open until a later step parses the dates in code; if it is still open when the agent answers, `finish()` says so. |
| (in the session) | `session.Session`, `hook.py` | Claude Code calls `hook.py` after every tool call and before stopping. Each call rebuilds the monitor from the steps recorded so far (probe results are cached on disk) and returns the new warnings as context next to the tool result, or as a reason to continue when the agent wants to stop. |
| (trajectories) | `trace.load_steps`, `steps_from_digest`, `check.replay` | Finished runs as steps: Claude Code and Codex `events.jsonl`, DAB tool-call runs, and the failure-review digests. `replay` reports the warnings a run would have received and at which step. |

By failure category of the review (`results/failure-review`), what the monitor has for each, and what a warning carries
besides the count: a repair that was checked on the data.

| Category | Probe | What the agent is told | Not covered |
|---|---|---|---|
| Extraction | `extract` | how many values the pattern misses or cuts, and a wider pattern with its coverage on the same column | amounts stated as vague prose (usaspending), labels assigned by keyword |
| Identifier joins | `join_keys`, `join_match` | keys lost to formatting, the rule that recovers them as a Python expression, and what the statement returns with it. A rule may merge several spellings of one id on one side when the other side stays distinct ('KW0000010212' and 'kw_10212'). Key expressions written with PostgreSQL functions (`regexp_replace`, `split_part`) run on the sqlite copy. When most keys find no partner, the two sides are compared by how keys are written: differently means an encoding to decode (reported); the same means the tables cover different entities, which is how the data is (logged, not sent: on GITHUB_REPOS q1 the sparse join is the right one) | keys corrupted beyond a rule (cve), entity names to merge by meaning (civic) |
| Cohort and aggregation | `filter_values`, `limit` | rows that hold the filter's text in another spelling ('GetMe Bodied'), with the statement's result when they are included; values that carry it as one item of a list; the column that holds a condition which matches nothing where the agent put it ('head writer' is in `cast_info.note`, not in `role_type.role`) | a condition the agent adds or drops by its own reading of the question, ranking and tie rules |
| Temporal | `date_parse`, `date_column`, card + `resolve` | rows a date filter misses, the formats the column really uses, and for a live fork what the agent's own query returns with the period on each candidate column. The card's own choice is never enforced | status as of a date in documents, validity periods stated in text |
| Answer format (optional, `answer.py`) | none (reads the final message) | a share given only as a percentage, a second answer offered for another reading | validators that expect a particular layout |

Warning kinds. `defect`: a rewrite that should not matter changed the result. `fork`: the step commits to one reading and
another live reading selects different rows. `absent`: the run is about to answer without something the card requires.
`conflict`: a step departs from the card's own choice; this is used only when no resolution is attached to the card.
A `filter_values` result is a `defect` when the filter keeps nothing and a `fork` when it keeps rows and other spellings exist.
Code-only rules (`check.rule_findings`) and an optional LLM tier (`check.llm_findings`) remain available.

In the 104-question harness (Claude Code only; Codex has no hooks):

```
strict/.venv/bin/python native104.py --submit --harness claude --trial 1 --method probe          # warnings sent in the session
strict/.venv/bin/python native104.py --submit --harness claude --trial 1 --method probe-silent   # same session, findings recorded, nothing sent
```

Both conditions drop `--bare` (it disables hooks, also those passed with `--settings`), write one card per question with the
agent's model, convert large PostgreSQL dumps to sqlite files once under `$DAB_SCRATCH/dab-prep/pgcache`, and keep the hook's
state in `<task>/stepcheck/`, outside what the agent can read. `result.json` records what the hook found (`probe_findings`,
`probe_keys`). Compare `probe` with `probe-silent`, not with the earlier baseline, so that the only difference is the
warnings. Neither condition has been run in that harness yet; the live test below uses a smaller runner.

### Live test (`experiments/live_probe.py`, November 30)

Claude Code sessions with `claude-haiku-5-5` on single questions, the 104-question prompt (description + hints), graded with
the unchanged validators. `probe` sends the warnings, `probe-silent` runs the same hooks and sends nothing. Three rounds,
each with the code as it was then (`experiments/results/live_probe_round{1,2,3}.md`); every round's sessions were read and the
method changed before the next. Differences from `native104.py`: PostgreSQL dumps are given to the agent as SQLite files,
MongoDB datasets are left out, and there is no Claude Code sandbox around Bash. Cells are right / runs.

| Question (category) | Round 1 probe / silent | Round 2 probe / silent | Round 3 probe / silent | What the sessions show |
|---|---|---|---|---|
| music_brainz_20k q1 (cohort) | - | 3/3, 0/3 | 4/4, 0/4 | `filter_values` reports the title spelled 'GetMe Bodied'; every warned agent adds the track and reaches 1059.46, every silent one answers 601.44. With the round-2 `probe-answer` sessions: 10 of 10 against 0 of 7. |
| DEPS_DEV_V1 q2 (extraction) | 3/3, 1/3 | 3/3, 3/3 | - | The warned agents take the wider pattern. Silent agents write a sound pattern themselves in most sessions, so the difference of round 1 is not one. |
| DEPS_DEV_V1 q1 (extraction) | 0/3, 1/3 | - | - | All three warned agents take the wider pattern and read every star count; then they drop package names that contain '>' (their own reading), which the ground truth keeps. |
| imdb q9 (cohort) | - | 3/3, 3/3 | 3/4, 4/4 | Round 2: told that 14 company names 'hold Lionsgate written differently' ('Lions Gate Films'), 5 of 6 warned agents merged them and moved off the expected answer; the three passes are answers that also name the exact-match result. Round 3, with the notice worded as two readings that the database description decides: 4 of 4 keep the exact value. The one failure there is another error. |
| imdb q6, q10 (identifier joins) | - | 3/3, 3/3 each | 3/4, 3/4 and 4/4, 4/4 | No room: these agents normalise the keyword ids themselves in every session, so `join_keys` has nothing to report. The q6 failures are the reading of "contains 'An'". |
| crmarenapro q12 (temporal) | 0/3, 0/3 | 0/3, 1/3 | - | Round 1 lost the card's resolution on reload (fixed), which re-enforced the card's own, wrong choice. In round 2 the notice gives the counts for each date column and the agents still decide that "opening ... in April 2023" is the creation date. The one pass names both ids. |
| GITHUB_REPOS q1 (identifier joins) | 0/3, 0/3 | 0/3, 0/3 | - | The expected answer joins `files` and `contents` on id (3 README files). Agents abandon that sparse join by themselves, warned or not; the round-1 warning ("the columns encode keys differently") was wrong there and is no longer sent. One silent agent computed 1 of 3 and wrote "33%", which the validator does not read. |
| googlelocal q4 (control) | 3/3, 3/3 | 3/3, 3/3 | - | Right in every session; a date-format warning in one of them did no harm. |

- One question is fixed by a warning, in every warned session, and the same kind of warning harmed another question until it
  stopped asserting which reading is right. A notice about other spellings now states what exists and what decides.
- A reminder at the stop hook replaces the session's last message, which is what gets graded. Round 2 stopped every imdb session
  for a period it had applied (an integer year column the resolution could not read; fixed) and the agents answered the
  reminder. The stop text now asks for the complete answer again.
- `probe-answer` (round 2 only): 12 of 24 against 18 of 24 for `probe`. Its rule against a second answer for another reading made
  agents keep one reading, the wrong one as often as the right one, and removed the mention that lenient validators accept.
  The rule is gone; the share-as-decimal rule stays, off by default.
- Not reached by any warning: a condition the agent adds on its own (DEPS q1), a fork the agent resolves the other way after
  seeing both (crmarenapro q12), a sound join the agent distrusts (GITHUB_REPOS q1).

Outside that harness:

```python
from dabcheck.stepcheck.session import Session, render
session = Session(state_dir, DAB_ROOT, dataset)                       # one directory per agent session; card.json inside it is optional
new = session.observe(tool_name, tool_input, tool_output)             # after each tool call
if new: send_to_agent(render(new))
last = session.finish()                                               # when the agent is about to answer
```

```
python -m dabcheck card --question query.json --description db_description.txt --output card.json     # needs a key
python -m dabcheck stepcheck events.jsonl --card card.json --fork-notices                              # exit code 2 when warnings fire
python experiments/exp_stepcheck_replay.py --digest <dir> --review results/failure-review --probes --no-api   # offline replay, no API call
```

### Program search before the run: `dabcheck.keysearch` (identifier keys) and `dabcheck.extractsearch` (values in text)

The probes tell an agent that a step lost rows; they cannot tell it how to decode a key family or read every phrasing of a
number, and on cve, usaspending and DEPS that is where its runs fail. Before the run, these modules search a small space of
programs for the transformation itself, choose it by invariants that hold on the data without the questions' answers, and
apply it to the whole column. `experiments/derive_tables.py` writes the results as one more SQLite database for the agent.

| | `keysearch` (cve keys) | `extractsearch` (DEPS, krama, yelp) |
|---|---|---|
| Primitives | the corruption kinds the hint names: parts of the id (year, number, prefixes and suffixes), reverse, zero-pad, hexadecimal, base 36, affine a*x+b (solved, not enumerated), interleaving, OCR digits, one inserted fragment | number grammars (comma, space-grouped thousands), phrasings around an anchor word learned from the column, date field orders per date shape, label-list segmenters |
| Examples / signal | KEV notes cite the NVD page of the entry's CVE: 1,573 (noisy key, CVE) pairs in the data | coverage of rows that mention the anchor, no truncated capture, one value per row, a number not claimed by two anchors, count / rate consistent with the population table |
| Choice | templates by greedy set cover over the examples; a reading must explain every digit of the key; the shape of the inserted fragment is learned per template and weighs competing readings; registry and publication-year checks across tables | best program by the data objective; agent-style programs are run through the same pipeline as baselines |
| Not used | DAB's corruption code (`manual_querycode/corrupt.py`) is called only as a black box to confirm decodings in the evaluation | ground truth, except to evaluate |

Offline results (`experiments/results/cve_keysearch.json`, `extract_search.md`):

- cve: 43 templates explain 1,444 of the 1,573 pairs. Held-out (learned on 70%, tested on 30%): 368 of 472 keys decode to
  their cited CVE, 45 to another id, 56 to none. With the best reading per key (cutoff chosen on the labelled KEV keys):
  q9 = 8 (truth 8), q3 = 1,313 (1,262), q8 = 49 (58), q1 = 2 (4). Agents in the failure review answered q8 with 244 and
  q3 with a year proxy; none decoded more than a few families.
- extraction: DEPS q1 and q2, krama q4 and q6, yelp q4 and q7 pass their official validators from the found programs; the
  agents' own programs from the failure review, run through the same pipeline, reproduce their failures. krama q4 and q6
  use question-specific steps on top of the search (the population table check, per-indicator thresholds). usaspending is
  not recoverable: 9,744 of 10,266 amounts are prose bands with no digits.

### Harness integration

- `native104.py --checks` (needs `--trial`): stages the package in each task's working directory and
  appends `dabcheck/AGENT_INSTRUCTIONS.md` to the prompt; the run is labelled condition
  `description+hints+checks` and written to `<tag>-checks-104x3/trialN`. The sandbox has no network,
  so only the code-only checks run inside it.
- `dabcheck.harness.post_run_verify(folder, question, schema, llm)`: recovers SQL from
  `events.jsonl` (Codex and Claude Code formats), verifies the last queries with the chosen
  methods, writes `checks.json`; `continue_with_warnings` builds the message for a second round.

## Offline validation results

Produced by `experiments/*.py` on the pinned DataAgentBench data (`experiments/results/*.md`):

- `imdb_join_audit.md`: keyword.id vs movie_keyword.keyword_id -- raw 0 matched keys, numeric_id 134,170;
  q10 keyword filter 2,371 vs 21,046 movies; two warnings fire.
- `deps_extraction.md`: naive regex 67% coverage with 18 truncations (material-ui 522); pipeline 100%
  coverage, all five q2 ground-truth fork counts exact.
- `usaspending_amounts.md`: 681 of 10,266 amount rows are exact formats (6.6%); coverage warning fires.
- `cve_fdj.md`: oracle (DAB corruption code + KEV notes) reproduces q3 = 1262; FDJ T = 0.9, delta = 0.1 with
  hand-written code features: CNF `(digit_stream_edit <= 12 OR family_decoders <= 0)`, recall 0.991,
  precision 1.000, but refinement still touches ~97% of the cross product because the hand-written
  features are weak -- feature quality, which the LLM generation loop supplies, is what buys the cost reduction.
- `crm_sql_verify.md`: signed-date vs created-date SQL give different agents on the real data; synthetic
  execution accepts the former and rejects the latter; intent cards flag the date field.

`dabcheck.stepcheck`, probes, offline replay (no agent is run and no API is called; these numbers say which warnings would
have been sent, not whether a warning changes an answer). Two sets of finished runs:

- `stepcheck_digest_probes.md`: the 104-question runs of the failure review (branch `analysis-tmp`, `digest.tar.gz`): the 61
  questions any run got wrong, four runs each (terra original and run 1, Haiku runs 1-2), 243 graded runs, with the review's
  category and first-divergence step for every wrong run. No cards (no API), so defect probes only. Outputs in the digest are cut.
- `stepcheck_smoke_probes.md`: the October pilot, 162 Haiku runs of the 54-question release with DAB's own tools, with cards.

Both sets were used while writing the probes, so these are development numbers.

| Runs | Graded wrong: with a defect warning | Graded right: with a defect warning | Fisher p | Any warning, wrong / right |
|---|---|---|---|---|
| 104 questions (243) | 20 of 166 (12%) | 8 of 77 (10%) | 0.83 | 28 of 166 (17%) / 12 of 77 (16%) |
| pilot (162) | 17 of 55 (31%) | 16 of 107 (15%) | 0.02 | 26 of 55 (47%) / 31 of 107 (29%) |

Before `filter_values`, the key-rule change and the coverage / encoding split (November 29): 12 of 166 and 6 of 77 (p = 1.00) on the
104-question runs, 12 of 55 and 13 of 107 (p = 0.11) on the pilot.

104-question runs, wrong runs with any warning by reviewed category (in brackets: before): identifier joins 10 of 39 (5), cohort
and aggregation 7 of 30 (2), extraction 3 of 27 (3), temporal 2 of 21 (1), execution 1 of 20 (1), semantic classification 3 of 17
(0), answer format 2 of 12 (0). The categories of the midpoint talk hold 117 of the 166 wrong runs; the probes reach 22 of them,
19 at or before the step the review names as the first divergence.

What `filter_values` adds there: music_brainz q1 (both Haiku runs wrong: the title filter misses 'GetMe Bodied', the review's
cause); crmarenapro q2 and q7 (an id compared with its '#'-prefixed spelling, a title with trailing spaces: 0 rows); cve q1
(`LIKE 'cpe:2.3:a:asf%'` misses 392 rows that spell it 'ASF'); imdb q9 (14 company names spell Lionsgate as 'Lions Gate', and the
four writing-credit labels are in `cast_info.note`, not in `role_type.role`); imdb q6 (`join_keys`: 2,490 of a sample of 4,025
keyword ids lost to leading zeros, the review's cause for that run). The same notices reach right runs at steps where the agent
was still looking for the column that holds a word.

What fires there, and whether it is the reviewed cause:

- DEPS_DEV_V1 q2 (Haiku, wrong): `(\d+) forks` reads '1,783' as 783 in 18 values and misses 154 that say "forks count of N".
  The review names the same pattern at the same step.
- DEPS_DEV_V1 q1 (Haiku, both runs wrong): `(\d+) stars` matches 571 of the 739 values that mention stars. Same cause as the review.
- GITHUB_REPOS q1 (terra and Haiku, wrong): the join `files.id = contents.id` finds a partner for 2% of a key sample. The review:
  the join returned nothing and the agent fell back to the contents sample.
- cve (six runs wrong, three right): the agent's CVE pattern matches a fraction of the keys that mention CVE (809 of 4,109 for
  `CVE-\d{4}-\d+`). True, and the agents already know they cannot decode the rest.
- yelp q3 (terra, wrong): the string filter on `review.date` keeps 65 of 211 reviews of 2018; the review's first divergence is
  that step. The same finding appears in three runs graded right, which re-did the filter later.

What the two sets say together:

- The agent decides which probes fire. The pilot agents write short SQL and fail on formats (date and key probes: 18% of wrong
  runs before the extraction probes existed). The Claude Code and Codex agents inspect formats first and put filters and joins
  in SQL inside Python; there the date and key probes reach about 2% and the extraction and match-rate probes the rest.
- On the 104-question runs a warning is as frequent on right runs as on wrong ones; on the pilot it is about twice as frequent on wrong runs. A defect in a right run is either repaired later by the agent
  (yelp q6, yelp q3), irrelevant to the answer, or the grade is lenient: stockindex q2 in the pilot is graded right in three runs
  that use a third of 2018's trading days and name two indices (IXIC, GSPTSE) where the ground truth and a recomputation on
  parsed dates give IXIC only.
- Expected effect on accuracy, if every warned wrong run were repaired: 12 runs over four sweeps, about 3 questions of 104 per
  sweep. About half of the 12 name the reviewed cause. Two sweeps differ by 2.9 questions (SD) without any intervention, so the
  full benchmark cannot show this; a targeted set (the questions above, several trials per condition) can.
- Tried and dropped: a check of the final answer (a number no command printed, hedged wording) fires on 43% of wrong and 47% of
  right runs in the digest.
- Not covered: fork probes on the 104 questions (no cards yet); SQL assembled with f-strings (about 200 code blocks); the
  failures that are about a definition, a classification, an as-of rule or the answer format.

Earlier stages of the same module, kept for the record:

`dabcheck.stepcheck`, first version: card choice enforced, rules and LLM tier (`stepcheck_replay_pilot.md`, needs a key for the cards and the LLM tier; about $0.5 of
Haiku calls in total by the script's estimate). The runs are the October pilot's 162 finished Haiku runs (54 questions x 3,
DAB tool calls; 55 graded wrong, 107 right), with one Haiku-written card per question. No agent was run, so this measures
which warnings would have been sent, not whether a warning changes an answer. The same runs were used while writing the
rules, so these are development numbers.

| Tier | Runs graded wrong (55): conflict / fork / absent / any | Runs graded right (107): conflict / fork / absent / any |
|---|---|---|
| rules | 0 / 12 / 3 / 13 (24%) | 6 / 12 / 6 / 20 (19%) |
| rules + LLM tier | 2 / 19 / 2 / 21 (38%) | 9 / 24 / 5 / 33 (31%) |

- Warnings do not separate wrong runs from right runs (any warning: Fisher p = 0.54 for rules, 0.38 with the LLM tier;
  the three runs of a question are not independent, so these p-values are optimistic).
- The card takes the agent's reading where the question is ambiguous. For crmarenapro q12 the Haiku card puts April 2023
  on `Opportunity.CreatedDate` and lists `Contract.CompanySignedDate` only as an alternative; a Sonnet-written card does the
  same. A conflict warning therefore never fires on q12; the fork notice fires at the first tool call of all three runs.
  All six rule-tier conflict warnings are on runs graded right (the card and the agent chose different date columns).
- The fork notices reach 9 questions with a date fork: every run of crmarenapro q12 and yelp q3 (all wrong) and every run of
  crmarenapro q5, q10 and yelp q6 (all right).
- Most failures here are outside what the rules check: by the pilot's labels, 15 of 55 are question misinterpretation (for
  example what counts as "non-Python", or whether agents with zero transfers count), 12 a wrong filter and 9 text
  extraction. No card has an as-of rule or a population that keeps unmatched entities, so those two rules never had a
  chance to fire.
- The LLM tier trades precision for reach. A first version of its instructions gave conflict warnings on 14 wrong and 29
  right runs, and two of them named the labelled cause exactly (bookreview q2: the literal phrase "written in English";
  GITHUB_REPOS q3: Shell as primary language only). After restricting it to what the question states, conflicts fell to
  2 and 9, those two were lost, and the three GITHUB_REPOS q1 runs still get a notice on the "non-Python" population at or
  before the labelled root-cause turn.
- The extractor read a filter, join, aggregate or ranking in 814 of 1,609 tool calls (51%).
- Not covered: the 104-question trajectories (Claude Code and Codex `events.jsonl`). The readers for those formats are
  tested on constructed events only.
