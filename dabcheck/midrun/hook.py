"""PostToolUse hook: check the step that just ran against the card and, in conditions M and G, warn (spec Sec. 5.4).

    <venv>/bin/python -I <PROJECT>/dabcheck/midrun/hook.py --folder F --condition B|M|G|P|S|R --model M [--noop]
    [--harness claude|codex] [--dataset-dir D (R: the dataset folder whose db_config.yaml and query_dataset/ are probed)]
    <venv>/bin/python -I <PROJECT>/dabcheck/midrun/hook.py --args-file A   (final30: the same arguments as a JSON list in A)

Condition R (final30 data probes, dabcheck.probes) needs no card and no LLM: it reruns the step's own statements with one
harmless change each and delivers DATA PROBE notices (once per key, at most 3 per question; state probe_state.json).
`--harness codex` (final30, Codex CLI) emits the same JSON shape with additionalContext cut to 2,000 characters.

Contract: the process always exits 0 (exit 2 would feed stderr to the model). On any failure it prints nothing to
stdout and logs the error to F/midrun_checks.jsonl when it can. Output, when there is any, is one JSON object:
{"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}.
`--round N` (default 1; env MIDRUN_ROUND is read only as a fallback). Env DABCHECK_MIDRUN_FAKE_LLM=1 uses a MockLLM that answers 'unclear' (tests).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import json, os, time   # noqa: E402

CONDITIONS = ('B', 'M', 'G', 'P', 'S', 'R')
DELIVER = ('M', 'G')
RECORDED = ('Write', 'Edit', 'MultiEdit', 'NotebookEdit')
CONTEXT_LIMIT = 9500
CODEX_CONTEXT_LIMIT = 2000    # final30: a notice reaching a Codex agent is cut to 2,000 characters
LLM_TIMEOUT_S = 15.0       # per API request; with check_ops' 40 s deadline the hook ends well inside its 60 s timeout
LLM_MAX_RETRIES = 1
LLM_TIMEOUT_V2_S = 25.0    # checker v2: one larger call per step (two attempts stay inside the 60 s hook timeout)


class _ArgError(Exception):
    pass


def _expand(argv):
    """`--args-file F` (final30, Codex): the real arguments are the JSON list in F, kept out of the process list."""
    argv = list(argv)
    if len(argv) == 2 and argv[0] == '--args-file':
        v = json.loads(Path(argv[1]).read_text())
        if not (isinstance(v, list) and all(isinstance(x, str) for x in v)): raise ValueError('args file: not a list of strings')
        return v
    return argv


def _parse(argv):
    import argparse

    class P(argparse.ArgumentParser):
        def error(self, message): raise _ArgError(message)

        def exit(self, status=0, message=None): raise _ArgError(message or 'exit')

    p = P(add_help=False)
    p.add_argument('--folder', required=True)
    p.add_argument('--condition', required=True, choices=CONDITIONS)
    p.add_argument('--model', required=True)
    p.add_argument('--noop', action='store_true')
    p.add_argument('--round', type=int, default=None)
    p.add_argument('--checker', type=int, default=1, choices=(1, 2))
    p.add_argument('--harness', default='claude', choices=('claude', 'codex'))
    p.add_argument('--dataset-dir', default=None)   # R: the dataset's own folder (db_config.yaml, query_dataset/)
    return p.parse_args(argv)


def _append(folder: Path, rows) -> None:
    with open(folder / 'midrun_checks.jsonl', 'a') as f:
        for r in rows: f.write(json.dumps(r, ensure_ascii=False, default=str) + '\n')


def _llm(model: str, budget: float, timeout: float = LLM_TIMEOUT_S):
    if os.environ.get('DABCHECK_MIDRUN_FAKE_LLM') == '1':
        from dabcheck.llm import MockLLM
        fake = os.environ.get('DABCHECK_MIDRUN_FAKE_REPLY')      # tests of the v2 path: the reply to give
        if fake: return MockLLM(handler=lambda u, s, t: fake)
        return MockLLM(handler=lambda u, s, t: json.dumps({'verdict': 'unclear', 'used': '', 'preferred': '', 'reason': 'fake'}))
    if model.startswith('gpt-'):   # final30: gpt-5.6-terra through the U-M toolkit (handles HTTPS_PROXY itself)
        from dabcheck.llm import ToolkitLLM
        return ToolkitLLM(model=model, cheap_model=model, allowed_models={model}, cache=False, budget_usd=budget,
                          max_retries=LLM_MAX_RETRIES, timeout=timeout)
    import anthropic
    from dabcheck.llm import LLM
    llm = LLM(model=model, cheap_model=model, allowed_models={model}, cache=False, budget_usd=budget, max_retries=LLM_MAX_RETRIES)
    # dabcheck.llm.LLM has no timeout parameter: replace its client with a short-timeout one
    llm._client = anthropic.Anthropic(api_key=llm.api_key, max_retries=LLM_MAX_RETRIES, timeout=timeout)
    return llm


def _output(args, text: str) -> str:
    """The hook's stdout: one PostToolUse JSON object; for Codex the text is cut to CODEX_CONTEXT_LIMIT characters."""
    if args.harness == 'codex': text = text[:CODEX_CONTEXT_LIMIT]
    return json.dumps({'hookSpecificOutput': {'hookEventName': 'PostToolUse', 'additionalContext': text}})


def _load_card(folder: Path):
    try:
        card = json.loads((folder / 'card.json').read_text())
    except Exception:
        return None
    if not isinstance(card, dict) or card.get('status') != 'ok': return None
    return card


def _run(argv, stdin):
    """Returns the text to print (or None). Raises on any failure; the caller swallows it."""
    args = _parse(argv)
    folder = Path(args.folder)
    if not folder.is_dir(): raise FileNotFoundError(f'folder {folder} does not exist')
    from dabcheck.midrun.warn import WarnState, render
    state = WarnState(folder / 'midrun_state.json')
    raw = stdin.read()
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    step = state.next_step()
    if not isinstance(data, dict):
        _append(folder, [{'step': step, 'condition': args.condition, 'error': 'bad_input', 'ts': time.time()}]); return None
    tool_use_id, tool_name = data.get('tool_use_id'), data.get('tool_name')
    if args.noop:
        _append(folder, [{'step': step, 'tool_use_id': tool_use_id, 'tool_name': tool_name, 'noop': True}]); return None
    rnd = args.round
    if rnd is None:
        try: rnd = int(os.environ.get('MIDRUN_ROUND', '1'))
        except ValueError: rnd = 1
    base = {'step': step, 'tool_use_id': tool_use_id, 'tool_name': tool_name, 'condition': args.condition}
    tail = {'round': rnd, 'ts': time.time()}

    def unchecked(why, **extra):
        _append(folder, [{**base, 'unchecked': why, **extra, 'would_warn': False, 'delivered': False, **tail}])
        return None

    if args.condition == 'R':   # data probes (final30 Task 7): deterministic, no card and no LLM
        return _run_probes(args, data, folder, base, tail, step)

    if not isinstance(tool_name, str): return unchecked('bad_input')
    if 'tool_response' not in data: return unchecked('no_tool_response')
    card = _load_card(folder)
    if card is None: return unchecked('card_empty')
    from dabcheck.midrun.steps import step_text, extract_ops
    text = step_text(data, folder / 'work')
    if text is None:
        if tool_name in RECORDED:
            path = (data.get('tool_input') or {}).get('file_path') if isinstance(data.get('tool_input'), dict) else None
            return unchecked('recorded', file_path=path)
        return unchecked('not_checked_tool')
    ops = extract_ops(text)
    if not ops: return unchecked('no_ops')

    from dataclasses import asdict
    from dabcheck.midrun.check import check_ops
    from dabcheck.midrun.ledger import Ledger
    ledger = Ledger(folder.parents[2] / 'midrun-ledger.json')
    qkey = folder.parent.name + '/' + folder.name
    remaining = ledger.remaining(qkey)
    llm, llm_error = None, None
    if remaining > 0:
        try: llm = _llm(args.model, remaining, LLM_TIMEOUT_V2_S) if args.checker == 2 else _llm(args.model, remaining)
        except Exception as e: llm_error = f'{type(e).__name__}: {str(e)[:200]}'
    from dabcheck.midrun import ledger as ledger_mod
    if args.checker == 2:
        return _run_v2(args, data, folder, card, text, ops, llm, llm_error, remaining, ledger, qkey, base, tail, step)
    texts = []

    def on_verdict(op, v):
        # charged and logged as each verdict is produced: a kill at the hook timeout loses at most one row
        if v.cost_usd: ledger.charge(qkey, v.cost_usd)
        if llm_error and v.error == 'no_llm': v.error = llm_error
        would = v.verdict == 'mismatch' and not v.error
        delivered = False
        if would and args.condition in DELIVER and state.should_deliver(v):
            text_v = render(args.condition, step, v)
            if sum(len(t) + 2 for t in texts) + len(text_v) <= CONTEXT_LIMIT:
                state.mark(v); texts.append(text_v); delivered = True
        row = {**base, 'op': asdict(op), **asdict(v), 'would_warn': would, 'delivered': delivered, 'round': rnd, 'ts': time.time()}
        if ledger_mod.LOCK_FALLBACK: row['lock_fallback'] = True
        _append(folder, [row])

    check_ops(card, ops, llm, budget_exhausted=remaining <= 0, on_verdict=on_verdict)
    if not texts: return None
    return _output(args, '\n\n'.join(texts))


PROBE_DEADLINE_S = 60.0     # the probes stop here; the hook's own timeout is 120 s


def _pg_env():
    """Postgres host (the job's socket dir), port and user from the hook's environment only (native104.setup sets
    PGHOST/PGPORT/PGUSER for Codex, whose hooks inherit it); the agent-writable work/connections.json is not read."""
    host = os.environ.get('PGHOST')
    if not host or not Path(host).is_dir(): return None
    try: port = int(os.environ.get('PGPORT') or 5432)
    except ValueError: port = 5432
    return {'host': host, 'port': port, 'user': os.environ.get('PGUSER') or 'dab_readonly'}


def _run_probes(args, data, folder, base, tail, step):
    """Condition R: P1-P4 on the step's statements; new findings delivered as DATA PROBE notices (dabcheck.probes)."""
    def row(**kw): return {**base, 'probe': None, **kw, **tail}

    if not isinstance(data.get('tool_name'), str):
        _append(folder, [row(unchecked='bad_input', would_notice=False, delivered=False)]); return None
    from dabcheck.midrun.steps import step_text, extract_ops
    work = folder / 'work'
    text = step_text(data, work)
    if text is None:
        _append(folder, [row(unchecked='not_checked_tool', would_notice=False, delivered=False)]); return None
    from dataclasses import asdict
    from dabcheck.probes import TaskDatabases, ProbeState, probe_step, render
    log, t0 = [], time.monotonic()
    try:
        if not args.dataset_dir: raise ValueError('no --dataset-dir')
        pg = _pg_env()
        dbs = TaskDatabases.from_task(work, Path(pg['host']) if pg else None, dataset_dir=Path(args.dataset_dir),
                                      pg_port=pg['port'] if pg else 5432, pg_user=pg['user'] if pg else 'dab_readonly')
    except Exception as e:      # no dataset config: nothing to probe
        _append(folder, [row(unchecked='no_databases', error=f'{type(e).__name__}: {str(e)[:200]}', would_notice=False,
                             delivered=False)]); return None
    if dbs.skipped: log.append({'databases_skipped': dbs.skipped})
    try:
        findings = probe_step(text, extract_ops(text), dbs, deadline_s=PROBE_DEADLINE_S, log=log)
    finally:
        dbs.close()
    latency = round(time.monotonic() - t0, 3)
    chosen, dups, out = [], [], None
    if findings:
        chosen, dups = ProbeState(folder / 'probe_state.json').take(findings)
        if chosen:
            room = (CODEX_CONTEXT_LIMIT - 2 * (len(chosen) - 1)) // len(chosen)
            out = _output(args, '\n\n'.join(render(step, f, room) for f in chosen))
    rows = []
    for f in findings:
        dup = any(f is d for d in dups)
        rows.append(row(**{**asdict(f), 'rows': f.rows[:20]}, would_notice=not dup, duplicate=dup,
                        delivered=any(f is c for c in chosen)))
    if not rows: rows = [row(would_notice=False, delivered=False)]
    rows[0].update(latency_s=latency, probe_log=log[:50])
    _append(folder, rows)
    return out


def _run_v2(args, data, folder, card, text, ops, llm, llm_error, remaining, ledger, qkey, base, tail, step):
    """Checker v2: one judgement per step, one message per step (design 2026-12-02)."""
    from dataclasses import asdict
    from dabcheck.midrun.check2 import check_step, output_text
    from dabcheck.midrun.warn2 import WarnState2, render
    inp = data.get('tool_input') if isinstance(data.get('tool_input'), dict) else {}
    description = str(inp.get('description') or '')
    res = check_step(card, text, ops, description, output_text(data.get('tool_response')), llm, budget_exhausted=remaining <= 0)
    if res.cost_usd: ledger.charge(qkey, res.cost_usd)
    error = llm_error if (llm_error and res.error == 'no_llm') else res.error
    would = res.would_warns()
    chosen, out = [], None
    if would and args.condition in DELIVER:
        state = WarnState2(folder / 'midrun_state.json')
        chosen = state.select(would)
        if chosen:
            message = render(args.condition, step, chosen)
            if len(message) <= CONTEXT_LIMIT:
                state.mark(chosen)
                out = _output(args, message)
            else: chosen = []
    head = {**base, 'checker_version': 2, 'role': res.role, 'description': description[:200], 'n_ops': len(ops)}
    rows = []
    for i, v in enumerate(res.verdicts or [None]):
        row = dict(head)
        if v is not None:
            row.update(asdict(v)); row['would_warn'] = v in would; row['delivered'] = any(v is c for c in chosen)
        else:
            row.update(would_warn=False, delivered=False)
        if i == 0: row.update(cost_usd=res.cost_usd, latency_s=res.latency_s, error=error, message=bool(chosen))
        rows.append({**row, **tail})
    _append(folder, rows)
    return out


def main(argv, stdin, stdout) -> int:
    """Always returns 0; prints nothing unless a warning is delivered."""
    out = None
    try:
        argv = _expand(argv)
        out = _run(argv, stdin)
    except BaseException as e:   # SystemExit and KeyboardInterrupt included: the hook never fails the tool call
        out = None
        try:
            folder = None
            if '--folder' in argv and argv.index('--folder') + 1 < len(argv): folder = Path(argv[argv.index('--folder') + 1])
            if folder is not None and folder.is_dir():
                _append(folder, [{'error': f'hook: {type(e).__name__}: {str(e)[:300]}', 'ts': time.time()}])
        except BaseException:
            pass
    if out:
        try:
            stdout.write(out + '\n'); stdout.flush()
        except BaseException:
            pass
    return 0


if __name__ == '__main__':
    try:
        main(sys.argv[1:], sys.stdin, sys.stdout)
    except BaseException:
        pass
    os._exit(0)
