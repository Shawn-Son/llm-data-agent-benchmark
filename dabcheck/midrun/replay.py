"""Offline replay of the checker over recorded Claude Code `stream-json` events (spec Sec. 8, phase 2).

Each tool_use block is one step (numbered like the hook numbers its calls). Write and Edit contents are tracked so
that `python X.py` is checked against the file as it was when it ran.

    python -m dabcheck.midrun.replay --cards DIR --runs RUNS_DIR --datasets a,b --out OUT.jsonl [--model M]
"""
from __future__ import annotations
import argparse, json, os, sys, time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from .check import check_ops
from .steps import extract_ops, step_text

_NOWHERE = Path('/nonexistent-midrun-replay')


def tool_uses(events: Path) -> Iterator[Dict[str, Any]]:
    for line in Path(events).read_text(errors='replace').splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        if not isinstance(e, dict): continue
        m = e.get('message')
        for b in (m.get('content') if isinstance(m, dict) else None) or []:
            if isinstance(b, dict) and b.get('type') == 'tool_use': yield b


def _apply_edit(files: Dict[str, str], inp: Dict[str, Any]) -> None:
    path = inp.get('file_path')
    if not isinstance(path, str) or path not in files: return
    edits = inp.get('edits') if isinstance(inp.get('edits'), list) else [inp]
    text = files[path]
    for ed in edits:
        old, new = ed.get('old_string'), ed.get('new_string')
        if not isinstance(old, str) or not isinstance(new, str) or old not in text: continue
        text = text.replace(old, new) if ed.get('replace_all') else text.replace(old, new, 1)
    files[path] = text


def replay_events(events: Path, card: Dict[str, Any], llm) -> List[Dict[str, Any]]:
    """One row per unchecked step, or one per verdict, like the hook's log (without delivery)."""
    files: Dict[str, str] = {}
    rows: List[Dict[str, Any]] = []
    usable = isinstance(card, dict) and card.get('status') == 'ok'
    for step, b in enumerate(tool_uses(events), 1):
        name, inp = b.get('name'), b.get('input') if isinstance(b.get('input'), dict) else {}
        base = {'step': step, 'tool_use_id': b.get('id'), 'tool_name': name}
        if name == 'Write' and isinstance(inp.get('file_path'), str) and isinstance(inp.get('content'), str):
            files[inp['file_path']] = inp['content']
        elif name in ('Edit', 'MultiEdit'):
            _apply_edit(files, inp)
        if not usable: rows.append({**base, 'unchecked': 'card_empty'}); continue
        text = step_text({'tool_name': name, 'tool_input': inp, 'tool_use_id': b.get('id')}, _NOWHERE, files=files)
        if text is None: rows.append({**base, 'unchecked': 'recorded' if name in ('Write', 'Edit', 'MultiEdit') else 'not_checked_tool'}); continue
        ops = extract_ops(text)
        if not ops: rows.append({**base, 'unchecked': 'no_ops'}); continue
        for op, v in zip(ops, check_ops(card, ops, llm)):
            rows.append({**base, 'op': asdict(op), **asdict(v), 'would_warn': v.verdict == 'mismatch' and not v.error})
    return rows


def _llm(model: str):
    if os.environ.get('DABCHECK_MIDRUN_FAKE_LLM') == '1':
        from ..llm import MockLLM
        return MockLLM(handler=lambda u, s, t: json.dumps({'verdict': 'unclear', 'used': '', 'preferred': '', 'reason': 'fake'}))
    from ..llm import LLM
    return LLM(model=model, cheap_model=model, allowed_models={model}, cache=False)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--cards', required=True, type=Path)
    ap.add_argument('--runs', required=True, type=Path, help='directory holding <dataset>/query<q>/events.jsonl')
    ap.add_argument('--datasets', required=True)
    ap.add_argument('--out', required=True, type=Path)
    ap.add_argument('--model', default='claude-haiku-5-5')
    a = ap.parse_args(argv)
    llm = _llm(a.model)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(a.out, 'w') as f:
        for ds in [d.strip() for d in a.datasets.split(',') if d.strip()]:
            for qdir in sorted((a.runs / ds).glob('query*'), key=lambda p: (len(p.name), p.name)):
                ev = qdir / 'events.jsonl'
                if not ev.exists() or not qdir.name[5:].isdigit(): continue
                q = int(qdir.name[5:])
                try: card = json.loads((a.cards / ds / f'query{q}.json').read_text())
                except Exception: card = None
                t0 = time.time()
                for r in replay_events(ev, card, llm):
                    f.write(json.dumps({'dataset': ds, 'query': q, 'run': str(qdir), **r}, ensure_ascii=False, default=str) + '\n'); n += 1
                print(f'{ds}/query{q}: {time.time() - t0:.1f}s', file=sys.stderr)
    print(json.dumps({'rows': n, 'cost_usd': round(llm.usage.cost_usd, 6)}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
