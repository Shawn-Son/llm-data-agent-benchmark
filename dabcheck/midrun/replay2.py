"""Offline replay of checker v2 over recorded sessions (design 2026-12-02, Sec. 6).

For every Bash step of a recorded run the checker gets what the hook would have got: the command (plus the content
of the `python X.py` files it runs), the agent's `description` and the recorded output. One JSON row per step.

    python -m dabcheck.midrun.replay2 --cards DIR --runs LABEL=RUNS_DIR [LABEL=RUNS_DIR ...] --datasets a,b \
        --out OUT.jsonl [--workers 8] [--budget 6.0] [--model M] [--codex] [--exclude QUESTIONS.json] [--gate GATE.json]

The replay stops starting new runs once the summed cost reaches --budget. --exclude skips the (dataset, query) pairs
of a questions file ({"questions": [{"dataset", "query"}]}). --gate writes the replay gate summary (`gate_summary`).
"""
from __future__ import annotations
import argparse, concurrent.futures, json, os, shlex, sys, threading
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .check2 import check_step, output_text
from .replay import _apply_edit
from .steps import extract_ops, step_text
from .warn2 import simulate

_NOWHERE = Path('/nonexistent-midrun-replay')


def unwrap_shell(command: str) -> str:
    """The command Codex ran inside `/bin/bash -lc '...'` (its events.jsonl wraps it; the PostToolUse hook gets it raw)."""
    try: argv = shlex.split(command)
    except ValueError: return command
    if len(argv) == 3 and Path(argv[0]).name in ('bash', 'sh', 'zsh') and argv[1] in ('-c', '-lc'):
        inner = argv[2]
        if command.rstrip().endswith('"'):     # bash double quotes also unescape \$ and \` (shlex keeps the backslash)
            inner = inner.replace('\\$', '$').replace('\\`', '`')
        return inner
    return command


def _codex_steps(events: List[Dict[str, Any]]) -> Iterator[Tuple[Dict[str, Any], str]]:
    """Hook inputs for the `command_execution` items of a Codex `exec --json` trace (other items, the hook-trust
    warnings of type "error" included, are skipped)."""
    for e in events:
        it = e.get('item') if e.get('type') == 'item.completed' else None
        if not isinstance(it, dict) or it.get('type') != 'command_execution' or not isinstance(it.get('command'), str): continue
        yield ({'tool_name': 'Bash', 'tool_input': {'command': unwrap_shell(it['command'])}, 'tool_use_id': it.get('id')},
               str(it.get('aggregated_output') or ''))


def steps_of(events: Path) -> Iterator[Tuple[Dict[str, Any], str]]:
    """(step, output text) for each tool call, in order. The output is '' when no result was recorded.
    Claude Code traces give the tool_use block ({name, input, id}); Codex traces give the hook input
    ({tool_name, tool_input, tool_use_id}) of each shell command."""
    parsed: List[Dict[str, Any]] = []
    for line in Path(events).read_text(errors='replace').splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        if isinstance(e, dict): parsed.append(e)
    if any(str(e.get('type', '')).startswith(('item.', 'thread.')) for e in parsed):
        yield from _codex_steps(parsed); return
    uses: List[Dict[str, Any]] = []; outs: Dict[str, str] = {}
    for e in parsed:
        m = e.get('message')
        for b in (m.get('content') if isinstance(m, dict) else None) or []:
            if not isinstance(b, dict): continue
            if b.get('type') == 'tool_use': uses.append(b)
            elif b.get('type') == 'tool_result' and isinstance(b.get('tool_use_id'), str):
                outs[b['tool_use_id']] = output_text(b.get('content'))
    for b in uses: yield b, outs.get(b.get('id'), '')


def replay_run(events: Path, card: Any, llm, work: Optional[Path] = None) -> List[Dict[str, Any]]:
    """One row per step: unchecked reason, or role, verdicts, would-warns and what would be delivered.
    Scripts that a step runs come from the trace's Write/Edit calls (Claude Code); with `work` (Codex traces, whose
    file changes carry no content) they are read from the run's work directory (its final state)."""
    files: Dict[str, str] = {}; rows: List[Dict[str, Any]] = []; warned: List[List[Any]] = []; idx: List[int] = []
    usable = isinstance(card, dict) and card.get('status') == 'ok'
    for step, (b, out) in enumerate(steps_of(events), 1):
        name = b.get('name', b.get('tool_name'))
        inp = b.get('input', b.get('tool_input'))
        inp = inp if isinstance(inp, dict) else {}
        tid = b.get('id', b.get('tool_use_id'))
        base = {'step': step, 'tool_use_id': tid, 'tool_name': name}
        if name == 'Write' and isinstance(inp.get('file_path'), str) and isinstance(inp.get('content'), str):
            files[inp['file_path']] = inp['content']
        elif name in ('Edit', 'MultiEdit'):
            _apply_edit(files, inp)
        if not usable: rows.append({**base, 'unchecked': 'card_empty'}); continue
        hook_input = {'tool_name': name, 'tool_input': inp, 'tool_use_id': tid}
        text = step_text(hook_input, work, files=None) if work is not None else step_text(hook_input, _NOWHERE, files=files)
        if text is None: rows.append({**base, 'unchecked': 'not_checked_tool'}); continue
        ops = extract_ops(text)
        if not ops: rows.append({**base, 'unchecked': 'no_ops'}); continue
        res = check_step(card, text, ops, str(inp.get('description') or ''), out, llm)
        ww = res.would_warns()
        rows.append({**base, 'role': res.role, 'description': str(inp.get('description') or '')[:200], 'n_ops': len(ops),
                     'verdicts': [asdict(v) for v in res.verdicts], 'would_warn': bool(ww), 'n_would_warn': len(ww),
                     'cost_usd': res.cost_usd, 'latency_s': res.latency_s, 'error': res.error})
        warned.append(ww); idx.append(len(rows) - 1)
    for i, chosen in zip(idx, simulate(warned)):
        rows[i]['delivered'] = bool(chosen); rows[i]['delivered_keys'] = [[v.field, v.item] for v in chosen]
    return rows


def _llm(model: str):
    if os.environ.get('DABCHECK_MIDRUN_FAKE_LLM') == '1':
        from ..llm import MockLLM
        return MockLLM(handler=lambda u, s, t: json.dumps({'role': 'explore', 'verdicts': []}))
    if model.startswith('gpt-'):   # gpt-5.6-terra through the U-M toolkit, as the hook calls it
        from ..llm import ToolkitLLM
        return ToolkitLLM(model=model, cheap_model=model, allowed_models={model}, cache=False, timeout=120)
    from ..llm import LLM
    return LLM(model=model, cheap_model=model, allowed_models={model}, cache=False)


def gate_summary(rows: List[Dict[str, Any]], jobs: List[Tuple[str, str, int, Path]], limit: float = 2.0) -> Dict[str, Any]:
    """Would-warns (steps with a would-warn, before any delivery cap) per run whose grading.json says passed. `jobs`
    are the replayed runs: each right run counts, with 0 when none of its steps would warn. Gate: median <= `limit`."""
    import statistics
    per: Dict[Tuple[str, str, int], Dict[str, int]] = {}
    for r in rows:
        k = (r.get('label'), r.get('dataset'), r.get('query'))
        d = per.setdefault(k, {'steps': 0, 'checked': 0, 'would_warn': 0, 'delivered': 0, 'errors': 0})
        d['steps'] += 1; d['checked'] += 'role' in r; d['would_warn'] += bool(r.get('would_warn'))
        d['delivered'] += bool(r.get('delivered')); d['errors'] += bool(r.get('error'))
    right, wrong = [], []
    for label, ds, q, qdir in jobs:
        try: passed = json.loads((Path(qdir) / 'grading.json').read_text()).get('passed')
        except (OSError, ValueError): passed = None
        n = per.get((label, ds, q), {}).get('would_warn', 0)
        (right if passed is True else wrong).append(n)
    med = statistics.median(right) if right else None
    return {'right_runs': len(right), 'other_runs': len(wrong), 'median_would_warns_per_right_run': med,
            'mean_would_warns_per_right_run': round(sum(right) / len(right), 3) if right else None,
            'right_runs_with_a_would_warn': sum(n > 0 for n in right), 'median_would_warns_per_other_run':
            statistics.median(wrong) if wrong else None, 'steps': sum(d['steps'] for d in per.values()),
            'checked_steps': sum(d['checked'] for d in per.values()), 'would_warn_steps': sum(d['would_warn'] for d in per.values()),
            'delivered_steps': sum(d['delivered'] for d in per.values()), 'error_steps': sum(d['errors'] for d in per.values()),
            'gate_limit': limit, 'gate_pass': med is not None and med <= limit}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--cards', required=True, type=Path)
    ap.add_argument('--runs', required=True, nargs='+', help='LABEL=DIR holding <dataset>/query<q>/events.jsonl')
    ap.add_argument('--datasets', required=True)
    ap.add_argument('--out', required=True, type=Path)
    ap.add_argument('--model', default='claude-haiku-5-5')
    ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--budget', type=float, default=6.0)
    ap.add_argument('--codex', action='store_true', help='Codex traces: read the scripts a step runs from <run>/work')
    ap.add_argument('--exclude', type=Path, help='questions file whose (dataset, query) pairs are not replayed')
    ap.add_argument('--gate', type=Path, help='write the gate summary (would-warns per right run) here')
    a = ap.parse_args(argv)
    jobs = []
    for spec in a.runs:
        label, _, d = spec.partition('=')
        for ds in [x.strip() for x in a.datasets.split(',') if x.strip()]:
            for qdir in sorted((Path(d) / ds).glob('query*'), key=lambda p: (len(p.name), p.name)):
                if (qdir / 'events.jsonl').exists() and qdir.name[5:].isdigit(): jobs.append((label, ds, int(qdir.name[5:]), qdir))
    if a.exclude:
        v = json.loads(a.exclude.read_text())
        skip = {(x['dataset'], int(x['query'])) for x in (v['questions'] if isinstance(v, dict) else v)}
        jobs = [j for j in jobs if (j[1], j[2]) not in skip]
    lock = threading.Lock(); state = {'cost': 0.0, 'rows': 0, 'runs': 0, 'skipped': 0}; done: List[Any] = []
    a.out.parent.mkdir(parents=True, exist_ok=True)

    def one(job):
        label, ds, q, qdir = job
        with lock:
            if state['cost'] >= a.budget: state['skipped'] += 1; return
        try: card = json.loads((a.cards / ds / f'query{q}.json').read_text())
        except Exception: card = None
        llm = _llm(a.model)
        rows = replay_run(qdir / 'events.jsonl', card, llm, work=(qdir / 'work') if a.codex else None)
        with lock:
            state['cost'] += float(getattr(llm.usage, 'cost_usd', 0.0) or 0.0); state['rows'] += len(rows); state['runs'] += 1
            done.append(job)
            with open(a.out, 'a') as f:
                for r in rows: f.write(json.dumps({'label': label, 'dataset': ds, 'query': q, 'run': str(qdir), **r}, ensure_ascii=False, default=str) + '\n')
            print(f'{label} {ds}/query{q}: {len(rows)} steps, total ${state["cost"]:.3f}', file=sys.stderr, flush=True)

    if a.out.exists(): a.out.unlink()
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as pool:
        list(pool.map(one, jobs))
    print(json.dumps({'runs': state['runs'], 'skipped_over_budget': state['skipped'], 'rows': state['rows'], 'cost_usd': round(state['cost'], 4)}))
    if a.gate:
        rows = [json.loads(l) for l in a.out.read_text().splitlines()] if a.out.exists() else []
        g = dict(gate_summary(rows, done), runs_replayed=state['runs'], skipped_over_budget=state['skipped'], cost_usd=round(state['cost'], 4))
        a.gate.parent.mkdir(parents=True, exist_ok=True); a.gate.write_text(json.dumps(g, indent=1) + '\n')
        print(json.dumps(g))
    return 0


if __name__ == '__main__':
    sys.exit(main())
