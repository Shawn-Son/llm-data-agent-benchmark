"""Replication of the early-stopping pipeline on attempts it was not developed on.

    python experiments/exp_replication.py [--first 4 5] [--third 6] [--adj runs-adjrep/adjudicate]

Two attempts per question (--first). Where their answers agree (experiments/answer_agreement.py --trials 4 5), one of
them is returned (scored as their mean). Where they differ, a third attempt is made (--third) and a session adjudicates
the three (--adj, mean of its trials). Controls on the same questions: one attempt (mean of the two), and "retry":
where the two differ, return the third attempt without adjudication. 95% bootstrap intervals over questions; sign test
on the questions that moved. Writes results/replication.{json,md}.
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
import exp_final as X


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--attempts', default='runs-derived/probe-silent'); ap.add_argument('--first', nargs=2, type=int, default=[4, 5])
    ap.add_argument('--third', type=int, default=6); ap.add_argument('--adj', default='runs-adjrep/adjudicate')
    ap.add_argument('--agreement', default='results/answer_agreement_runs-derived_probe-silent_t45.json')
    a = ap.parse_args()
    att, adj = X.load(X.LIVE / a.attempts), X.load(X.LIVE / a.adj)
    judged = json.loads((HERE / a.agreement).read_text())
    t1, t2 = a.first
    keys = sorted(k for k in att if t1 in att[k] and t2 in att[k] and f'{k[0]}:{k[1]}' in judged)
    unit = sum(att[k][t]['cost'] for k in keys for t in a.first) / (2 * len(keys))
    rows, missing = {}, []
    for k in keys:
        p = [att[k][t1]['passed'], att[k][t2]['passed']]
        dis = len([g for g in judged[f'{k[0]}:{k[1]}']['groups'] if g]) != 1
        one = sum(p) / 2
        if not dis: rows[k] = {'dis': False, 'one': one, 'retry': one, 'pipe': one, 'cost': 2.0}; continue
        s = adj.get(k)
        if not s or a.third not in att[k]: missing.append(k); continue
        rate = sum(x['passed'] for x in s.values()) / len(s)
        c = sum(x['cost'] for x in s.values()) / len(s) / unit
        rows[k] = {'dis': True, 'one': one, 'retry': float(att[k][a.third]['passed']), 'pipe': rate, 'cost': 3.0 + c,
                   'trials': [sum(x['passed'] for t, x in s.items() if t == i) for i in sorted(s)]}
    ks = list(rows)
    out, md = {}, [f'# Replication on fresh attempts (trials {t1}, {t2}; third attempt {a.third}; adjudication {a.adj})', '',
                   f"{len(ks)} questions; the two attempts disagree on {sum(r['dis'] for r in rows.values())}" + (f'; left out (no adjudication yet): {len(missing)}' if missing else '') + '.', '',
                   '| Policy | pass@1 | 95% interval | difference from one attempt | 95% interval | up / down | sign test p | cost (attempts) |', '|---|---|---|---|---|---|---|---|']
    for name, col in (('one attempt', 'one'), ('retry on disagreement (third attempt, no adjudication)', 'retry'), ('early stopping with adjudication', 'pipe')):
        v = [rows[k][col] for k in ks]; d = [rows[k][col] - rows[k]['one'] for k in ks]
        lo, hi = X.boot(v); dlo, dhi = X.boot(d)
        up, down = sum(x > 0.01 for x in d), sum(x < -0.01 for x in d)
        cost = 1.0 if col == 'one' else sum((3.0 if rows[k]['dis'] else 2.0) if col == 'retry' else rows[k]['cost'] for k in ks) / len(ks)
        out[name] = {'pass': sum(v) / len(v), 'ci': [lo, hi], 'diff': sum(d) / len(d), 'diff_ci': [dlo, dhi], 'up': up, 'down': down, 'p': X.sign_p(up, down), 'cost': cost}
        md.append(f"| {name} | {sum(v) / len(v):.3f} | {lo:.3f} to {hi:.3f} | " + ('| | | | ' if col == 'one' else f"{sum(d) / len(d):+.3f} | {dlo:+.3f} to {dhi:+.3f} | {up} / {down} | {X.sign_p(up, down):.3f} | ") + f"{cost:.2f} |")
    dk = [k for k in ks if rows[k]['dis']]; ak = [k for k in ks if not rows[k]['dis']]
    m = lambda kk, col: sum(rows[k][col] for k in kk) / max(len(kk), 1)
    md += ['', '| Questions | n | one attempt | retry | adjudication |', '|---|---|---|---|---|',
           f"| attempts agree | {len(ak)} | {m(ak, 'one'):.3f} | {m(ak, 'retry'):.3f} | {m(ak, 'pipe'):.3f} |",
           f"| attempts disagree | {len(dk)} | {m(dk, 'one'):.3f} | {m(dk, 'retry'):.3f} | {m(dk, 'pipe'):.3f} |"]
    (HERE / 'results' / 'replication.json').write_text(json.dumps({'summary': out, 'questions': len(ks), 'disagree': len(dk), 'missing': [f'{k[0]}:{k[1]}' for k in missing],
                                                                    'rows': {f'{k[0]}:{k[1]}': rows[k] for k in ks}}, indent=1))
    (HERE / 'results' / 'replication.md').write_text('\n'.join(md) + '\n')
    print('\n'.join(md))


if __name__ == '__main__':
    main()
