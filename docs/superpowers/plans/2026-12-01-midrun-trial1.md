# Mid-run intent checks: implementation through trial 1

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the mid-run intent-check method and run trial 1 (conditions B, M, G, P, S) on Great Lakes.

**Architecture:**
- **New code only.** No existing file changes behaviour; `native104.py`, `finalize104.py`, `codex104/`, `dabbench/` and
  the existing `dabcheck` modules stay as they are.
- A new entry script `midrun104.py` imports `native104` and reuses its functions:
  - setup, sandbox settings, preflight, sessions, grading, `sqlverify_round`;
  - it wraps the command and settings it builds: it drops `--bare`, adds the replacement flags, and adds the hook.
- The new package `dabcheck/midrun/` holds the method: card, steps, check, warn, ledger, hook, replay.
- Analysis goes in `experiments/midrun_report.py`.

**Tech Stack:** Python 3.12, sqlglot, pandas, pymongo/bson, anthropic (via `dabcheck.llm.LLM`), pytest, Slurm, Claude Code 2.1.317.

**Spec:** `docs/superpowers/specs/2026-11-30-midrun-intent-checks-design.md` (FINAL v4). Deviation recorded here:
- The spec's Sec. 9 says "`native104.py` changes". By team decision these live in `midrun104.py`.
- Blocks run as parallel Slurm jobs, each with its own mongod port, instead of a chain.
- The final-report steps that would otherwise come from `finalize104.py` live in `midrun104.py finalize`.

## Global Constraints

Applies to every task:
- Do not modify existing files except: `.gitignore` (add `.venv/`), and new docs. Existing tests must stay green.
- Agent model and every method LLM: `claude-haiku-5-5`. LLM calls go through `dabcheck.llm.LLM(model=M, cheap_model=M, allowed_models={M}, ...)`.
- Checker: `cache=False`. Per question budget: $0.15. Job safety cap: $60.
- Hook timeout: 60 s. The hook process always exits 0. On any failure it prints nothing to stdout.
- Warnings:
  - at most 3 delivered per question;
  - one per `(field, used)` pair;
  - every would-warn is logged, whether delivered or not.
- Warning text is exactly the M and G templates in spec Sec. 5.3.
- Prompt examples inside card and check prompts are synthetic. No DAB dataset name, table name or question text may
  appear in `dabcheck/midrun/*.py`.
- Slurm: `--account=cse584f26_class --partition=standard`, wall time ≤ 08:00:00, 6 concurrent sessions per job.
- Cluster paths:
  - repo deploy at `/home/minhyeok/dab-midrun`, a separate clone of this repository on branch `midrun`;
  - `strict` and `runtime` are symlinks to `/home/minhyeok/llm-data-agent-benchmark/{strict,runtime}`;
  - outputs under `$DAB_SCRATCH/dab-artifacts/haiku-claude-midrun-<C>-104x3/trial<N>`;
  - cards under `$DAB_SCRATCH/dab-midrun/cards`.

## Review Focus

Each of these has a test in the task that owns the code.
1. Hook input with an unknown tool, or a missing `tool_response`. Expected: logged, no output, exit 0 (Task 4).
2. Malformed SQL, Python with a syntax error, or a command that is not SQL or Python. Expected: `extract_ops`
   returns `[]` and does not raise (Task 2).
3. Missing or empty `card.json`. Expected: no checks and no delivery, logged as `card_empty` (Task 4).
4. Budget exhausted mid-question. Expected: the remaining checks are logged with `error='budget'`, nothing is
   delivered (Task 3).
5. Deny list. Expected: the agent's settings deny `card.json`, `midrun_checks.jsonl`, the cards root, the old repo's
   `results/`, every other midrun condition directory, and every directory denied by `native104.protected_paths()`
   (Task 5).

---

### Task 1: Card builder (`dabcheck/midrun/card.py`, `dabcheck/midrun/mongo_schema.py`)

**Files:**
- Create: `dabcheck/midrun/__init__.py`, `dabcheck/midrun/card.py`, `dabcheck/midrun/mongo_schema.py`
- Test: `tests/test_midrun_card.py`

**Interfaces:**
- Consumes: `dabcheck.llm.BaseLLM.json(user, system, model=..., max_tokens=..., tag=...)`;
  `dabcheck.sqlverify.schema.render_schema(Schema)`; `dabcheck.dabdata.DABDataset(root, name).sql_schemas()`.
- Produces:
  - `CARD_KEYS: tuple[str, ...]`, which equals `('population','filters','event_date_field','time_window','as_of_logic','aggregate','denominator','group_by','ranking','output','forks')`.
  - `build_card(question: str, description: str, schemas: dict, llm, mongo: dict[str, list[str]] | None = None) -> dict`
    - The result has every key in `CARD_KEYS`, plus `status`: `'ok'` or `'empty'`.
    - Each fork has the shape `{field, options: [{reading, columns}], preferred, reason}`.
  - `empty_card(reason: str) -> dict`, with `status='empty'` and `reason`.
  - `validate_card(card: dict) -> list[str]`, the list of errors (empty when valid).
  - `build_all(root: Path, out: Path, llm, tasks: list[tuple[str,int]], retries: int = 2) -> dict`
    - writes `out/<ds>/query<q>.json` and `out/MANIFEST.json`
      (`{"cards": {"<ds>/<q>": {"sha256", "status"}}, "cost_usd"}`);
    - reads the question and description with `codex104/run.py`'s `prompt()` strings (query.json, db_description,
      db_description_withhint).
  - `mongo_fields(root: Path, dataset: str, sample: int = 200) -> dict[str, list[str]]`
    - returns `{collection: sorted field paths}` from the dataset's mongo dump folder (`db_config.yaml`
      `dump_folder`), using `bson.decode_file_iter`.

- [ ] **Step 1: Write failing tests**
  - `test_build_card_has_all_keys_and_forks`: a MockLLM returns a card with one fork whose options are two date columns.
    Assert `set(CARD_KEYS) <= card.keys()`, `card['status']=='ok'`, and `card['forks'][0]['preferred']` is in the
    option readings.
  - `test_build_card_invalid_json_retries_then_empty`: the MockLLM returns `'not json'` three times.
    `build_all` writes a card with `status=='empty'`.
  - `test_prompt_lists_columns_before_choosing`: the captured prompt contains the instruction "list every schema column
    that could fill" and the rendered schema.
  - `test_mongo_fields_reads_bson` (tmp dir with a small bson file written via `bson.encode`).
- [ ] **Step 2:** Run `.venv/bin/python -m pytest tests/test_midrun_card.py -q` and expect FAIL.
- [ ] **Step 3:** Implement. The system prompt is reused in spirit from `sqlverify/cohort.py:SYSTEM`. The one
  synthetic example uses an invented `orders` table with `created_at` vs `shipped_at`.
- [ ] **Step 4:** Run the tests and expect PASS.

### Task 2: Step text and operation extraction (`dabcheck/midrun/steps.py`)

**Files:** Create `dabcheck/midrun/steps.py`; Test `tests/test_midrun_steps.py`

**Interfaces:**
- Produces:
  - `@dataclass Op`, with fields:
    - `kind: str`, one of `'date_filter','window','join','groupby','rank','filter'`;
    - `field: str`, one of the `CARD_KEYS` fields;
    - `columns: list[str]`, `literals: list[str]`, `snippet: str` (≤ 400 chars).
  - `step_text(hook_input: dict, work: Path, files: dict[str,str] | None = None) -> str | None`
    - Bash: the `command` plus the contents of any `python X.py` / `python3 X.py` target. The content comes from
      `files[X]` if given (replay), otherwise from `work/X`.
    - Write/Edit: returns `None` (recorded by the hook, not checked).
  - `extract_ops(text: str) -> list[Op]`
    - SQL statements via `dabcheck.harness.sql_from_events`-style regex and then `sqlglot.parse`;
    - Python via `ast` on heredoc bodies and file contents;
    - pymongo filter dicts (`$match`, `$gte`, `$gt`, `$lt`, `$lte` with date-like literals).
  - Field mapping:
    - date predicate or date literal → `event_date_field` (kind `date_filter`, columns = compared column, literals
      = dates);
    - JOIN / `.merge` → `population` (kind `join`);
    - GROUP BY / `.groupby` with an aggregate → `aggregate` (kind `groupby`);
    - ORDER BY + LIMIT / `.sort_values().head()` / `.nlargest` → `ranking` (kind `rank`);
    - other WHERE / boolean mask → `filters` (kind `filter`).
  - Peeks are not operations: `SELECT * ... LIMIT n` with no WHERE, `.head()` alone, `PRAGMA`, `information_schema`.

- [ ] **Step 1: Write failing tests (synthetic snippets only)**
  - `test_sql_date_filter`: `SELECT o.owner, AVG(julianday(c.signed)-julianday(o.created)) FROM opp o JOIN con c ON o.id=c.opp WHERE o.created >= '2023-04-01' AND o.created < '2023-05-01' GROUP BY o.owner ORDER BY 2 LIMIT 1` → kinds include `date_filter` (columns contain `created`, literals contain `2023-04-01`), `join`, `groupby`, `rank`.
  - `test_pandas_startswith_date`: `df = df[df.CreatedAt.str.startswith("2023-04")]` → `date_filter` with `CreatedAt`.
  - `test_pandas_merge_groupby_nlargest`: produces `join`, `groupby` and `rank`.
  - `test_pymongo_match_dates`: `coll.find({"ts": {"$gte": "2021-01-01", "$lt": "2022-01-01"}})` → `date_filter` on `ts`.
  - `test_peek_is_not_an_op`: `SELECT * FROM t LIMIT 5` → `[]`.
  - `test_garbage_never_raises`: for `["", "ls -la", "python -c 'def('", "SELECT FROM WHERE ((", "\x00"]`, `extract_ops` returns a list.
  - `test_step_text_reads_executed_file` (tmp work dir with `a.py`); `test_step_text_replay_files_dict`.
- [ ] **Step 2:** The tests fail. **Step 3:** Implement. **Step 4:** The tests pass.

### Task 3: Check, warn and ledger (`check.py`, `warn.py`, `ledger.py`)

**Files:** Create `dabcheck/midrun/check.py`, `warn.py`, `ledger.py`; Test `tests/test_midrun_check.py`

**Interfaces:**
- Consumes: `Op` and `extract_ops` (Task 2); card dict (Task 1).
- Produces:
  - `@dataclass Verdict`, with fields:
    - `field: str`, `kind: str`, `verdict: str` (`consistent|mismatch|unclear`), `source: str` (`rule|llm`);
    - `used: str`, `preferred: str`, `reason: str`;
    - `cost_usd: float = 0.0`, `latency_s: float = 0.0`, `error: str | None = None`.
  - `check_op(card: dict, op: Op, llm) -> Verdict`
    - Rules first:
      - `date_filter`: the column is not among the preferred fork option's `columns` for `event_date_field` (case-
        and underscore-insensitive), or a literal date lies outside `time_window` with inclusivity applied → mismatch;
      - `rank`: the LIMIT differs from `ranking.limit` → mismatch;
      - `as_of_logic` is set and the op is a join with no date column in its condition → mismatch.
    - Otherwise one `llm.json` call returning `{verdict, used, preferred, reason}`. With `llm=None`, the result is
      `unclear`.
  - `check_ops(card, ops, llm) -> list[Verdict]`.
  - `M_TEMPLATE: str`, `G_TEMPLATE: str`: exact spec text with `{n} {used} {field} {preferred} {reason}` placeholders.
  - `class WarnState`:
    - `WarnState(path: Path)` persists `{step, delivered_keys, delivered_count}` as JSON;
    - methods `next_step() -> int`, `should_deliver(v: Verdict) -> bool` (false when the key was delivered or
      `delivered_count >= 3`), `mark(v)`.
  - `render(condition: str, n: int, v: Verdict) -> str`, the M or G text.
  - `render_post_run(would_warns: list[dict]) -> str | None`
    - M text for at most 3 distinct `(field, used)` keys, prefixed by "A checker reviewed the steps of your previous
      session:";
    - `None` when the list is empty.
  - `class Ledger`:
    - `Ledger(path: Path, per_question: float = 0.15, job_cap: float = 60.0)`;
    - `remaining(qkey: str) -> float`, `charge(qkey: str, usd: float) -> None`, file-locked with `fcntl.flock`.

- [ ] **Step 1: Write failing tests**
  - `test_rule_date_column_mismatch`: the card prefers `shipped_at` and the op uses `created_at` → `mismatch`,
    `source=='rule'`.
  - `test_rule_window_inclusive_end`: the card covers `2022-01-01..2022-06-01` inclusive; an op literal `< '2022-06-01'` → mismatch.
  - `test_consistent_needs_no_llm` (the LLM mock raises if called).
  - `test_llm_mismatch_path` (MockLLM).
  - `test_templates_exact` (compare `render('M', 3, v)` to the exact expected string).
  - `test_dedup_and_cap` (4 distinct verdicts → 3 delivered, the 4th not; a repeated key is not delivered).
  - `test_render_post_run_none_when_empty`.
  - `test_ledger_budget_exhausted`: after charges reach 0.15, `remaining == 0`; concurrent charges from 2 processes
    sum correctly.
- [ ] **Step 2:** The tests fail. **Step 3:** Implement. **Step 4:** The tests pass.

### Task 4: Hook and replay (`hook.py`, `replay.py`)

**Files:** Create `dabcheck/midrun/hook.py`, `dabcheck/midrun/replay.py`; Test `tests/test_midrun_hook.py`

**Interfaces:**
- Consumes: Tasks 1-3.
- Produces:
  - `hook.py` runs as a script: `python -I <PROJECT>/dabcheck/midrun/hook.py --folder F --condition C --model M [--noop]`.
    - First lines: `sys.path.insert(0, str(Path(__file__).resolve().parents[2]))`.
    - `main(argv: list[str], stdin: TextIO, stdout: TextIO) -> int` returns 0 always. All work runs inside
      `try/except BaseException`, `SystemExit` included.
  - Behaviour:
    1. Parse the hook JSON. `work = F/'work'`.
    2. Load `F/'card.json'`. If it is missing or empty, log `card_empty`.
    3. Call `step_text`, then `extract_ops`, then `check_ops` with `LLM(model=M, cheap_model=M, allowed_models={M}, cache=False, budget_usd=ledger.remaining(qkey))`.
       The ledger is at `F.parents[2]/'midrun-ledger.json'` (trial level) and `qkey = F.parent.name + '/' + F.name`.
    4. Append one JSON line per verdict, or one per unchecked step, to `F/'midrun_checks.jsonl'`. Fields:
       `step, tool_use_id, tool_name, condition, op, verdict fields, would_warn (verdict=='mismatch'), delivered, round, ts`.
    5. Deliver only when the condition is `M` or `G` and `WarnState.should_deliver`. Print
       `{"hookSpecificOutput":{"hookEventName":"PostToolUse","additionalContext": text}}` with one or more texts
       joined by a blank line.
    6. `round` comes from env `MIDRUN_ROUND` (default 1).
  - `--noop` logs `{step, tool_use_id, tool_name, noop: true}` and prints nothing (used for phase E).
  - `replay.py`:
    - `replay_events(events: Path, card: dict, llm) -> list[dict]` walks Claude Code `stream-json` tool_use blocks
      in order, tracks Write content for `files`, and calls `step_text`, `extract_ops` and `check_ops`.
    - CLI: `python -m dabcheck.midrun.replay --cards DIR --runs RUNS_DIR --datasets a,b --out OUT.jsonl`.

- [ ] **Step 1: Write failing tests** (run the script with `subprocess` and `sys.executable -I`):
  - `test_hook_exit0_on_bad_args`.
  - `test_hook_exit0_on_garbage_stdin`.
  - `test_hook_unknown_tool_logs_no_output`.
  - `test_hook_missing_card_logs_card_empty`.
  - `test_hook_delivers_in_M_not_in_B`. A tmp folder with a card and a Bash step using the wrong date column.
    `DABCHECK_MIDRUN_FAKE_LLM=1` makes the hook use a MockLLM that returns `unclear`, so only the rule path fires.
    Assert M prints `additionalContext` that starts with `CHECK (step 1):`, and B prints nothing but logs
    `would_warn: true`.
  - `test_hook_G_text_generic`.
  - `test_hook_noop`.
  - `test_replay_on_fixture_events` (a small synthetic `events.jsonl` with Write + Bash `python a.py`).
- [ ] **Step 2:** The tests fail. **Step 3:** Implement. **Step 4:** The tests pass.

### Task 5: Harness entry `midrun104.py` (no edits to existing files)

**Files:** Create `midrun104.py`; Test `tests/test_midrun_harness.py`

**Interfaces:**
- Consumes:
  - `native104.configure`, `setup`, `claude_setup` (through `setup`), `agent_command`, `preflight`, `run_session`,
    `sqlverify_round`, `database_preflight`, `protected_paths`, `outside_own`, `TASK_ENTRIES`, `KEYS`, `ROOT`,
    `METHOD_ARTIFACTS`, `SCRATCH`;
  - `codex104/run.py`: `prompt`, `official_grade`, `stats`, `all_tasks`, `write`, `digest`, `PIN`;
  - `report.generate`.
- Produces a CLI `midrun104.py <cmd>`:
  - `preflight --condition C --trial N`
  - `cards [--datasets ...]`
  - `task --condition C --trial N --task DS:Q --sockets PATH`
  - `block --trial N --block i --blocks n [--conditions B,M,G,P,S] [--port P]`
  - `equivalence --questions DS:Q,...`
  - `finalize --condition C --trial N`
  - `submit --trial N --blocks n [--pilot DS:Q,...]`
- Key functions:
  - `tag(c) -> 'haiku-claude-midrun-'+c`;
  - `out_dir(c, n) -> METHOD_ARTIFACTS/f'{tag(c)}-104x3'/f'trial{n}'`;
  - `CARDS = SCRATCH/'dab-midrun/cards'`.
- Configure: call `native104.configure('claude', None, n)`, then set `native104.OUT = out_dir(c, n)` and keep
  `native104.METHOD = None`.
- Command transform:
  - `midrun_command(cmd: list[str], simple: bool) -> list[str]` removes `'--bare'` and appends
    `['--setting-sources', '', '--strict-mcp-config', '--disable-slash-commands', '--include-hook-events']`.
  - The variant (`CLAUDE_CODE_SIMPLE=1` or not) is read from `docs/midrun/equivalence.json` key `variant`.
    The default before E is `'simple'`.
- Settings transform:
  - `add_hook(home: Path, folder: Path, condition: str, model: str, noop: bool=False)` rewrites
    `home/'settings.json'` and adds
    `hooks.PostToolUse = [{"matcher": "*", "hooks": [{"type": "command", "command": "<venv>/bin/python -I <PROJECT>/dabcheck/midrun/hook.py --folder <folder> --condition <C> --model <M>", "timeout": 60}]}]`.
  - It also appends to `permissions.deny` and `sandbox.filesystem.denyRead`: `CARDS`, every other midrun condition
    directory, and `/home/minhyeok/llm-data-agent-benchmark/{results,review-notes.json,README.md,.git}`.
    `<folder>/card.json` and `<folder>/midrun_checks.jsonl` are already outside `work` and are denied by
    `outside_own` when they are listed in `TASK_ENTRIES`. That list is extended at import time in `midrun104` only:
    `native104.TASK_ENTRIES += ['card.json','midrun_checks.jsonl','midrun_state.json','events_round2.jsonl']`.
    This is a runtime extension in the new process only; no file is edited.
- One task, `run_task(c, ds, q, sockets, pf) -> dict`, mirrors `native104.one`:
  - copies `CARDS/ds/query{q}.json` (or `empty_card`) to `folder/card.json`;
  - uses the transformed command and settings;
  - for S: calls `native104.sqlverify_round` with env `MIDRUN_ROUND=2`. The verifier uses
    `DABCHECK_CACHE_DIR=<out>/verifier-cache` (cold); if `LLM` has no env hook, pass `cache_dir` by building the LLM
    in `midrun104`.
  - for P: if `midrun_checks.jsonl` holds round-1 would-warns, it builds the round-2 prompt with
    `methods.round2_prompt`-style framing and `render_post_run`, then calls `native104.run_session` with
    `events_round2.jsonl`. The round-2 answer is graded, and the round-1 answer is kept as `answer_round1.txt`.
  - writes `result.json` with the `native104.one` fields plus `condition`, `midrun_variant`, `would_warn_count`,
    `delivered_count`, `checker_cost_usd`, `checker_latency_s`, `round2_ran`.
- Services: `services_port(project, root, rt, port)` is a copy of `native104.services` with the mongod `--port` and
  the socket name parameterised. `MONGO_URI` and `connections.json` are rewritten to the port's socket after
  `setup`. The default port is `27017 + (SLURM_JOB_ID % 1000) + 1`.
- Block: a seeded shuffle (seed = trial*1000 + block) of `(condition, ds, q)` over the block's questions (questions
  split into n contiguous chunks of `all_tasks`). It runs 6 at a time, each in a subprocess
  `midrun104.py task ...`. A preflight runs per condition first (one `claude_preflight` each).
- Equivalence: for each question and each variant in `('bare', 'simple', 'plain')`, it runs one session.
  - The session uses a host-local logging proxy (`dabcheck/midrun/proxy.py`): `ANTHROPIC_BASE_URL` points to it, it
    forwards to `https://api.anthropic.com`, and it writes request bodies to `requests.jsonl`.
  - The hook runs the real shadow checker (condition B); `bare` has no hook.
  - The results go to `dabcheck/midrun/equivalence.py: compare(dirs) -> dict`:
    - system prompt and tool schemas equal;
    - per request after a tool_result, the added content types are only the assistant turn and the tool_result;
    - the init event fields are equal;
    - the client-home file lists are equal.
  - Output: `docs/midrun/equivalence.json` with `variant`.
- Submit: writes `slurm/midrun-t{N}-b{i}.sbatch` (account `cse584f26_class`, `--cpus-per-task=6 --mem=32G --time=08:00:00`)
  plus a finalize job with `afterok` on all blocks, and runs `sbatch`.

- [ ] **Step 1: Write failing tests (local, no cluster):**
  - `test_midrun_command_drops_bare`.
  - `test_add_hook_settings` (tmp home; assert the hook command, `timeout==60`, the deny entries present, and the
    original deny entries kept).
  - `test_task_entries_extended_only_in_process`: importing `midrun104` extends the list; `native104.py` on disk is
    unchanged (git diff empty).
  - `test_block_shuffle_deterministic`.
  - `test_equivalence_compare_fixture`: two fixture request logs, one with an extra system-reminder block → fail.
  - `test_proxy_logs_and_forwards` (a local fake upstream via `http.server`).
- [ ] **Step 2:** The tests fail. **Step 3:** Implement `midrun104.py`, `dabcheck/midrun/proxy.py`,
  `dabcheck/midrun/equivalence.py`. **Step 4:** The tests pass. Existing tests are still green.

### Task 6: Split and report (`split.py`, `experiments/midrun_report.py`)

**Files:** Create `dabcheck/midrun/split.py`, `experiments/midrun_report.py`; Test `tests/test_midrun_report.py`

**Interfaces:**
- Produces:
  - `make_split(history: dict[tuple[str,int], int], categories: dict[tuple[str,int], str], datasets: list[str], min_targets: int = 3) -> dict`
    - `history` holds five-run pass counts from `experiments/stats_methods.py` inputs; `categories` comes from
      `results/failure-review/both_runs_wrong.csv` (haiku rows).
    - Seed rule: the first seed ≥ 0 where each half has ≥ 3 cohort/temporal questions with history < 5.
    - Returns `{seed, dev: [...], heldout: [...]}`.
  - CLI: `python -m dabcheck.midrun.split --out docs/midrun_split.json`.
  - `midrun_report.py --trial N [--dry-run]`:
    - reads each condition's `runs/*/query*/result.json` and `midrun_checks.jsonl` (or synthetic data with `--dry-run`);
    - writes `results/midrun/trial<N>/`:
      - `summary.md`: correct per condition; reach; would-warn/delivered counts; cost; latency; API errors; the
        same-day comparison table with the old rows as in spec Sec. 6.2, filled from committed results;
      - `first_warns.csv`: the labelling sheet. Each row has a stable id, question, condition hidden behind the id,
        card field, step snippet and the trajectory cut at the step; the mapping is in a separate file;
      - `strict_regrade.csv`: the last line of each answer, regraded by the unchanged validator;
      - multi-candidate flags.

- [ ] **Step 1: Write failing tests:**
  - `test_split_deterministic_and_stratified` (synthetic history);
  - `test_report_dry_run_writes_files`;
  - `test_labelling_sheet_hides_condition`.
- [ ] **Step 2:** The tests fail. **Step 3:** Implement. **Step 4:** The tests pass.

### Task 7: Cluster execution through trial 1 (controller, with the team)

- [ ] P. Preserve:
  - `rsync` the scratch archives `haiku-claude-{fdj,docetl,sqlverify}-104x3-trial1.tar.gz` (and their `.sha256`) to
    the laptop under `~/dab-archives-backup/`;
  - verify the sha256 values;
  - record that `sha256(~/.local/share/claude/versions/2.1.317)` equals `binary_sha256` in an old manifest;
  - commit `docs/midrun/preserve.json`.
- [ ] Deploy: clone the branch to `/home/minhyeok/dab-midrun` and create the `strict` and `runtime` symlinks. Run
  `strict/.venv/bin/python -m pytest tests -q` on a login node; it must be green.
- [ ] E: run `midrun104.py equivalence` in an `salloc`/sbatch job. Commit `docs/midrun/equivalence.json`.
- [ ] Split: commit `docs/midrun_split.json`.
- [ ] Cards: run `midrun104.py cards` (Slurm job). Commit the manifest (sha256 values only).
- [ ] Replay on dev, at most 3 iterations; commit `results/midrun/replay-dev.md`.
- [ ] Pilot on 4 dev questions × 5 conditions, plus a deny probe; commit `results/midrun/pilot.md`; the pilot runs are discarded.
- [ ] Freeze: tag `midrun-freeze`; `midrun_report.py --dry-run`; `docs/midrun/go-no-go.md`.
- [ ] Trial 1: `midrun104.py submit --trial 1 --blocks 4`, then finalize and run `midrun_report.py --trial 1`.
