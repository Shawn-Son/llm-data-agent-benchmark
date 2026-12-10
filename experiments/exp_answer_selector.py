"""Learned answer selection (a light outcome reward model): run the agent k times, keep the answer a classifier scores
highest. Evaluated leave-one-dataset-out on the recorded live sessions, against random choice, agreement voting and
the oracle (any of the k is right).

    python experiments/exp_answer_selector.py [--tag derived] [--k 3]

Features of one session within a group of k sessions of the same question and condition (no ground truth):
  agreement   mean and max overlap of its answer's values (numbers, names) with the other k-1 answers
  answer      length, count of numbers, hedging words ('or', 'depending', 'alternatively', 'cannot'), a question back
  trajectory  turns, tool errors (tracebacks), steps, cost
  checker     warnings the current checker would send (replay_<tag>_defer.json), by kind
The label (passed, from the question's validate.py) is used only to train and to score. Writes
results/answer_selector.{json,md}.
"""
from __future__ import annotations
import argparse, itertools, json, os, random, re, sys
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dabcheck.stepcheck.check import answer_tokens

LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()
HEDGE = re.compile(r"(?i)\b(?:or|depending|alternatively|either|ambiguous|cannot|can't|couldn't|unable|not possible|estimate|approximately|roughly|unclear)\b")
KINDS = ('filter_values', 'extract', 'date_field', 'answer', 'date_parse', 'join_keys', 'join_match', 'limit', 'open')


def load(tag: str, conditions):
    warn = {}
    rf = HERE / 'results' / f'replay_{tag}_defer.json'
    if rf.exists():
        for r in json.loads(rf.read_text()):
            if 'dataset' in r: warn[(r['condition'], r['dataset'], r['query'], r['trial'])] = r['warnings']
    sessions = []
    for c in conditions:
        for f in sorted((LIVE / f'runs-{tag}' / c).glob('*/query*/trial*')):
            try: res = json.loads((f / 'result.json').read_text())
            except (OSError, ValueError): continue
            ds, q, t = f.parts[-3], f.parts[-2][5:], f.name
            try: ans = (f / 'answer.txt').read_text()
            except OSError: ans = ''
            ev = (f / 'events.jsonl').read_text() if (f / 'events.jsonl').exists() else ''
            steps = sum(1 for _ in open(f / 'stepcheck' / 'steps.jsonl')) if (f / 'stepcheck' / 'steps.jsonl').exists() else 0
            w = warn.get((c, ds, q, t), [])
            sessions.append({'condition': c, 'dataset': ds, 'query': q, 'trial': t, 'passed': bool(res.get('passed')), 'answer': ans,
                             'tokens': answer_tokens(ans), 'turns': res.get('turns') or 0, 'cost': res.get('cost_usd') or 0,
                             'errors': ev.count('Traceback (most recent call last)'), 'steps': steps,
                             'kinds': [x['key'].split(':')[0] for x in w]})
    return sessions


def features(s, others):
    sims = [len(s['tokens'] & o['tokens']) / max(len(s['tokens'] | o['tokens']), 1) for o in others] or [0.0]
    a = s['answer']
    return [np.mean(sims), max(sims), float(any(x > 0.6 for x in sims)),
            np.log1p(len(a)), len(re.findall(r'\d[\d,.]*', a)) / 10, len(HEDGE.findall(a)) / 5, float(a.rstrip().endswith('?')), float(not a.strip()),
            np.log1p(s['turns']), np.log1p(s['errors']), np.log1p(s['steps']), np.log1p(1000 * s['cost'])] + \
           [float(s['kinds'].count(k) > 0) for k in KINDS]


def groups(sessions, k, rng, per_group=20):
    by = defaultdict(list)
    for s in sessions: by[(s['condition'], s['dataset'], s['query'])].append(s)
    out = []
    for key, ss in by.items():
        if len(ss) < k: continue
        combos = list(itertools.combinations(range(len(ss)), k))
        rng.shuffle(combos)
        for combo in combos[:per_group]: out.append((key, [ss[i] for i in combo]))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--tag', default='derived'); ap.add_argument('--k', type=int, default=3)
    ap.add_argument('--conditions', nargs='*', default=['probe-silent', 'derived'])
    args = ap.parse_args()
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    rng = random.Random(0)
    sessions = load(args.tag, args.conditions)
    gs = groups(sessions, args.k, rng)
    datasets = sorted({key[1] for key, _ in gs})
    res = defaultdict(list); per_ds = {}
    for held in datasets:
        train = [(features(s, [o for o in g if o is not s]), s['passed']) for key, g in gs if key[1] != held for s in g]
        X, y = np.array([x for x, _ in train]), np.array([v for _, v in train])
        sc = StandardScaler().fit(X); clf = LogisticRegression(max_iter=2000, class_weight='balanced').fit(sc.transform(X), y)
        test = [(key, g) for key, g in gs if key[1] == held]
        d = defaultdict(list)
        for key, g in test:
            F = np.array([features(s, [o for o in g if o is not s]) for s in g])
            score = clf.predict_proba(sc.transform(F))[:, 1]
            vote = F[:, 0]                                          # mean agreement: self-consistency
            for name, pick in (('selector', int(np.argmax(score))), ('agreement vote', int(np.argmax(vote)))):
                d[name].append(g[pick]['passed'])
            d['random (pass@1)'].append(np.mean([s['passed'] for s in g])); d['oracle (any of k)'].append(any(s['passed'] for s in g))
        per_ds[held] = {m: round(float(np.mean(v)), 3) for m, v in d.items()}
        for m, v in d.items(): res[m] += v
    # weight every question equally: mean over groups within a question first
    summary = {m: round(float(np.mean(v)), 4) for m, v in res.items()}
    out = {'k': args.k, 'sessions': len(sessions), 'groups': len(gs), 'summary': summary, 'per_dataset': per_ds}
    (HERE / 'results' / 'answer_selector.json').write_text(json.dumps(out, indent=1))
    md = [f'# Learned answer selection over k={args.k} attempts (leave-one-dataset-out)', '',
          f'{len(sessions)} sessions ({", ".join(args.conditions)}), {len(gs)} groups of {args.k}. Accuracy of the kept answer:', '',
          '| Method | accuracy |', '|---|---|'] + [f'| {m} | {v:.3f} |' for m, v in summary.items()] + \
         ['', '| Held-out dataset | ' + ' | '.join(summary) + ' |', '|---|' + '---|' * len(summary)] + \
         [f'| {d} | ' + ' | '.join(f"{v.get(m, float('nan')):.3f}" for m in summary) + ' |' for d, v in per_ds.items()]
    (HERE / 'results' / 'answer_selector.md').write_text('\n'.join(md) + '\n')
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
