"""The table of policies: one attempt, votes, adjudication on disagreement, early stopping. One script for every benchmark
root and every set of attempts.

    python experiments/exp_final.py --trials 1 2 3 --agreement results/answer_agreement_runs-derived_probe-silent.json \
        --adj default=runs-adj1/adjudicate high=runs-adjhi/adjudicate [--extra-trials 4 5] [--without-defects]
    DAB_LIVE=<other live root> DAB_ROOT=<other benchmark root> python experiments/exp_final.py ...      # e.g. KramaBench

Attempts: <DAB_LIVE>/<--attempts>/<dataset>/query<N>/trial<T>. Agreement: the file experiments/answer_agreement.py wrote
for the same trials (groups over A, B, C in the order of --trials); it is judged from the answers, never from grades.
Policies, each scored per question and averaged over the questions:
  one attempt     mean pass rate of the attempts in --trials
  vote over 3     the largest group of agreeing attempts (a tie goes to the earlier attempt); scored as the mean of its members
  vote over n     the same over --trials plus --extra-trials (needs its own agreement file: --agreement-all)
  adjudication    all attempts agree: one of them (scored as their mean); otherwise the adjudicating session (mean of its trials)
  early stopping  the first two attempts agree: one of the two (scored as their mean); otherwise the adjudicating session over three attempts
  any attempt     some attempt is right (the ceiling of choosing among them)
Cost is in units of one attempt's mean cost. Intervals: 95% bootstrap over questions (paired for the difference from one
attempt). Sign test: questions whose score moved against one attempt. Writes results/final_<name>.{json,md}.
"""
from __future__ import annotations
import argparse, json, math, os, random, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
import failure_taxonomy as F

LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()


def load(path: Path) -> dict:
    """{(dataset, q): {trial: {'passed', 'cost'}}}; a session without a completed result counts as wrong."""
    out = defaultdict(dict)
    for f in path.glob('*/query*/trial*/result.json'):
        r = json.loads(f.read_text()); k = (r['dataset'], int(r['query'])); t = int(f.parts[-2][5:])
        a = (f.parent / 'answer.txt').read_text(errors='replace') if (f.parent / 'answer.txt').exists() else ''
        out[k][t] = {'passed': bool(F.rescore(k[0], k[1], a, bool(r.get('passed')))), 'cost': r.get('cost_usd') or 0.0}
    return out


def sign_p(up: int, down: int) -> float:
    n, k = up + down, max(up, down)
    return 1.0 if n == 0 else min(1.0, 2 * sum(math.comb(n, i) for i in range(k, n + 1)) / 2 ** n)


def boot(xs: list, n: int = 10000, seed: int = 0) -> tuple:
    rnd, m = random.Random(seed), len(xs)
    means = sorted(sum(xs[rnd.randrange(m)] for _ in range(m)) / m for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n) - 1]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--attempts', default='runs-derived/probe-silent'); ap.add_argument('--trials', nargs=3, type=int, default=[1, 2, 3])
    ap.add_argument('--agreement', required=True); ap.add_argument('--adj', nargs='*', default=[], help='NAME=runs-x/adjudicate ...')
    ap.add_argument('--extra-trials', nargs='*', type=int, default=[]); ap.add_argument('--agreement-all', default='')
    ap.add_argument('--without-defects', action='store_true', help='leave out the questions listed as benchmark defects in failure_taxonomy')
    ap.add_argument('--name', default='dab'); ap.add_argument('--boot', type=int, default=10000)
    a = ap.parse_args()
    att = load(LIVE / a.attempts)
    judged = json.loads((HERE / a.agreement if not os.path.isabs(a.agreement) else Path(a.agreement)).read_text())
    judged_all = json.loads((HERE / a.agreement_all).read_text()) if a.agreement_all else {}
    adjs = {n: load(LIVE / p) for n, p in (s.split('=') for s in a.adj)}
    keys = sorted(k for k in att if all(t in att[k] for t in a.trials) and f'{k[0]}:{k[1]}' in judged)
    if a.without_defects: keys = [k for k in keys if k not in F.BENCHMARK]
    unit = sum(att[k][t]['cost'] for k in keys for t in a.trials) / (3 * len(keys))      # mean cost of one attempt

    def groups(k, table, names):
        g = [x for x in (table.get(f'{k[0]}:{k[1]}') or {}).get('groups') or [] if x]
        seen = {n for x in g for n in x}
        return g + [[n] for n in names if n not in seen]          # an attempt the judge left out stands alone

    def vote(k, table, trials):
        names = 'ABCDEFGH'[:len(trials)]
        g = groups(k, table, names)
        best = max(g, key=lambda x: (len(x), -min(names.index(n) for n in x if n in names)))
        members = [att[k][trials[names.index(n)]]['passed'] for n in best if n in names]
        return sum(members) / len(members)          # expected score of returning one member of the group

    rows = {}
    for k in keys:
        p = [att[k][t]['passed'] for t in a.trials]
        g = groups(k, judged, 'ABC')
        same = lambda x, y: any(x in s and y in s for s in g)
        r = {'one attempt': (sum(p) / 3, 1.0), 'vote over 3': (vote(k, judged, a.trials), 3.0), 'any attempt': (float(any(p)), 3.0),
             'disagree': len(g) != 1, 'disagree2': not same('A', 'B')}
        allt = a.trials + a.extra_trials
        if judged_all and all(t in att[k] for t in allt): r[f'vote over {len(allt)}'] = (vote(k, judged_all, allt), float(len(allt)))
        for n, d in adjs.items():
            s = d.get(k)
            rate = sum(x['passed'] for x in s.values()) / len(s) if s else None
            c = sum(x['cost'] for x in s.values()) / len(s) / unit if s else 0.0
            if r['disagree'] and rate is None: r[f'adjudication ({n})'] = None
            else: r[f'adjudication ({n})'] = (rate if r['disagree'] else sum(p) / 3, 3.0 + (c if r['disagree'] else 0.0))
            if r['disagree2'] and rate is None: r[f'early stopping ({n})'] = None
            else: r[f'early stopping ({n})'] = (rate if r['disagree2'] else (p[0] + p[1]) / 2, 2.0 + ((1.0 + c) if r['disagree2'] else 0.0))
        rows[k] = r
    policies = [x for x in next(iter(rows.values())) if x not in ('disagree', 'disagree2')]
    for extra in {x for r in rows.values() for x in r} - set(policies) - {'disagree', 'disagree2'}: policies.append(extra)
    n_dis = sum(r['disagree'] for r in rows.values())
    out, md = {}, [f'# Policies on {a.name}: attempts {a.attempts} trials {a.trials}' + (' (without the benchmark-defect questions)' if a.without_defects else ''), '',
                   f'{len(keys)} questions; the attempts disagree on {n_dis} (first two attempts: {sum(r["disagree2"] for r in rows.values())}). '
                   f'One attempt costs ${unit:.4f} on average.', '',
                   '| Policy | questions | pass@1 | 95% interval | difference from one attempt | 95% interval | up / down | sign test p | cost (attempts) |',
                   '|---|---|---|---|---|---|---|---|---|']
    for pol in policies:
        ks = [k for k in keys if rows[k].get(pol) is not None]
        if not ks: continue
        v = [rows[k][pol][0] for k in ks]; b = [rows[k]['one attempt'][0] for k in ks]; d = [x - y for x, y in zip(v, b)]
        lo, hi = boot(v, a.boot); dlo, dhi = boot(d, a.boot)
        up, down = sum(x > 0.01 for x in d), sum(x < -0.01 for x in d)
        cost = sum(rows[k][pol][1] for k in ks) / len(ks)
        out[pol] = {'n': len(ks), 'pass': sum(v) / len(v), 'ci': [lo, hi], 'diff': sum(d) / len(d), 'diff_ci': [dlo, dhi], 'up': up, 'down': down, 'p': sign_p(up, down), 'cost': cost}
        base = pol in ('one attempt',)
        md.append(f"| {pol} | {len(ks)} | {sum(v) / len(v):.3f} | {lo:.3f} to {hi:.3f} | " + ('| | | | ' if base else f"{sum(d) / len(d):+.3f} | {dlo:+.3f} to {dhi:+.3f} | {up} / {down} | {sign_p(up, down):.3f} | ") + f"{cost:.2f} |")
    md += ['', '| Questions | n | one attempt | ' + ' | '.join(p for p in policies if p.startswith('adjudication')) + ' |', '|---|---|---|' + '---|' * sum(p.startswith('adjudication') for p in policies)]
    for label, sel in (('attempts agree', False), ('attempts disagree', True)):
        ks = [k for k in keys if rows[k]['disagree'] == sel]
        cells = []
        for pol in (p for p in policies if p.startswith('adjudication')):
            kk = [k for k in ks if rows[k].get(pol) is not None]
            cells.append(f"{sum(rows[k][pol][0] for k in kk) / len(kk):.3f}" + (f' (n={len(kk)})' if len(kk) != len(ks) else '') if kk else '-')
        md.append(f"| {label} | {len(ks)} | {sum(rows[k]['one attempt'][0] for k in ks) / max(len(ks), 1):.3f} | " + ' | '.join(cells) + ' |')
    tag = a.name + ('_nodefects' if a.without_defects else '') + '_t' + ''.join(map(str, a.trials))
    (HERE / 'results' / f'final_{tag}.json').write_text(json.dumps({'summary': out, 'questions': len(keys), 'disagree': n_dis, 'unit_cost': unit,
        'rows': {f'{k[0]}:{k[1]}': {pol: rows[k][pol][0] for pol in policies if rows[k].get(pol) is not None} for k in keys}}, indent=1))
    (HERE / 'results' / f'final_{tag}.md').write_text('\n'.join(md) + '\n')
    print('\n'.join(md))


if __name__ == '__main__':
    main()
