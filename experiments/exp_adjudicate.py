"""Adjudication of disagreeing attempts: results of the `adjudicate` condition against the attempts it read.

    python experiments/exp_adjudicate.py --tag adj1

Per question: the three attempts (runs-derived/probe-silent trials 1-3, googlelocal q2 rescored as in failure_taxonomy)
and the adjudicating sessions of runs-<tag>/adjudicate. Reported:
  single     mean pass rate of one attempt (pass@1 of the baseline)
  vote       the attempt whose answer agrees most with the other two
  adjudicate the adjudicating session's answer, on every question
  pipeline   adjudicate only where the attempts disagree; elsewhere attempt 1. Disagreement is judged from the answers
             only, never the grades: by experiments/answer_agreement.py when its file exists (an LLM groups the attempts
             by final answer), else by answer-token overlap below a threshold or an attempt without an answer.
  oracle     any attempt right (the ceiling of choosing among the attempts)
and the same split by how many attempts were right (0, 1-2, 3), which shows repairs and damage separately.
Writes results/adjudicate_<tag>.{json,md}.
"""
from __future__ import annotations
import argparse, json, os, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
import failure_taxonomy as F
from dabcheck.stepcheck.check import answer_tokens

LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()


def overlap(a: str, b: str) -> float:
    ta, tb = answer_tokens(a), answer_tokens(b)
    if not ta and not tb: return 1.0 if a.strip()[:80] == b.strip()[:80] else 0.0
    return len(ta & tb) / max(min(len(ta), len(tb)), 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--tag', default='adj1'); ap.add_argument('--threshold', type=float, default=0.67)
    ap.add_argument('--tokens', action='store_true', help='use the token-overlap trigger even when the judged agreement file exists')
    a = ap.parse_args()
    base = F.load(F.MODELS['haiku'])
    adj = F.load(LIVE / f'runs-{a.tag}' / 'adjudicate')
    cost = 0.0
    for p in (LIVE / f'runs-{a.tag}' / 'adjudicate').glob('*/query*/trial*/result.json'):
        cost += json.loads(p.read_text()).get('cost_usd') or 0.0
    agf = HERE / 'results' / 'answer_agreement_runs-derived_probe-silent.json'
    judged = json.loads(agf.read_text()) if agf.exists() and not a.tokens else {}
    rows = []
    for k in sorted(base):
        v = base[k][:3]
        if k not in adj or len(v) < 3: continue
        ov = [[overlap(v[i]['answer'], v[j]['answer']) for j in range(3)] for i in range(3)]
        pair_min = min(ov[i][j] for i in range(3) for j in range(i + 1, 3))
        vote = max(range(3), key=lambda i: sum(ov[i][j] for j in range(3) if j != i))
        rows.append({'dataset': k[0], 'query': k[1], 'attempts': [x['passed'] for x in v], 'n_right': sum(x['passed'] for x in v),
                     'min_overlap': round(pair_min, 2), 'abstained': any(x['abstained'] for x in v), 'vote': v[vote]['passed'],
                     'groups': (judged.get(f'{k[0]}:{k[1]}') or {}).get('groups'),
                     'adjudicated': [x['passed'] for x in adj[k]], 'adj_rate': sum(x['passed'] for x in adj[k]) / len(adj[k])})
    n = len(rows)
    trig = (lambda r: len(r['groups'] or [[], []]) != 1) if judged else (lambda r: r['min_overlap'] < a.threshold or r['abstained'])
    how = 'an LLM judge finds more than one final answer among the attempts' if judged else f'answer-token overlap below {a.threshold} or an attempt without an answer'
    def score(rs):
        m = len(rs) or 1
        return {'n': len(rs), 'single': sum(r['n_right'] / 3 for r in rs) / m, 'vote': sum(r['vote'] for r in rs) / m,
                'adjudicate': sum(r['adj_rate'] for r in rs) / m,
                'pipeline': sum(r['adj_rate'] if trig(r) else r['attempts'][0] for r in rs) / m, 'oracle': sum(r['n_right'] > 0 for r in rs) / m}
    groups = {'all': rows, 'attempts disagree': [r for r in rows if trig(r)], 'attempts agree': [r for r in rows if not trig(r)], 'no attempt right': [r for r in rows if r['n_right'] == 0], '1-2 attempts right': [r for r in rows if 0 < r['n_right'] < 3],
              '3 attempts right': [r for r in rows if r['n_right'] == 3]}
    out = {g: score(rs) for g, rs in groups.items()}
    (HERE / 'results' / f'adjudicate_{a.tag}.json').write_text(json.dumps({'summary': out, 'rows': rows, 'cost_usd': round(cost, 2)}, indent=1))
    md = [f'# Adjudication of three attempts ({a.tag})', '',
          f'{n} questions; adjudicating sessions cost ${cost:.2f}. Disagreement trigger: {how} ({sum(1 for r in rows if trig(r))} questions).', '',
          '| Questions | n | single attempt | vote | adjudicate (always) | pipeline (on disagreement) | oracle (any attempt) |', '|---|---|---|---|---|---|---|']
    md += [f"| {g} | {s['n']} | {s['single']:.3f} | {s['vote']:.3f} | {s['adjudicate']:.3f} | {s['pipeline']:.3f} | {s['oracle']:.3f} |" for g, s in out.items()]
    md += ['', '## Questions the adjudication changed', '', '| Question | attempts right | adjudicated | |', '|---|---|---|---|']
    for r in rows:
        d = r['adj_rate'] - r['n_right'] / 3
        if abs(d) > 0.01: md.append(f"| {r['dataset']} q{r['query']} | {r['n_right']}/3 | {sum(r['adjudicated'])}/{len(r['adjudicated'])} | {'gain' if d > 0 else 'loss'} |")
    (HERE / 'results' / f'adjudicate_{a.tag}.md').write_text('\n'.join(md) + '\n')
    print('\n'.join(md))


if __name__ == '__main__':
    main()
