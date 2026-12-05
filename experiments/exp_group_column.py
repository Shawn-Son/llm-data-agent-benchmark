"""The group_column fork (dabcheck.stepcheck.probe.ProbeEngine.group_columns) on every recorded baseline answer, offline.

    python experiments/exp_group_column.py [--workers 8]

For each session of runs-derived/probe-silent (Haiku) and runs-sonnet/probe-silent (Sonnet): does the probe fire on the
final answer (with the question's wording), and did the session pass? Every table of the dataset is searched (the live monitor searches only the
tables the session read), so this over-counts firings. A firing on a passing session is a notice the agent did not
need; on a failing one it is a candidate fix, which only a live run can confirm. No API is called.
Writes results/group_column.{json,md}.
"""
from __future__ import annotations
import argparse, json, os, sys, time
from collections import defaultdict
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dabcheck.dabdata import DABDataset
from dabcheck.stepcheck.probe import ProbeEngine

DAB = Path(os.environ.get('DAB_ROOT', Path.home() / 'DataAgentBench')).resolve()
LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()
RUNS = {'haiku': LIVE / 'runs-derived' / 'probe-silent', 'sonnet': LIVE / 'runs-sonnet' / 'probe-silent'}


def one_dataset(ds: str):
    engine = ProbeEngine(DABDataset(DAB, ds), timeout=60)
    out = []
    for model, root in RUNS.items():
        for f in sorted((root / ds).glob('query*/trial*')):
            try: answer = (f / 'answer.txt').read_text()
            except OSError: continue
            try: passed = bool(json.loads((f / 'result.json').read_text()).get('passed'))
            except (OSError, ValueError): passed = None
            t0 = time.time()
            question = json.loads((DAB / f'query_{ds}' / f.parent.name / 'query.json').read_text())
            try: fired = engine.group_columns(answer, [], question=question)
            except Exception as e: fired = [{'error': f'{type(e).__name__}: {e}'[:200]}]
            out.append({'model': model, 'dataset': ds, 'query': int(f.parent.name[5:]), 'trial': f.name, 'passed': passed,
                        'fired': fired, 'seconds': round(time.time() - t0, 1)})
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--workers', type=int, default=8)
    args = ap.parse_args()
    sets = sorted({p.name for root in RUNS.values() for p in root.iterdir() if p.is_dir()})
    with Pool(args.workers) as pool: rows = [r for part in pool.imap_unordered(one_dataset, sets) for r in part]
    (HERE / 'results' / 'group_column.json').write_text(json.dumps(rows, indent=1, default=str))
    by = defaultdict(lambda: {'n': 0, 'passed': 0, 'fired': 0, 'fired_passed': 0, 'what': set()})
    for r in rows:
        b = by[(r['dataset'], r['query'])]; f = [x for x in r['fired'] if 'probe' in x]
        b['n'] += 1; b['passed'] += bool(r['passed']); b['fired'] += bool(f); b['fired_passed'] += bool(f and r['passed'])
        b['what'] |= {f"{x['column']} -> {x['other']}" for x in f}
    n_f = sum(1 for r in rows if any('probe' in x for x in r['fired']))
    n_fp = sum(1 for r in rows if r['passed'] and any('probe' in x for x in r['fired']))
    md = ['# group_column fork on the recorded baseline answers (offline)', '',
          f"{len(rows)} sessions ({', '.join(RUNS)}); fired on {n_f}, of which {n_fp} passed. Errors: "
          f"{sum(1 for r in rows if any('error' in x for x in r['fired']))}.", '',
          '| Question | sessions passed | fired (on passed) | columns |', '|---|---|---|---|']
    md += [f"| {d} q{q} | {b['passed']} / {b['n']} | {b['fired']} ({b['fired_passed']}) | {'; '.join(sorted(b['what']))} |"
           for (d, q), b in sorted(by.items()) if b['fired']]
    (HERE / 'results' / 'group_column.md').write_text('\n'.join(md) + '\n')
    print('\n'.join(md[:4]))


if __name__ == '__main__':
    main()
