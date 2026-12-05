"""Run-to-run agreement as a failure alarm, and stopping early when two attempts agree (offline, from recorded runs).

    python experiments/exp_stability.py [--tag adj1]

Uses the three baseline attempts per question (runs-derived/probe-silent), the judged grouping of their final answers
(experiments/answer_agreement.py; no grades are read to make it) and the adjudicating sessions of runs-<tag>.
1. Alarm: an answer is flagged when the attempts do not all give the same final answer. Compared with two signals a
   single session offers: the agent hedges in its answer, or gives no answer. Reported per answer (3 per question):
   accuracy with and without the flag, and precision / recall of the flag for wrong answers.
2. Early stopping: run two attempts; when they agree, answer; otherwise run a third and adjudicate. Accuracy and cost
   against one attempt, three attempts with a vote, and three attempts with adjudication on any disagreement.
Writes results/stability_<tag>.md.
"""
from __future__ import annotations
import argparse, itertools, json, os, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
import failure_taxonomy as F

LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()
HEDGE = re.compile(r"(?i)\b(judg(e)?ment call|not (fully |entirely )?(sure|certain|determined)|uncertain|moderate confidence|low confidence|"
                   r"treat (it|this) (as|with)|caveat|ambiguous|depends on|could not verify|did(n't| not) (find a way to )?(check|verify)|assum(ed|ption))")


def prf(flag, wrong):
    tp = sum(f and w for f, w in zip(flag, wrong)); fp = sum(f and not w for f, w in zip(flag, wrong)); fn = sum(w and not f for f, w in zip(flag, wrong))
    acc_f = 1 - tp / max(tp + fp, 1); acc_n = 1 - fn / max(len(flag) - tp - fp, 1)
    return {'flagged': tp + fp, 'precision': tp / max(tp + fp, 1), 'recall': tp / max(tp + fn, 1), 'acc_flagged': acc_f, 'acc_unflagged': acc_n}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--tag', default='adj1'); a = ap.parse_args()
    base = F.load(F.MODELS['haiku'])
    groups = json.loads((HERE / 'results' / 'answer_agreement_runs-derived_probe-silent.json').read_text())
    adj = F.load(LIVE / f'runs-{a.tag}' / 'adjudicate')
    cost = lambda root: (lambda v: sum(v) / max(len(v), 1))([json.loads(p.read_text()).get('cost_usd') or 0 for p in root.glob('*/query*/trial*/result.json')])
    c_att, c_adj = cost(F.MODELS['haiku']), cost(LIVE / f'runs-{a.tag}' / 'adjudicate')
    Q = []
    for k in sorted(base):
        v = base[k][:3]; g = (groups.get(f'{k[0]}:{k[1]}') or {}).get('groups') or []
        if len(v) < 3 or not g: continue
        member = {n: i for i, grp in enumerate(g) for n in grp}
        Q.append({'k': k, 'passed': [x['passed'] for x in v], 'abst': [x['abstained'] for x in v], 'hedge': [bool(HEDGE.search(x['answer'])) for x in v],
                  'same': lambda i, j, m=member: m.get('ABC'[i]) is not None and m.get('ABC'[i]) == m.get('ABC'[j]), 'agree3': len(g) == 1,
                  'adj': (sum(x['passed'] for x in adj[k]) / len(adj[k])) if k in adj else None})
    wrong = [not p for q in Q for p in q['passed']]
    alarms = {'attempts disagree (3 runs)': [not q['agree3'] for q in Q for _ in range(3)],
              'two attempts disagree (2 runs)': [not q['same'](i, (i + 1) % 3) for q in Q for i in range(3)],
              'answer hedges (1 run)': [h for q in Q for h in q['hedge']],
              'no answer given (1 run)': [x for q in Q for x in q['abst']]}
    md = ['# Run-to-run agreement as an alarm, and early stopping (offline)', '',
          f'{len(Q)} questions, {len(wrong)} baseline answers, {sum(wrong)} wrong. Mean cost: attempt ${c_att:.4f}, adjudication ${c_adj:.4f}.', '',
          '## Which answers are wrong? Four alarms', '',
          '| Alarm | answers flagged | flagged that are wrong (precision) | wrong answers flagged (recall) | accuracy when flagged | accuracy when not flagged |', '|---|---|---|---|---|---|']
    for name, flag in alarms.items():
        r = prf(flag, wrong); md.append(f"| {name} | {r['flagged']} | {r['precision']:.2f} | {r['recall']:.2f} | {r['acc_flagged']:.2f} | {r['acc_unflagged']:.2f} |")
    n = len(Q); pol = []
    single = sum(sum(q['passed']) / 3 for q in Q) / n; pol.append(('one attempt', single, c_att))
    # three attempts + vote: the majority group's answer, attempt A when all differ
    def vote(q):
        for i, j in ((0, 1), (0, 2), (1, 2)):
            if q['same'](i, j): return q['passed'][i]
        return q['passed'][0]
    pol.append(('three attempts, majority vote', sum(vote(q) for q in Q) / n, 3 * c_att))
    full = sum((q['adj'] if not q['agree3'] and q['adj'] is not None else q['passed'][0]) for q in Q) / n
    pol.append(('three attempts, adjudicate on disagreement', full, 3 * c_att + c_adj * sum(not q['agree3'] for q in Q) / n))
    acc = costs = 0.0
    for i, j in ((0, 1), (0, 2), (1, 2)):        # every choice of the first two attempts
        for q in Q:
            if q['same'](i, j): acc += q['passed'][i]; costs += 2 * c_att
            else: acc += q['adj'] if q['adj'] is not None else q['passed'][i]; costs += 3 * c_att + c_adj
    pol.append(('two attempts; a third and adjudication only if they disagree', acc / (3 * n), costs / (3 * n)))
    stop = sum(q['same'](i, j) for q in Q for i, j in ((0, 1), (0, 2), (1, 2))) / (3 * n)
    md += ['', '## Accuracy and cost per question', '', '| Policy | pass@1 | cost per question | cost vs one attempt |', '|---|---|---|---|']
    md += [f'| {name} | {acc_:.3f} | ${c:.4f} | {c / c_att:.2f}x |' for name, acc_, c in pol]
    md += ['', f'Two attempts agree on {stop:.0%} of questions, so the early-stopping policy ends there for those.']
    (HERE / 'results' / f'stability_{a.tag}.md').write_text('\n'.join(md) + '\n'); print('\n'.join(md))


if __name__ == '__main__':
    main()
