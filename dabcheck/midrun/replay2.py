"""Offline replay of checker v2 over recorded sessions (design 2026-12-02, Sec. 6).

For every Bash step of a recorded run the checker gets what the hook would have got: the command (plus the content
of the `python X.py` files it runs), the agent's `description` and the recorded output. One JSON row per step.

    python -m dabcheck.midrun.replay2 --cards DIR --runs LABEL=RUNS_DIR [LABEL=RUNS_DIR ...] --datasets a,b \
        --out OUT.jsonl [--workers 8] [--budget 6.0] [--model M]

The replay stops starting new runs once the summed cost reaches --budget.
"""
from __future__ import annotations
import argparse, concurrent.futures, json, os, sys, threading
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .check2 import check_step, output_text
from .replay import _apply_edit
from .steps import extract_ops, step_text
from .warn2 import simulate

_NOWHERE = Path('/nonexistent-midrun-replay')


def steps_of(events: Path) -> Iterator[Tuple[Dict[str, Any], str]]:
    """(tool_use block, output text) for each tool call, in order. The output is '' when no result was recorded."""
    uses: List[Dict[str, Any]] = []; outs: Dict[str, str] = {}
    for line in Path(events).read_text(errors='replace').splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        m = e.get('message') if isinstance(e, dict) else None
        for b in (m.get('content') if isinstance(m, dict) else None) or []:
            if not isinstance(b, dict): continue
            if b.get('type') == 'tool_use': uses.append(b)
            elif b.get('type') == 'tool_result' and isinstance(b.get('tool_use_id'), str):
                outs[b['tool_use_id']] = output_text(b.get('content'))
    for b in uses: yield b, outs.get(b.get('id'), '')


def replay_run(events: Path, card: Any, llm) -> List[Dict[str, Any]]:
    """One row per step: unchecked reason, or role, verdicts, would-warns and what would be delivered."""
    files: Dict[str, str] = {}; rows: List[Dict[str, Any]] = []; warned: List[List[Any]] = []; idx: List[int] = []
    usable = isinstance(card, dict) and card.get('status') == 'ok'
    for step, (b, out) in enumerate(steps_of(events), 1):
        name, inp = b.get('name'), b.get('input') if isinstance(b.get('input'), dict) else {}
        base = {'step': step, 'tool_use_id': b.get('id'), 'tool_name': name}
        if name == 'Write' and isinstance(inp.get('file_path'), str) and isinstance(inp.get('content'), str):
            files[inp['file_path']] = inp['content']
        elif name in ('Edit', 'MultiEdit'):
            _apply_edit(files, inp)
        if not usable: rows.append({**base, 'unchecked': 'card_empty'}); continue
        text = step_text({'tool_name': name, 'tool_input': inp, 'tool_use_id': b.get('id')}, _NOWHERE, files=files)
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
    from ..llm import LLM
    return LLM(model=model, cheap_model=model, allowed_models={model}, cache=False)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--cards', required=True, type=Path)
    ap.add_argument('--runs', required=True, nargs='+', help='LABEL=DIR holding <dataset>/query<q>/events.jsonl')
    ap.add_argument('--datasets', required=True)
    ap.add_argument('--out', required=True, type=Path)
    ap.add_argument('--model', default='claude-haiku-5-5')
    ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--budget', type=float, default=6.0)
    a = ap.parse_args(argv)
    jobs = []
    for spec in a.runs:
        label, _, d = spec.partition('=')
        for ds in [x.strip() for x in a.datasets.split(',') if x.strip()]:
            for qdir in sorted((Path(d) / ds).glob('query*'), key=lambda p: (len(p.name), p.name)):
                if (qdir / 'events.jsonl').exists() and qdir.name[5:].isdigit(): jobs.append((label, ds, int(qdir.name[5:]), qdir))
    lock = threading.Lock(); state = {'cost': 0.0, 'rows': 0, 'runs': 0, 'skipped': 0}
    a.out.parent.mkdir(parents=True, exist_ok=True)

    def one(job):
        label, ds, q, qdir = job
        with lock:
            if state['cost'] >= a.budget: state['skipped'] += 1; return
        try: card = json.loads((a.cards / ds / f'query{q}.json').read_text())
        except Exception: card = None
        llm = _llm(a.model)
        rows = replay_run(qdir / 'events.jsonl', card, llm)
        with lock:
            state['cost'] += float(getattr(llm.usage, 'cost_usd', 0.0) or 0.0); state['rows'] += len(rows); state['runs'] += 1
            with open(a.out, 'a') as f:
                for r in rows: f.write(json.dumps({'label': label, 'dataset': ds, 'query': q, 'run': str(qdir), **r}, ensure_ascii=False, default=str) + '\n')
            print(f'{label} {ds}/query{q}: {len(rows)} steps, total ${state["cost"]:.3f}', file=sys.stderr, flush=True)

    if a.out.exists(): a.out.unlink()
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as pool:
        list(pool.map(one, jobs))
    print(json.dumps({'runs': state['runs'], 'skipped_over_budget': state['skipped'], 'rows': state['rows'], 'cost_usd': round(state['cost'], 4)}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
