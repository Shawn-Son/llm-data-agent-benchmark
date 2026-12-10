"""Replay recorded live sessions through the current checker, offline: which warnings would the current version send?

    python experiments/replay_live_steps.py --tag derived [--workers 8]

Reads every session of runs-<tag>/<condition>/<dataset>/query<N>/trial<k>/stepcheck/{card.json,steps.jsonl} (the steps
the hooks recorded: tool, input, output), runs them through `Monitor` with the probes and fork notices on (what the
`probe` condition sends), and writes results/replay_<tag>.{json,md}: per question, the warnings by kind, and whether the
session passed. Nothing is sent to an agent and no API is called.
"""
from __future__ import annotations
import argparse, json, os, sys, time
from collections import Counter, defaultdict
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dabcheck.dabdata import DABDataset
from dabcheck.stepcheck.card import normalize_card
from dabcheck.stepcheck.check import Monitor
from dabcheck.stepcheck.probe import ProbeEngine
from dabcheck.stepcheck.trace import Step, blocks_from_tool

DAB = Path(os.environ.get('DAB_ROOT', Path.home() / 'DataAgentBench')).resolve()
LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()
MUTE = tuple(k for k in os.environ.get('DABCHECK_MUTE', '').split(',') if k)
DEFER = os.environ.get('DABCHECK_DEFER_FORKS') == '1'
SUFFIX = '_defer' if DEFER else ''      # M2: forks checked against the session's final answer


def replay_question(job):
    ds, q, folders = job
    out = []
    engine = ProbeEngine(DABDataset(DAB, ds), timeout=20)
    for f in folders:
        sc = f / 'stepcheck'
        try: card = normalize_card(json.loads((sc / 'card.json').read_text()))
        except (OSError, ValueError): continue
        steps = [json.loads(l) for l in (sc / 'steps.jsonl').read_text().splitlines() if l.strip()] if (sc / 'steps.jsonl').exists() else []
        mon = Monitor(card, probes=engine, fork_notices=not DEFER, mute=MUTE, defer_forks=DEFER)
        sent = []
        for i, s in enumerate(steps, 1):
            try: sent += mon.observe(Step(i, s['tool'], blocks_from_tool(s['tool'], s.get('input') or {}), s.get('output') or ''))
            except Exception as e: sent += []; out.append({'error': f'{type(e).__name__}: {e}'[:200]})
        try: answer = (f / 'answer.txt').read_text()
        except OSError: answer = ''
        sent += mon.finish(len(steps) + 1, answer=answer)
        passed = None
        try: passed = bool(json.loads((f / 'result.json').read_text()).get('passed'))
        except (OSError, ValueError): pass
        out.append({'dataset': ds, 'query': q, 'condition': f.parts[-4], 'trial': f.name, 'passed': passed,
                    'warnings': [{'key': w.key, 'kind': w.kind, 'field': w.field, 'step': w.step, 'text': w.message()[:400]} for w in sent],
                    'probes': Counter(p['probe'] for p in mon.probe_log)})
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--tag', default='derived'); ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--conditions', nargs='*', default=['probe-silent', 'derived'])
    args = ap.parse_args()
    root = LIVE / f'runs-{args.tag}'
    jobs = defaultdict(list)
    for c in args.conditions:
        for f in sorted(root.glob(f'{c}/*/query*/trial*')): jobs[(f.parts[-3], f.parts[-2][5:])].append(f)
    t0 = time.time()
    with Pool(args.workers) as pool:
        rows = [r for part in pool.imap_unordered(replay_question, [(d, q, fs) for (d, q), fs in sorted(jobs.items())]) for r in part]
    sessions = [r for r in rows if 'dataset' in r]
    (HERE / 'results' / f'replay_{args.tag}{SUFFIX}.json').write_text(json.dumps(rows, indent=1, default=str))
    by_q = defaultdict(lambda: {'n': 0, 'passed': 0, 'kinds': Counter()})
    for r in sessions:
        b = by_q[(r['dataset'], int(r['query']))]; b['n'] += 1; b['passed'] += bool(r['passed'])
        for w in r['warnings']: b['kinds'][w['key'].split(':')[0]] += 1
    allk = Counter(w['key'].split(':')[0] for r in sessions for w in r['warnings'])
    md = [f'# Offline replay of runs-{args.tag} through the current checker', '',
          f'{len(sessions)} sessions; warnings the `probe` condition would send, by kind: {dict(allk.most_common())}.',
          f'Errors: {sum(1 for r in rows if "error" in r)}. {time.time() - t0:.0f}s.', '',
          '| Question | passed | warnings by kind (over all its sessions) |', '|---|---|---|']
    for (d, q), b in sorted(by_q.items()):
        md.append(f"| {d} q{q} | {b['passed']} / {b['n']} | {', '.join(f'{k} {n}' for k, n in b['kinds'].most_common()) or '-'} |")
    (HERE / 'results' / f'replay_{args.tag}{SUFFIX}.md').write_text('\n'.join(md) + '\n')
    print(f'{len(sessions)} sessions, {dict(allk.most_common())}, {time.time() - t0:.0f}s')


if __name__ == '__main__':
    main()
