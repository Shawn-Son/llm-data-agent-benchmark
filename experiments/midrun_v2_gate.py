"""Offline gate for checker v2 (design 2026-12-02, Sec. 6). Prints counts only.

Reads replay2 output, takes each run's grade from its folder (grading_round1.json when a second round ran, else
grading.json) and compares runs with and without a would-warn. The v1 numbers come from the midrun_checks.jsonl
recorded in the same run folders (round 1).

    python experiments/midrun_v2_gate.py --replay OUT.jsonl [OUT2.jsonl ...] --split docs/midrun_split.json \
        [--labels M] [--cases]

--cases prints the role and would-warn of the labelled dev tuning steps (dev runs only).
"""
import argparse, collections, json, os
from pathlib import Path

SHOULD = [('M', 'stockmarket', 4, 8), ('M', 'imdb', 3, 6)]
SHOULD_NOT = [('M', 'PATENTS', 2, 5), ('M', 'PATENTS', 2, 10), ('M', 'PATENTS', 2, 11), ('M', 'GITHUB_REPOS', 1, 9),
              ('M', 'googlelocal', 4, 4), ('M', 'imdb', 3, 3)]
SHOULD_RUN = [('B', 'imdb', 7)]          # some step of this run should warn (the pseudonym filter is never applied)


def grade(run):
    for name in ('grading_round1.json', 'grading.json'):
        p = Path(run) / name
        if p.exists():
            try: return bool(json.loads(p.read_text()).get('passed'))
            except ValueError: return None
    return None


def v1_warned(run):
    p = Path(run) / 'midrun_checks.jsonl'
    if not p.exists(): return None
    for line in p.read_text(errors='replace').splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        if e.get('would_warn') and e.get('round', 1) == 1: return True
    return False


def pct(a, b): return f'{a}/{b} ({100 * a / b:.0f}%)' if b else '0/0'


def table(name, runs):
    """runs: list of (right, warned)."""
    rw = sum(1 for r, w in runs if r and w); r_ = sum(1 for r, w in runs if r)
    ww = sum(1 for r, w in runs if not r and w); w_ = sum(1 for r, w in runs if not r)
    warned = rw + ww; unwarned = len(runs) - warned
    d = (100 * ww / warned if warned else 0) - (100 * (w_ - ww) / unwarned if unwarned else 0)
    print(f'  {name}: runs {len(runs)} | right runs warned {pct(rw, r_)} | wrong runs warned {pct(ww, w_)} | '
          f'wrong rate warned {pct(ww, warned)} vs unwarned {pct(w_ - ww, unwarned)} | difference {d:+.0f} points')
    return dict(right_warned_share=rw / r_ if r_ else None, diff_points=d, wrong_warned=ww)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--replay', nargs='+', required=True)
    ap.add_argument('--split', required=True)
    ap.add_argument('--labels', default=None, help='comma list of run labels to include in the tables (default: all but M and G)')
    ap.add_argument('--cases', action='store_true')
    a = ap.parse_args()
    split = json.load(open(a.split)); dev = set(split['dev'])
    rows = [json.loads(l) for f in a.replay for l in open(f) if l.strip()]
    runs = collections.defaultdict(list)
    for r in rows: runs[(r['label'], r['dataset'], r['query'], r['run'])].append(r)
    labels = set(a.labels.split(',')) if a.labels else {k[0] for k in runs} - {'M', 'G'}
    print('labels in the tables:', sorted(labels))
    stats = collections.Counter(); roles = collections.Counter()
    for rs in runs.values():
        for r in rs:
            if 'role' in r:
                stats['steps_checked'] += 1; roles[r['role']] += 1
                stats['errors'] += bool(r.get('error')); stats['cost_milli'] += int(1000 * (r.get('cost_usd') or 0))
                stats['would_warn_steps'] += bool(r.get('would_warn')); stats['delivered_steps'] += bool(r.get('delivered'))
    print('steps checked', stats['steps_checked'], '| roles', dict(roles), '| errors', stats['errors'],
          '| would-warn steps', stats['would_warn_steps'], '| delivered messages', stats['delivered_steps'], f'| cost ${stats["cost_milli"] / 1000:.2f}')
    out = {}
    for part, pick in (('dev', lambda d: d in dev), ('held-out', lambda d: d not in dev)):
        v1, v2, v2d = [], [], []
        for (label, ds, q, run), rs in runs.items():
            if label not in labels or not pick(ds): continue
            g = grade(run)
            if g is None: continue
            v2.append((g, any(r.get('would_warn') for r in rs)))
            w1 = v1_warned(run)
            if w1 is not None: v1.append((g, w1))
        print(part)
        if v1: table('v1 (recorded)', v1)
        if v2: out[part] = table('v2 (replay)  ', v2)
    if 'held-out' in out:
        o = out['held-out']
        ok = [o['right_warned_share'] is not None and o['right_warned_share'] <= 0.40, o['diff_points'] >= 15, o['wrong_warned'] >= 10]
        print(f'GATE on held-out: right runs warned <= 40%: {ok[0]} | difference >= 15 points: {ok[1]} | '
              f'wrong runs warned >= 10: {ok[2]} | PASS: {all(ok)}')
    if a.cases:
        by = {(k[0], k[1], k[2]): rs for k, rs in runs.items() if k[1] in dev}
        def step(label, ds, q, n): return next((r for r in by.get((label, ds, q), []) if r['step'] == n), None)
        for name, cases, want in (('should warn', SHOULD, True), ('should not warn', SHOULD_NOT, False)):
            for c in cases:
                r = step(*c)
                got = None if r is None else bool(r.get('would_warn'))
                print(f'  {name}: {c} -> role {r.get("role") if r else None}, would_warn {got}, {"OK" if got == want else "MISS"}')
        for label, ds, q in SHOULD_RUN:
            rs = by.get((label, ds, q), [])
            hit = [(r['step'], [v['field'] for v in r.get('verdicts', []) if v['verdict'] == 'mismatch']) for r in rs if r.get('would_warn')]
            print(f'  should warn somewhere: {(label, ds, q)} -> {hit or "no would-warn"}')


if __name__ == '__main__':
    main()
