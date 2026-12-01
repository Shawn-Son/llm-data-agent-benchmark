"""Dev / held-out split of the datasets (spec Sec. 7.1).

Rule: shuffle the sorted dataset list with seed s (random.Random(s)); the first half (rounded down) is dev, the rest is
held-out. The seed is the first s >= 0 where each half holds >= min_targets target questions: cohort/temporal questions
(review category of Haiku both-runs-wrong questions) that were never right or mixed over the five November runs
(five-run pass count < 5).

    python -m dabcheck.midrun.split --out docs/midrun_split.json

Inputs are committed results only: per-question pass counts over baseline trials 1-2 and the fdj / docetl / sqlverify
runs (as in experiments/stats_methods.py) and results/failure-review/both_runs_wrong.csv (haiku rows).
"""
from __future__ import annotations
import argparse, csv, hashlib, json, random
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
RES = PROJECT / 'results'
TARGET_CATEGORIES = ('Cohort and aggregation', 'Temporal state and status')
FIVE_RUNS = {'baseline_t1': 'haiku-claude-104x3/trial1/runs.csv', 'baseline_t2': 'haiku-claude-104x3/trial2/runs.csv',
             'fdj': 'haiku-claude-fdj-104x3/trial1/method_runs.csv', 'docetl': 'haiku-claude-docetl-104x3/trial1/method_runs.csv',
             'sqlverify': 'haiku-claude-sqlverify-104x3/trial1/method_runs.csv'}
REVIEW = 'failure-review/both_runs_wrong.csv'


def halves(datasets, seed):
    """(dev, heldout) for one seed; held-out gets the larger half when the count is odd."""
    ds = sorted(set(datasets))
    random.Random(seed).shuffle(ds)
    n = len(ds) // 2
    return sorted(ds[:n]), sorted(ds[n:])


def targets(history, categories):
    return sorted(k for k, c in categories.items() if c in TARGET_CATEGORIES and history.get(k, 0) < 5)


def make_split(history: dict, categories: dict, datasets: list, min_targets: int = 3, max_seed: int = 100_000) -> dict:
    tg = targets(history, categories)
    for seed in range(max_seed + 1):
        dev, held = halves(datasets, seed)
        td = [k for k in tg if k[0] in dev]; th = [k for k in tg if k[0] in held]
        if len(td) >= min_targets and len(th) >= min_targets:
            fmt = lambda ks: [f'{d} q{q}' for d, q in ks]
            return {'seed': seed, 'dev': dev, 'heldout': held, 'targets': {'dev': fmt(td), 'heldout': fmt(th)}}
    raise ValueError(f'no seed <= {max_seed} gives each half >= {min_targets} target questions ({len(tg)} in total)')


def load_history(res: Path = RES) -> dict:
    """Five-run pass counts per (dataset, query) from the committed November results."""
    counts = {}
    for rel in FIVE_RUNS.values():
        for r in csv.DictReader((res / rel).open()):
            k = (r['dataset'], int(r['query']))
            counts[k] = counts.get(k, 0) + (r['passed'] == 'True')
    return counts


def load_categories(res: Path = RES, model: str = 'haiku') -> dict:
    return {(r['dataset'], int(r['query'].replace('query', ''))): r['primary']
            for r in csv.DictReader((res / REVIEW).open()) if r['model'] == model}


def build(res: Path = RES) -> dict:
    history = load_history(res)
    split = make_split(history, load_categories(res), sorted({d for d, _ in history}))
    split['rule'] = ('first seed >= 0 where random.Random(seed).shuffle(sorted datasets) gives dev = first half (rounded '
                     'down) and held-out = the rest, each with >= 3 cohort/temporal Haiku both-runs-wrong questions '
                     'that are right in fewer than 5 of the 5 November runs')
    split['inputs'] = {rel: hashlib.sha256((res / rel).read_bytes()).hexdigest() for rel in [*FIVE_RUNS.values(), REVIEW]}
    return split


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--out', required=True, help='where to write the split JSON (e.g. docs/midrun_split.json)')
    ap.add_argument('--results', default=str(RES))
    a = ap.parse_args(argv)
    split = build(Path(a.results))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(split, indent=1) + '\n')
    print(json.dumps({k: split[k] for k in ('seed', 'dev', 'heldout', 'targets')}, indent=1))


if __name__ == '__main__':
    main()
