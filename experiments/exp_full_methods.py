"""Method 1 (intent card + probes, warnings sent) and method 2 (derived tables) on every question, against the baseline.

    python experiments/exp_full_methods.py --name dab                                   # DAB, runs-full101
    DAB_LIVE=<krama live root> python experiments/exp_full_methods.py --name krama --tag full104

Baseline: runs-derived/probe-silent trials 1-3 (the attempts every other result in this branch uses). Methods: the
`probe` (method 1) and `hybrid` (method 2) conditions of runs-<tag>, trials 1-3. Grades as in failure_taxonomy.load
(googlelocal q2 rescored). Per question the pass rate over the three trials; reported: pass@1, the difference with a
bootstrap interval over questions, questions up / down and a two-sided sign test; method 2 also by the kind of table
the question's dataset had (written for the dataset, generic, none), and both by dataset and by baseline group
(baseline 3/3, 1-2/3, 0/3), which shows repairs and damage apart. Writes results/full_methods_<name>.{json,md}.
"""
from __future__ import annotations
import argparse, json, math, random, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
import failure_taxonomy as F

LIVE = F.LIVE
METHODS = {'method 1 (card + probes)': 'probe', 'method 2 (derived tables)': 'hybrid'}


def table_kind(ds: str) -> str:
    if (LIVE / 'derived' / ds / 'derived.sqlite').exists(): return 'written for the dataset'
    if (LIVE / 'derived-generic' / ds / 'derived.sqlite').exists(): return 'generic'
    return 'none'


def sign_p(up: int, down: int) -> float:
    n, k = up + down, min(up, down)
    if n == 0: return 1.0
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def compare(keys, base, new, rng) -> dict:
    keys = [k for k in keys if k in base and k in new]
    if not keys: return {'n': 0}
    b = {k: sum(base[k]) / len(base[k]) for k in keys}
    m = {k: sum(new[k]) / len(new[k]) for k in keys}
    d = [m[k] - b[k] for k in keys]
    boots = sorted(sum(rng.choice(d) for _ in d) / len(d) for _ in range(5000))
    up, down = sum(x > 1e-9 for x in d), sum(x < -1e-9 for x in d)
    return {'n': len(keys), 'baseline': sum(b.values()) / len(keys), 'method': sum(m.values()) / len(keys),
            'diff': sum(d) / len(d), 'lo': boots[int(0.025 * len(boots))], 'hi': boots[int(0.975 * len(boots)) - 1],
            'up': up, 'down': down, 'p': sign_p(up, down)}


def row(label, r) -> str:
    if not r.get('n'): return f'| {label} | 0 | | | | | | |'
    return (f"| {label} | {r['n']} | {r['baseline']:.3f} | {r['method']:.3f} | {r['diff']:+.3f} | "
            f"{r['lo']:+.3f} to {r['hi']:+.3f} | {r['up']} / {r['down']} | {r['p']:.3f} |")


HEAD = ['| Questions | n | baseline | method | difference | 95% interval | up / down | sign test p |',
        '|---|---|---|---|---|---|---|---|']


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--name', default='dab'); ap.add_argument('--tag', default='full101')
    a = ap.parse_args()
    rng = random.Random(0)
    base = {k: [x['passed'] for x in v] for k, v in F.load(LIVE / 'runs-derived' / 'probe-silent').items() if len(v) == 3}
    out, md = {}, [f'# Method 1 and method 2 on every question ({a.name})', '',
                   f'Baseline: runs-derived/probe-silent trials 1-3; methods: runs-{a.tag}, trials 1-3. Pass@1 = mean over '
                   'questions of the pass rate over three trials. Up / down: questions whose pass rate rose / fell.', '']
    for label, cond in METHODS.items():
        new = {k: [x['passed'] for x in v] for k, v in F.load(LIVE / f'runs-{a.tag}' / cond).items() if len(v) == 3}
        cost = sum(json.loads(p.read_text()).get('cost_usd') or 0 for p in (LIVE / f'runs-{a.tag}' / cond).glob('*/query*/trial*/result.json'))
        keys = sorted(base)
        res = {'all': compare(keys, base, new, rng), 'cost_usd': round(cost, 2)}
        groups = {'baseline 3/3': [k for k in keys if sum(base[k]) == 3], 'baseline 1-2/3': [k for k in keys if 0 < sum(base[k]) < 3],
                  'baseline 0/3': [k for k in keys if sum(base[k]) == 0]}
        res['by_baseline'] = {g: compare(ks, base, new, rng) for g, ks in groups.items()}
        if cond == 'hybrid':
            kinds = defaultdict(list)
            for k in keys: kinds[table_kind(k[0])].append(k)
            res['by_table'] = {g: compare(ks, base, new, rng) for g, ks in sorted(kinds.items())}
        dsets = defaultdict(list)
        for k in keys: dsets[k[0]].append(k)
        res['by_dataset'] = {d: compare(ks, base, new, rng) for d, ks in sorted(dsets.items())}
        res['moved'] = [{'dataset': k[0], 'query': k[1], 'baseline': base[k], 'method': new[k]} for k in keys
                        if k in new and sum(new[k]) != sum(base[k])]
        out[label] = res
        md += [f'## {label}', '', f'Sessions cost ${cost:.2f}.', ''] + HEAD + [row('all', res['all'])]
        md += [row(g, r) for g, r in res['by_baseline'].items()]
        if 'by_table' in res: md += [row(f'table: {g}', r) for g, r in res['by_table'].items()]
        md += ['', '| Dataset | n | baseline | method | difference | 95% interval | up / down | sign test p |', '|---|---|---|---|---|---|---|---|']
        md += [row(d, r) for d, r in res['by_dataset'].items()] + ['']
    (HERE / 'results' / f'full_methods_{a.name}.json').write_text(json.dumps(
        {k: {**v} for k, v in out.items()}, indent=1, default=lambda o: list(o) if isinstance(o, tuple) else str(o)))
    (HERE / 'results' / f'full_methods_{a.name}.md').write_text('\n'.join(md) + '\n')
    print('\n'.join(md))


if __name__ == '__main__':
    main()
