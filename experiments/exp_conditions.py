"""One live condition against the Haiku baseline on the same questions (pass rates per question, paired).

    python experiments/exp_conditions.py runs-notes1/notes runs-check1/checklist ...

The baseline is runs-derived/probe-silent trials 1-3 (googlelocal q2 rescored as in failure_taxonomy). Per condition: mean
pass rate over its questions, the baseline's on the same questions, the questions that moved, a sign test over the
questions that moved, and the split by how many baseline trials were right. Prints a table; --json writes results/.
"""
from __future__ import annotations
import argparse, json, math, os, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
import failure_taxonomy as F

LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()


def sign_p(up: int, down: int) -> float:
    n, k = up + down, max(up, down)
    return 1.0 if n == 0 else min(1.0, 2 * sum(math.comb(n, i) for i in range(k, n + 1)) / 2 ** n)


def load(path: Path):
    d, cost = defaultdict(list), 0.0
    for f in path.glob('*/query*/trial*/result.json'):
        r = json.loads(f.read_text()); k = (r['dataset'], r['query'])
        if r.get('status') != 'completed': continue
        a = (f.parent / 'answer.txt').read_text() if (f.parent / 'answer.txt').exists() else ''
        d[k].append(F.rescore(k[0], k[1], a, bool(r.get('passed')))); cost += r.get('cost_usd') or 0.0
    return d, cost


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('conditions', nargs='+'); ap.add_argument('--moved', action='store_true', help='list the questions that moved')
    a = ap.parse_args()
    base = F.load(F.MODELS['haiku'])
    bp = {k: sum(x['passed'] for x in v[:3]) / len(v[:3]) for k, v in base.items()}
    nr = {k: sum(x['passed'] for x in v[:3]) for k, v in base.items()}
    print('| Condition | questions | sessions | condition | baseline | diff (questions) | up / down | sign test p | on 0/3 | on 1-2/3 | on 3/3 | cost |')
    print('|---|---|---|---|---|---|---|---|---|---|---|---|')
    for c in a.conditions:
        d, cost = load(LIVE / c)
        ks = sorted(k for k in d if k in bp)
        if not ks: print(f'| {c} | 0 | | | | | | | | | | |'); continue
        r = {k: sum(d[k]) / len(d[k]) for k in ks}
        m, b = sum(r.values()) / len(ks), sum(bp[k] for k in ks) / len(ks)
        up = [k for k in ks if r[k] > bp[k] + .01]; dn = [k for k in ks if r[k] < bp[k] - .01]
        g = lambda lo, hi: (lambda s: f"{sum(r[k] for k in s) / len(s):.2f} vs {sum(bp[k] for k in s) / len(s):.2f} (n={len(s)})" if s else '-')([k for k in ks if lo <= nr[k] <= hi])
        print(f"| {c} | {len(ks)} | {sum(len(d[k]) for k in ks)} | {m:.3f} | {b:.3f} | {(m - b) * len(ks):+.1f} | {len(up)} / {len(dn)} | {sign_p(len(up), len(dn)):.2f} | {g(0, 0)} | {g(1, 2)} | {g(3, 3)} | ${cost:.2f} |")
        if a.moved:
            print('  up:', ', '.join(f'{k[0]} q{k[1]} ({bp[k]:.2f}->{r[k]:.2f})' for k in up)); print('  down:', ', '.join(f'{k[0]} q{k[1]} ({bp[k]:.2f}->{r[k]:.2f})' for k in dn))


if __name__ == '__main__':
    main()
