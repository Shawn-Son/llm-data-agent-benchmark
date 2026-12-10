"""The resolving step with and without the differential report, and the second trigger (verify what agrees but is doubted).

    python experiments/exp_resolve.py --name dab --doubt ~/dab-live/slurm/agree_doubt.txt
    DAB_LIVE=<krama live root> python experiments/exp_resolve.py --name krama --agreement results/answer_agreement_krama.json --doubt <list>

Attempts: <DAB_LIVE>/runs-derived/probe-silent trials 1-3, grouped by final answer in --agreement. Policies, scored per
question as in exp_final.py (agreeing attempts: their mean; a resolving session: the mean of its trials):
  one attempt             mean of the three attempts
  adjudication            attempts disagree -> runs-adjhi/adjudicate
  + differential report   attempts disagree -> runs-adjdiff/adjdiff (the same session with the report of diff_evidence.py)
  + verify                as adjudication, and attempts that agree but are in --doubt (the third of the agreeing
                          questions with the lowest self-check, exp_alarm.py) -> runs-verify/verify
  + both                  the differential report on disagreement and verify on doubted agreement
  report only where ...   the differential report where the program found separating rows or different values, plain
                          adjudication elsewhere; this rule was set AFTER seeing the results, so it is not a test
  row-level vote          attempts disagree and their evidence tables share a row key -> runs-cons/consensus (the last
                          step of the question on the table the attempts' rows vote for); otherwise adjudication
Cost in units of one attempt's mean cost; an evidence session (runs-evid/evidence) is charged three times per
disagreeing question. Also: adjudication with against without the report on the disagreeing questions, split by what
the report could show (results/diff_evidence_<name>.json). Writes results/resolve_<name>.{json,md}.
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
import exp_final as X

LIVE = X.LIVE


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--name', default='dab'); ap.add_argument('--agreement', default='results/answer_agreement_runs-derived_probe-silent.json')
    ap.add_argument('--doubt', default='', help='file with the DATASET:N of the doubted agreeing questions')
    a = ap.parse_args()
    att = X.load(LIVE / 'runs-derived/probe-silent')
    runs = {n: X.load(LIVE / p) for n, p in (('adj', 'runs-adjhi/adjudicate'), ('diff', 'runs-adjdiff/adjdiff'), ('verify', 'runs-verify/verify'), ('evid', 'runs-evid/evidence'), ('cons', 'runs-cons/consensus'))}
    judged = json.loads((HERE / a.agreement).read_text())
    keys = sorted(k for k in att if all(t in att[k] for t in (1, 2, 3)) and f'{k[0]}:{k[1]}' in judged)
    doubt = {(s.split(':')[0], int(s.split(':')[1])) for s in Path(a.doubt).expanduser().read_text().split()} if a.doubt else set()
    dsum = json.loads((HERE / 'results' / f'diff_evidence_{a.name}.json').read_text()) if (HERE / 'results' / f'diff_evidence_{a.name}.json').exists() else {}
    m = lambda xs: sum(xs) / len(xs) if xs else float('nan')
    unit = m([att[k][t]['cost'] for k in keys for t in (1, 2, 3)])
    rate = lambda n, k: m([v['passed'] for v in runs[n][k].values()]) if runs[n].get(k) else None
    cost = lambda n, k: m([v['cost'] for v in runs[n][k].values()]) / unit if runs[n].get(k) else 0.0
    one = {k: m([att[k][t]['passed'] for t in (1, 2, 3)]) for k in keys}
    dis = {k: len([g for g in judged[f'{k[0]}:{k[1]}'].get('groups') or [] if g]) != 1 for k in keys}
    evid = lambda k: sum(v['cost'] for v in runs['evid'].get(k, {}).values()) / unit            # all re-runs of the question

    shows = lambda k: bool((dsum.get(f'{k[0]}:{k[1]}') or {}).get('witnesses') or (dsum.get(f'{k[0]}:{k[1]}') or {}).get('value_diffs'))

    def policy(resolver, verify, gate=False):
        v, c = [], []
        for k in keys:
            if dis[k]:
                r = rate(resolver, k) if not gate or shows(k) else None
                v.append(r if r is not None else rate('adj', k)); c.append(3 + (cost(resolver, k) if r is not None else cost('adj', k)) + (evid(k) if resolver in ('diff', 'cons') else 0.0))
            elif verify and k in doubt and rate('verify', k) is not None: v.append(rate('verify', k)); c.append(3 + cost('verify', k))
            else: v.append(one[k]); c.append(3.0)
        return v, m(c)

    pols = {'one attempt': ([one[k] for k in keys], 1.0), 'adjudication': policy('adj', False), '+ differential report': policy('diff', False),
            '+ verify': policy('adj', True), '+ both': policy('diff', True), 'row-level vote, else adjudication': policy('cons', False),
            'report only where it shows a difference (rule set after the results)': policy('diff', False, gate=True)}
    base = pols['one attempt'][0]
    out = {'questions': len(keys), 'disagree': sum(dis.values()), 'doubted': len([k for k in keys if k in doubt and not dis[k]]), 'unit_cost': unit, 'policies': {}, 'rows': {}}
    md = [f'# Resolving step on {a.name}', '', f"{len(keys)} questions; the attempts disagree on {out['disagree']}; {out['doubted']} agreeing questions are doubted by the self-check. "
          f"Sessions found: differential adjudication {len(runs['diff'])} questions, verify {len(runs['verify'])}, evidence {len(runs['evid'])}.", '',
          '| Policy | pass@1 | difference from one attempt | 95% interval | up / down | sign test p | cost (attempts) |', '|---|---|---|---|---|---|---|']
    for n, (v, c) in pols.items():
        d = [x - y for x, y in zip(v, base)]; up, dn = sum(x > .01 for x in d), sum(x < -.01 for x in d); lo, hi = X.boot(d)
        out['policies'][n] = {'pass': m(v), 'diff': m(d), 'ci': [lo, hi], 'up': up, 'down': dn, 'p': X.sign_p(up, dn), 'cost': c}
        out['rows'][n] = {f'{k[0]}:{k[1]}': x for k, x in zip(keys, v)}
        md.append(f'| {n} | {m(v):.3f} | ' + ('| | | | ' if n == 'one attempt' else f'{m(d):+.3f} | {lo:+.3f} to {hi:+.3f} | {up} / {dn} | {X.sign_p(up, dn):.3f} | ') + f'{c:.2f} |')

    def versus(title, ks, new, old):
        ks = [k for k in ks if rate(new, k) is not None and (old == 'one' or rate(old, k) is not None)]
        if not ks: return
        o = [one[k] if old == 'one' else rate(old, k) for k in ks]; n_ = [rate(new, k) for k in ks]
        d = [x - y for x, y in zip(n_, o)]; up, dn = sum(x > .01 for x in d), sum(x < -.01 for x in d)
        out.setdefault('versus', {})[title] = {'n': len(ks), 'old': m(o), 'new': m(n_), 'one': m([one[k] for k in ks]), 'up': up, 'down': dn, 'p': X.sign_p(up, dn)}
        md.append(f'| {title} | {len(ks)} | {m([one[k] for k in ks]):.3f} | {m(o):.3f} | {m(n_):.3f} | {up} / {dn} | {X.sign_p(up, dn):.3f} |')

    md += ['', '| Questions | n | one attempt | without | with | up / down | sign test p |', '|---|---|---|---|---|---|---|']
    dk = [k for k in keys if dis[k]]
    info = lambda k: dsum.get(f'{k[0]}:{k[1]}') or {}
    versus('disagree: report against no report', dk, 'diff', 'adj')
    versus('  the report shows separating rows or values', [k for k in dk if info(k).get('witnesses') or info(k).get('value_diffs')], 'diff', 'adj')
    versus('  the report shows no difference or could not line up', [k for k in dk if not (info(k).get('witnesses') or info(k).get('value_diffs'))], 'diff', 'adj')
    versus('  three different answers', [k for k in dk if len([g for g in judged[f'{k[0]}:{k[1]}'].get('groups') or [] if g]) >= 3], 'diff', 'adj')
    versus('  two against one', [k for k in dk if len([g for g in judged[f'{k[0]}:{k[1]}'].get('groups') or [] if g]) == 2], 'diff', 'adj')
    versus('disagree: row-level vote against adjudication', dk, 'cons', 'adj')
    versus('disagree: row-level vote against one attempt', dk, 'cons', 'one')
    versus('disagree: row-level vote against adjudication with the report', dk, 'cons', 'diff')
    versus('agree but doubted: verify against keeping the answer', [k for k in keys if not dis[k] and k in doubt], 'verify', 'one')
    for n in ('adj', 'diff', 'verify', 'cons'):
        ks = [k for k in runs[n] if k in one]
        if ks: md.append(f"\nMean cost of one {n} session: {m([cost(n, k) for k in ks]):.2f} attempts.")
    ks = [k for k in runs['evid'] if k in one]
    if ks: md.append(f"Mean cost of the three evidence re-runs of a question: {m([evid(k) for k in ks]):.2f} attempts.")
    (HERE / 'results' / f'resolve_{a.name}.json').write_text(json.dumps(out, indent=1))
    (HERE / 'results' / f'resolve_{a.name}.md').write_text('\n'.join(md) + '\n')
    print('\n'.join(md))


if __name__ == '__main__':
    main()
