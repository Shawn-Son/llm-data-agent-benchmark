"""Fixed rule that picks the 30 questions of the final terra study (spec docs/superpowers/specs/2026-12-03-final-terra30-design.md).

The rule uses no terra outcome. The terra baseline (original run + run 1) is reused on the selected questions, so
selecting on terra results would bias that baseline (regression to the mean). Difficulty comes from the ten
Haiku runs on record instead: baseline trials 1-2, the fdj / docetl / sqlverify conditions and midrun trial 1 B, M,
G, P, S. None of those conditions moved accuracy beyond noise, so the ten runs are used as ten draws.

Rule
1. Exclude questions whose grade does not measure the answer: the terra run-1 unscored question (DEPS_DEV_V1 q1),
   validator false negatives found in the failure review (PATENTS q3, googlelocal q3, cve q5, civic_unstructured q3,
   civic_unstructured q7) and ground truth the data cannot reproduce (GITHUB_REPOS q1, all agnews questions).
2. Keep questions Haiku answered right in 1 to 8 of 10 runs (neither solved nor unsolved).
3. Rank by p (1 - p), p = Haiku pass rate; at most 4 questions per dataset; ties broken by sha256(seed:dataset:q).
4. Take the first 30.

Usage: python3 experiments/select30.py [--out docs/final30_questions.json]
"""
import argparse, csv, hashlib, json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
R = ROOT / 'results'
SEED = 0
N, CAP, LO, HI = 30, 4, 1, 8
EXCLUDE = {
    ('DEPS_DEV_V1', 1): 'terra run 1 unscored (NFS lock error)',
    ('PATENTS', 3): 'validator false negative (find() on a no-space name)',
    ('googlelocal', 3): 'validator false negative (requires the full 7-day schedule)',
    ('cve', 5): 'validator false negative ("1." rejected)',
    ('civic_unstructured', 3): 'validator false negative (Haiku run 2)',
    ('civic_unstructured', 7): 'validator false negative (both models)',
    ('GITHUB_REPOS', 1): 'ground-truth denominator not reproducible',
    **{('agnews', q): 'needs AG News labels that are not in the database' for q in range(1, 5)},
}
HAIKU = ['h1', 'h2', 'fdj', 'docetl', 'sqlverify', 'mrB', 'mrM', 'mrG', 'mrP', 'mrS']


def b(x): return {'True': 1, 'False': 0}.get(x)


def load():
    q = {}
    for r in csv.DictReader(open(R / 'terra-native-104x3/aggregate/questions.csv')):
        q[(r['dataset'], int(r['query']))] = {'T0': b(r['original']), 'T1': b(r['trial1'])}
    for r in csv.DictReader(open(R / 'haiku-claude-104x3/aggregate/questions.csv')):
        q[(r['dataset'], int(r['query']))].update(h1=b(r['trial1']), h2=b(r['trial2']))
    for m in ('fdj', 'docetl', 'sqlverify'):
        for r in csv.DictReader(open(R / f'haiku-claude-{m}-104x3/trial1/method_runs.csv')):
            q[(r['dataset'], int(r['query']))][m] = b(r['passed'])
    for line in open(R / 'midrun/trial1/stage_analysis.txt'):
        m = re.match(r'^(\S+)\s+(\d+) [HD] \| ([BMGPS-]{5}) \|', line)
        if m:
            for i, c in enumerate('BMGPS'):
                q[(m.group(1), int(m.group(2)))]['mr' + c] = int(m.group(3)[i] == c)
    cats = {}
    for r in csv.DictReader(open(R / 'failure-review/both_runs_wrong.csv')):
        cats.setdefault((r['dataset'], int(r['query'].replace('query', ''))), set()).add(f"{r['model']}: {r['primary']}")
    return q, cats


def tie(k): return hashlib.sha256(f'{SEED}:{k[0]}:{k[1]}'.encode()).hexdigest()


def select(q):
    pool = []
    for k, v in q.items():
        runs = [v[h] for h in HAIKU if v.get(h) is not None]
        assert len(runs) == 10, (k, runs)
        right = sum(runs)
        if k in EXCLUDE or not LO <= right <= HI: continue
        p = right / 10
        pool.append((-p * (1 - p), tie(k), k, right))
    pool.sort()
    chosen, per = [], {}
    for _, _, k, right in pool:
        if per.get(k[0], 0) >= CAP: continue
        per[k[0]] = per.get(k[0], 0) + 1
        chosen.append((k, right))
        if len(chosen) == N: break
    assert len(chosen) == N, len(chosen)
    return chosen, pool


def main():
    a = argparse.ArgumentParser(); a.add_argument('--out', default=str(ROOT / 'docs/final30_questions.json'))
    out = Path(a.parse_args().out)
    q, cats = load()
    chosen, pool = select(q)
    rows = [{'dataset': k[0], 'query': k[1], 'haiku_right_of_10': right,
             'terra_baseline': [q[k]['T0'], q[k]['T1']], 'both_wrong_review': sorted(cats.get(k, []))}
            for k, right in sorted(chosen)]
    dropped = [{'dataset': k[0], 'query': k[1], 'haiku_right_of_10': r} for _, _, k, r in pool if (k, r) not in chosen]
    out.write_text(json.dumps({'rule': __doc__.split('Rule')[1].split('Usage')[0].strip(), 'seed': SEED,
                               'questions': rows, 'eligible_not_chosen': dropped,
                               'excluded': [{'dataset': k[0], 'query': k[1], 'reason': v} for k, v in sorted(EXCLUDE.items())]},
                              indent=1) + '\n')
    t = sum(sum(r['terra_baseline']) for r in rows)
    print(f'{len(rows)} questions, {len(pool)} eligible; terra baseline on them: {t} of 60 runs right')
    for r in rows: print(f"{r['dataset']:20s} q{r['query']:<3d} H {r['haiku_right_of_10']}/10  T {r['terra_baseline']}  {'; '.join(r['both_wrong_review'])}")
    print('eligible, not chosen:', ', '.join(f"{d['dataset']} q{d['query']}" for d in dropped))


if __name__ == '__main__': main()
