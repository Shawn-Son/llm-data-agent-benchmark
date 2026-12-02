"""Key rewrites proposed by an LLM and verified on the data, against the canonical-key ladder and the program search.

    python experiments/exp_propose_joins.py                     # every problem, every method
    python experiments/exp_propose_joins.py --only synthetic    # the synthetic encodings only

Problems (a left and a right key column; the method sees the values and the column names only):
  synthetic   six encodings defined in tests/test_keysearch.py (not DataAgentBench's): 40% of the left keys are written
              as the right side writes them, 60% encoded and wrapped in noise. Truth: the id each key was made from.
  cve         kev_entries.cve_ref ~ cves.cve_id (development dataset). Truth: the CVE the entry's notes cite; a right
              value counts as that CVE when DataAgentBench's corrupt.py, used as a black box, confirms it.
  held-out    joins found by exp_heldout_keys on datasets the methods were not built on (no truth: matches only), and
              GITHUB_REPOS files.id ~ contents.id, whose keys are written alike and do not overlap (a coverage gap):
              there nothing must be accepted.
Methods: ladder (KEY_RULES of the probes), dsl (keysearch.search_join, decoders learned from matched pairs),
propose (an LLM proposes left()/right(), dabcheck.propose verifies; model per --models), first (the first proposal,
unverified: the verifier ablation). Writes results/propose_joins.{json,md}.
"""
from __future__ import annotations
import argparse, json, os, random, sys, time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE.parent / 'tests')); sys.path.insert(0, str(HERE))
from dabcheck import keysearch as ks
from dabcheck import propose as pr
from dabcheck.dabdata import DABDataset
from dabcheck.llm import LLM
from dabcheck.stepcheck.probe import Executor, KEY_RULES, ProbeSkip

DAB = Path(os.environ.get('DAB_ROOT', Path.home() / 'DataAgentBench'))
HELD_OUT = [('PANCANCER_ATLAS', 'Mutation_Data', 'ParticipantBarcode', 'clinical_info', 'patient_id'),
            ('bookreview', 'review', 'purchase_id', 'books_info', 'book_id'),
            ('crmarenapro', 'Case', 'AccountId', 'Account', 'Id'),
            ('imdb', 'movie_keyword', 'keyword_id', 'keyword', 'id'),
            ('GITHUB_REPOS', 'files', 'id', 'contents', 'id')]                # negative control


def synthetic(seed=11):
    import test_keysearch as tk
    rng = random.Random(seed); out = []
    for fam in tk.FAMILIES:
        if fam == 'plain': continue
        ids = tk._cves(rng, 300)
        left, truth = [], {}
        for i, c in enumerate(ids):
            k = c if i % 5 < 2 else tk._key(rng, fam, c)
            left.append(k); truth[k] = c
        right = ids + [c for c in tk._cves(rng, 400) if c not in set(ids)][:200]
        out.append({'name': f'synthetic:{fam}', 'left_name': 'events.ref', 'right_name': 'registry.cve_id', 'left': left, 'right': right, 'truth': truth})
    return out


def column(ds_name, table, col, limit=300_000):
    ds = DABDataset(DAB, ds_name); ex = Executor(ds, timeout=120)
    low = table.lower(); alias, cols = ex.catalog.tables[low]; real = ex.catalog.real[low]
    if ds.kind(alias) == 'mongo':
        return [str(d[col]) for d in ds.documents(alias, real) if d.get(col) is not None][:limit]
    return [str(r[0]) for r in ex.run(alias, f'SELECT "{col}" FROM "{real}" WHERE "{col}" IS NOT NULL LIMIT {limit}', limit)]


def held_out():
    return [{'name': f'held-out:{d}', 'left_name': f'{t1}.{c1}', 'right_name': f'{t2}.{c2}', 'left': column(d, t1, c1), 'right': column(d, t2, c2),
             'truth': None, 'negative': d == 'GITHUB_REPOS'} for d, t1, c1, t2, c2 in HELD_OUT]


def cve():
    import sqlite3
    import exp_cve_keysearch as ec
    kev = ec.kev_db(); vul = sqlite3.connect(f'file:{ec.Q}/query_dataset/vulns.db?mode=ro', uri=True)
    cols = [r[1] for r in kev.execute('PRAGMA table_info(kev_entries)')]
    rows = [(r[0], [str(x) for x in r[1:] if x is not None]) for r in kev.execute('SELECT ' + ', '.join(f'"{c}"' for c in cols) + ' FROM kev_entries')]
    pairs, _ = ks.mine_examples(rows)
    left = [r[0] for r in kev.execute('SELECT cve_ref FROM kev_entries')]; right = [r[0] for r in vul.execute('SELECT cve_id FROM cves')]
    fn = ec.oracle()
    return [{'name': 'cve:kev~cves', 'left_name': 'kev_entries.cve_ref', 'right_name': 'cves.cve_id', 'left': left, 'right': right,
             'truth': dict(pairs), 'is_cve': lambda r, c: r == c or ec.confirmed(fn, r, c)}]


def pairs_of(left_src, right_src, L, R):
    lk = pr.apply(pr.compile_fn(left_src, 'left'), L, 60); rk = pr.apply(pr.compile_fn(right_src, 'right'), R, 60)
    idx = {}
    for v, k in rk.items():
        if k is not None: idx.setdefault(k, []).append(v)
    return {v: idx[k] for v, k in lk.items() if k is not None and k in idx}


def precision(prob, mapping):
    """Of the left keys with a known truth that the mapping pairs, the share paired with their own id (and only it)."""
    truth = prob.get('truth')
    if not truth: return None
    same = prob.get('is_cve') or (lambda r, c: r == c)
    judged = [(v, ps) for v, ps in mapping.items() if v in truth]
    if not judged: return {'judged': 0}
    right = sum(1 for v, ps in judged if len(ps) == 1 and same(ps[0], truth[v]))
    return {'judged': len(judged), 'right': right, 'precision': round(right / len(judged), 4),
            'recall_of_truth': round(right / len([v for v in set(prob['left']) if v in truth]), 4)}


def ladder(prob):
    """The probes' ladder: the rule that matches the most left keys, among rules that keep distinct keys distinct (one
    side may merge only when nearly all its merged keys find a partner, as in probe._key_ladder)."""
    L, R = set(prob['left']), set(prob['right'])
    best = ('as written', len(L & R))
    for name, fn in KEY_RULES.items():
        lm = {fn(v) for v in L} - {None}; rm = {fn(v) for v in R} - {None}
        n_keys = len(lm & rm)
        lmerge, rmerge = len(lm) < 0.99 * len(L), len(rm) < 0.99 * len(R)
        if (lmerge and rmerge) or (lmerge and n_keys < 0.9 * len(lm)) or (rmerge and n_keys < 0.9 * len(rm)): continue
        n = sum(1 for v in L if fn(v) in rm)
        if n > best[1]: best = (name, n)
    return {'rule': best[0], 'matched': best[1]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--only', nargs='*', default=['synthetic', 'cve', 'held-out'])
    ap.add_argument('--models', nargs='*', default=['claude-opus-5-5', 'claude-haiku-5-5'])
    ap.add_argument('--budget', type=float, default=8.0)
    ap.add_argument('--no-dsl', action='store_true')
    ap.add_argument('--workers', type=int, default=8)
    args = ap.parse_args()
    t0 = time.time(); log = lambda m: print(f'[{time.time() - t0:7.1f}s] {m}', flush=True)
    probs = (synthetic() if 'synthetic' in args.only else []) + (cve() if 'cve' in args.only else []) + (held_out() if 'held-out' in args.only else [])
    llm = LLM(model=args.models[0], cheap_model=args.models[-1], budget_usd=args.budget)
    base = KEY_RULES[next(iter(KEY_RULES))]
    out = []
    for prob in probs:
        p = pr.JoinProblem(prob['left_name'], prob['right_name'], prob['left'], prob['right'], baseline=lambda v: base(v))
        row = {'problem': prob['name'], 'left_keys': len(p.L), 'right_keys': len(p.R), 'smaller_side': len(p.small()),
               'negative': bool(prob.get('negative')), 'ladder': ladder(prob)}
        row['baseline_matched'] = len(p.base_partner) if p.left_small else None
        log(f"{prob['name']}: {len(p.L)} x {len(p.R)} keys; ladder {row['ladder']}")
        if prob['name'].startswith('cve'): row['dsl'] = {'see': 'results/cve_keysearch.json (two hours of search; not repeated here)'}
        elif not args.no_dsl:
            try:
                r = ks.search_join(prob['left'], prob['right'], learn_decoders=True, workers=args.workers)
                row['dsl'] = {k: v for k, v in r.items() if not k.startswith('_') and k not in ('decoded_examples',)}
            except Exception as e: row['dsl'] = {'error': f'{type(e).__name__}: {e}'[:200]}
            log(f"  dsl: {row['dsl'].get('matches_after', row['dsl'].get('matches'))}")
        for model in args.models:
            got = pr.propose_join(llm, p, model=model, log=log)
            res = {'calls': got['calls'], 'proposals': len(got['tried']), 'accepted': bool(got['accepted'])}
            if got['accepted']:
                a = got['accepted']
                res.update(why=a['why'], matched_after=a['matched_after'], unseen=f"{a['unseen_gained']}/{a['unseen_unmatched']}", left_src=a['left_src'], right_src=a['right_src'])
                res['truth'] = precision(prob, pairs_of(a['left_src'], a['right_src'], p.L, p.R))
            if got['tried']:
                f = got['tried'][0]
                first = {'why': f['why'], 'matched_after': f['matched_after'], 'rejected_for': f['reasons']}
                try: first['truth'] = precision(prob, pairs_of(f['left_src'], f['right_src'], p.L, p.R))
                except pr.Rejected as e: first['truth'] = {'error': str(e)}
                res['first'] = first
            row[model] = res
            log(f"  {model}: accepted={res['accepted']} {res.get('matched_after')} truth={res.get('truth')}")
        out.append(row)
        (HERE / 'results' / 'propose_joins.json').write_text(json.dumps(out, indent=1, default=str))
    row_md = ['# Key rewrites: proposed by an LLM, verified on the data', '', f'`experiments/exp_propose_joins.py`; LLM spend ${llm.usage.cost_usd:.2f}.', '',
              '| Problem | smaller side | as written / best rule | program search | ' + ' | '.join(f'{m} verified (precision) | {m} first proposal, unverified (precision)' for m in args.models) + ' |',
              '|---|---|---|---|' + '---|---|' * len(args.models)]
    def prec(t): return f" ({t['precision']:.0%})" if t and t.get('precision') is not None else ''
    for r in out:
        cells = [r['problem'] + (' (negative control)' if r['negative'] else ''), str(r['smaller_side']),
                 f"{r['baseline_matched'] if r['baseline_matched'] is not None else '-'} / {r['ladder']['matched']}",
                 str((r.get('dsl') or {}).get('matches_after', (r.get('dsl') or {}).get('matches', '-')))]
        for m in args.models:
            x = r[m]
            cells.append(f"{x['matched_after']}{prec(x.get('truth'))}" if x['accepted'] else 'none accepted')
            f = x.get('first')
            cells.append(f"{f['matched_after']}{prec(f.get('truth'))}" if f else '-')
        row_md.append('| ' + ' | '.join(cells) + ' |')
    (HERE / 'results' / 'propose_joins.md').write_text('\n'.join(row_md) + '\n')
    log(f'wrote results/propose_joins.{{json,md}}; spend ${llm.usage.cost_usd:.2f}')


if __name__ == '__main__':
    main()
