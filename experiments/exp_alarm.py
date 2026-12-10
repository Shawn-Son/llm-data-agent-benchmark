"""How well can a wrong answer be told from a right one without the ground truth? Three signals, per attempt.

    python experiments/exp_alarm.py [--name dab] [--trials 1 2 3] [--all-trials 1 2 3 4 5] [--no-selfcheck]
    DAB_LIVE=<krama live root> DAB_ROOT=<krama root> python experiments/exp_alarm.py --name krama --agreement results/answer_agreement_krama.json

Signals (each is a confidence that the attempt's answer is right; none reads a grade):
  agreement   the share of the attempts at the question that give this attempt's final answer (answer_agreement.py):
              1/3, 2/3 or 1 with three attempts; also with the first two only, and with five where they exist
  self-check  JUDGE_MODEL (the agent's model) reads the question, the attempt's steps and its answer, and states the
              probability that the answer is right (0-100). One call per attempt, cached
  rules       1 when the step checks of dabcheck.stepcheck recorded no finding in the session, 0 when they did (the
              hooks ran silently in these sessions; `findings` of result.json)
Per signal: AUROC over attempts (the probability that a right attempt gets a higher confidence than a wrong one, ties
count half; 0.5 = no information) with a 95% bootstrap interval over questions, and selective accuracy: the pass rate of
the attempts kept when only the most confident share is answered. Writes results/alarm_<name>.{json,md}.
"""
from __future__ import annotations
import argparse, concurrent.futures, json, os, random, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
import exp_final as X

LIVE = X.LIVE
JUDGE_MODEL = 'claude-haiku-5-5'
ASK = ('Above are a question about a set of databases or files, the steps a data agent ran, and the answer it gave. Estimate the '
       'probability that the answer is correct, that is, that a strict grader holding the true answer would accept it. Look at '
       'whether the steps compute what the question asks, and at anything unsafe in them (filters, joins, parsing, units, the '
       'reading of the question). Reply with JSON only: {"confidence": <a whole number from 0 to 100>, "reason": "<one sentence>"}')


def auroc(pairs: list) -> float:
    """pairs: (confidence, right). P(a right attempt outranks a wrong one), ties count half."""
    pos = [s for s, y in pairs if y]; neg = [s for s, y in pairs if not y]
    if not pos or not neg: return float('nan')
    order = sorted(pairs, key=lambda p: p[0])
    rank_sum, i = 0.0, 0
    while i < len(order):
        j = i
        while j < len(order) and order[j][0] == order[i][0]: j += 1
        mid = (i + j + 1) / 2                                   # mean rank of the tie group (1-based)
        rank_sum += mid * sum(1 for k in range(i, j) if order[k][1])
        i = j
    return (rank_sum - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


def boot_auroc(by_q: dict, n: int = 2000, seed: int = 0) -> tuple:
    rnd, qs = random.Random(seed), list(by_q)
    vals = []
    for _ in range(n):
        sample = [p for _ in qs for p in by_q[qs[rnd.randrange(len(qs))]]]
        a = auroc(sample)
        if a == a: vals.append(a)
    vals.sort()
    return (vals[int(0.025 * len(vals))], vals[int(0.975 * len(vals)) - 1]) if vals else (float('nan'), float('nan'))


def selective(pairs: list, coverage: float) -> float:
    """Pass rate of the most confident `coverage` share of the attempts (ties at the cut are shared in proportion)."""
    order = sorted(pairs, key=lambda p: -p[0]); need = coverage * len(order); got = right = 0.0; i = 0
    while i < len(order) and got < need - 1e-9:
        j = i
        while j < len(order) and order[j][0] == order[i][0]: j += 1
        take = min(j - i, need - got); rate = sum(y for _, y in order[i:j]) / (j - i)
        got += take; right += take * rate; i = j
    return right / got if got else float('nan')


def self_check(keys: list, attempts: Path, trials: list, dab: Path) -> dict:
    """{(dataset, q, trial): confidence 0..1} from one cached JUDGE_MODEL call per attempt."""
    from dabcheck.llm import LLM
    import live_probe as P
    key = next(l.split('=', 1)[1].strip().strip('"\'') for l in (HERE.parent / '.env').read_text().splitlines() if l.startswith('ANTHROPIC_API_KEY='))
    llm = LLM(model=JUDGE_MODEL, cheap_model=JUDGE_MODEL, api_key=key, allowed_models={JUDGE_MODEL}, budget_usd=1.0, cache_dir=LIVE / 'selfcheck-cache')
    P.ATTEMPTS = attempts

    def one(job):
        ds, q, t = job
        v = json.loads((dab / f'query_{ds}' / f'query{q}' / 'query.json').read_text()); question = (v if isinstance(v, str) else v['query']).strip()
        body = P.attempts_block(ds, q, trials=(t,), head='STEPS AND ANSWER OF THE AGENT').replace('ATTEMPT A', 'THE AGENT')
        try: r = llm.json(f'QUESTION:\n{question}\n\n{body}\n\n{ASK}', max_tokens=300, tag=f'selfcheck:{ds}:{q}:{t}', retries=2) or {}
        except Exception: r = {}
        c = r.get('confidence')
        return job, (min(max(float(c), 0.0), 100.0) / 100 if isinstance(c, (int, float)) else None)
    with concurrent.futures.ThreadPoolExecutor(8) as pool: out = dict(pool.map(one, [(k[0], k[1], t) for k in keys for t in trials]))
    print(f'self-check: {len(out)} attempts, {sum(v is None for v in out.values())} without a number, ${llm.usage.cost_usd:.2f}', flush=True)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--attempts', default='runs-derived/probe-silent'); ap.add_argument('--trials', nargs=3, type=int, default=[1, 2, 3])
    ap.add_argument('--agreement', default='results/answer_agreement_runs-derived_probe-silent.json')
    ap.add_argument('--all-trials', nargs='*', type=int, default=[]); ap.add_argument('--agreement-all', default='')
    ap.add_argument('--name', default='dab'); ap.add_argument('--no-selfcheck', action='store_true')
    a = ap.parse_args()
    root = LIVE / a.attempts
    att = X.load(root)
    judged = json.loads((HERE / a.agreement).read_text())
    keys = sorted(k for k in att if all(t in att[k] for t in a.trials) and f'{k[0]}:{k[1]}' in judged)

    def share(table, k, names, name):
        g = [x for x in (table.get(f'{k[0]}:{k[1]}') or {}).get('groups') or [] if x]
        own = next((x for x in g if name in x), [name])
        return len([n for n in own if n in names]) / len(names)

    signals = defaultdict(dict)          # signal -> {(k, t): confidence}
    for k in keys:
        for name, t in zip('ABC', a.trials):
            signals['agreement, 3 attempts'][(k, t)] = share(judged, k, 'ABC', name)
        for name, t in zip('AB', a.trials[:2]):
            signals['agreement, 2 attempts'][(k, t)] = share(judged, k, 'AB', name)
        findings = lambda t: json.loads((root / k[0] / f'query{k[1]}' / f'trial{t}' / 'result.json').read_text()).get('findings') or []
        for t in a.trials: signals['rules (no finding in the session)'][(k, t)] = 0.0 if findings(t) else 1.0
    if a.all_trials and a.agreement_all:
        judged_all = json.loads((HERE / a.agreement_all).read_text()); names = 'ABCDEFGH'[:len(a.all_trials)]
        for k in keys:
            if all(t in att[k] for t in a.all_trials) and f'{k[0]}:{k[1]}' in judged_all:
                for name, t in zip(names, a.all_trials): signals[f'agreement, {len(names)} attempts'][(k, t)] = share(judged_all, k, names, name)
    if not a.no_selfcheck:
        dab = Path(os.environ.get('DAB_ROOT', Path.home() / 'DataAgentBench')).resolve()
        sc = self_check(keys, root, a.trials, dab)
        signals['self-check by the same model'] = {((ds, q), t): v for (ds, q, t), v in sc.items() if v is not None}
        both = {kt: signals['agreement, 3 attempts'][kt] + 0.001 * v for kt, v in signals['self-check by the same model'].items()}
        signals['agreement, ties broken by self-check'] = both

    out, md = {}, [f'# Telling right from wrong attempts without the ground truth: {a.name}', '',
                   f'{len(keys)} questions, attempts {a.trials} of {a.attempts}; pass rate {sum(att[k][t]["passed"] for k in keys for t in a.trials) / (3 * len(keys)):.3f}.', '',
                   '| Signal | attempts | AUROC | 95% interval | pass rate of the most confident 50% | 60% | 75% | 90% |', '|---|---|---|---|---|---|---|---|']
    for name, conf in signals.items():
        pairs = [(c, att[k][t]['passed']) for (k, t), c in conf.items()]
        by_q = defaultdict(list)
        for (k, t), c in conf.items(): by_q[k].append((c, att[k][t]['passed']))
        au = auroc(pairs); lo, hi = boot_auroc(by_q)
        sel = {c: selective(pairs, c) for c in (0.5, 0.6, 0.75, 0.9)}
        out[name] = {'n': len(pairs), 'auroc': au, 'ci': [lo, hi], 'selective': sel, 'base': sum(y for _, y in pairs) / len(pairs),
                     'curve': [[c / 20, selective(pairs, c / 20)] for c in range(4, 21)]}
        md.append(f'| {name} | {len(pairs)} | {au:.3f} | {lo:.3f} to {hi:.3f} | ' + ' | '.join(f'{sel[c]:.3f}' for c in (0.5, 0.6, 0.75, 0.9)) + ' |')
    (HERE / 'results' / f'alarm_{a.name}.json').write_text(json.dumps(out, indent=1))
    (HERE / 'results' / f'alarm_{a.name}.md').write_text('\n'.join(md) + '\n')
    print('\n'.join(md))


if __name__ == '__main__':
    main()
