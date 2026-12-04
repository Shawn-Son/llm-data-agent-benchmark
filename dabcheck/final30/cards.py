"""Intent cards for the final terra30 study, built with gpt-5.6-terra (spec Sec. 8 item 2; plan Task 6).

    python -m dabcheck.final30.cards --out DIR (--questions Q.json | --all-except Q.json) [--extra ds:q ...] \
        [--root DAB_ROOT] [--budget 3.0]

--questions builds the listed (dataset, query) pairs; --all-except builds every DAB task not listed (the replay-gate
cards). --extra adds pairs (the pilot questions). Cards are frozen: `build_all(..., force=False)` never rebuilds a
card that exists. Prints counts only, never card content.
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
from typing import List, Optional, Tuple

MODEL = 'gpt-5.6-terra'


def _pairs(path: Path) -> List[Tuple[str, int]]:
    v = json.loads(Path(path).read_text())
    return [(q['dataset'], int(q['query'])) for q in (v['questions'] if isinstance(v, dict) else v)]


def all_tasks(root: Path) -> List[Tuple[str, int]]:
    return [(p.parent.parent.name[6:], int(p.parent.name[5:])) for p in sorted(Path(root).glob('query_*/query[0-9]*/query.json'))
            if p.parent.name[5:].isdigit()]


def select(root: Path, questions: Optional[Path], all_except: Optional[Path], extra: List[str]) -> List[Tuple[str, int]]:
    if questions: tasks = _pairs(questions)
    else:
        skip = set(_pairs(all_except))
        tasks = [t for t in all_tasks(root) if t not in skip]
    for x in extra:
        ds, _, q = x.rpartition(':'); t = (ds, int(q))
        if t not in tasks: tasks.append(t)
    return tasks


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--out', required=True, type=Path)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--questions', type=Path)
    g.add_argument('--all-except', type=Path)
    ap.add_argument('--extra', nargs='*', default=[])
    ap.add_argument('--root', type=Path, default=Path('/home/minhyeok/dab-reproduction'))
    ap.add_argument('--budget', type=float, default=3.0)
    a = ap.parse_args(argv)
    from ..llm import ToolkitLLM
    from ..midrun.card import build_all
    tasks = select(a.root, a.questions, a.all_except, a.extra)
    llm = ToolkitLLM(model=MODEL, cheap_model=MODEL, allowed_models={MODEL}, cache=False, budget_usd=a.budget)
    m = build_all(a.root, a.out, llm, tasks, force=False)
    cards = m.get('cards', {})
    mine = [cards.get(f'{d}/{q}', {}) for d, q in tasks]
    print(json.dumps({'tasks': len(tasks), 'ok': sum(c.get('status') == 'ok' for c in mine),
                      'empty': sum(c.get('status') != 'ok' for c in mine), 'manifest_cost_usd': m.get('cost_usd'),
                      'this_build_nominal_usd': round(llm.usage.cost_usd, 4)}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
