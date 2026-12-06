"""Generic derived tables (dabcheck.derive) for the `derived` condition of experiments/live_probe.py.

    python experiments/derive_generic.py PANCANCER_ATLAS bookreview ...      # -> ~/dab-live/derived-generic/<ds>/
    python experiments/derive_generic.py --all

The joins come from experiments/exp_heldout_keys.py (results/heldout_keys/<ds>.json; run it first). Unlike
experiments/derive_tables.py, nothing here is written for a particular dataset.
"""
from __future__ import annotations
import argparse, json, os, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dabcheck import derive as dv
from dabcheck.dabdata import DABDataset
from dabcheck.stepcheck.probe import Executor

DAB = Path(os.environ.get('DAB_ROOT', Path.home() / 'DataAgentBench'))
OUT = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')) / 'derived-generic'


def column_values(ds_name: str):
    ds = DABDataset(DAB, ds_name); ex = Executor(ds, timeout=300)
    def values(ref: str):
        table, col = ref.rsplit('.', 1)
        alias, _ = ex.catalog.tables[table.lower()]; real = ex.catalog.real[table.lower()]
        if ds.kind(alias) == 'mongo':
            return list({str(d[col]) for d in ds.documents(alias, real) if d.get(col) is not None})
        return [r[0] for r in ex.run(alias, f'SELECT DISTINCT "{col}" FROM "{real}" WHERE "{col}" IS NOT NULL', dv.MAX_DISTINCT) if r[0] is not None]
    return values


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('datasets', nargs='*'); ap.add_argument('--all', action='store_true')
    args = ap.parse_args()
    names = args.datasets or sorted(p.name[6:] for p in DAB.glob('query_*') if p.is_dir())
    t0 = time.time(); log = lambda m: print(f'[{time.time() - t0:7.1f}s] {m}', flush=True)
    for name in names:
        f = Path(os.environ.get('DAB_KEYS_DIR') or HERE / 'results' / 'heldout_keys') / f'{name}.json'
        joins = json.loads(f.read_text()).get('joins', []) if f.exists() else []
        log(f'{name}: {len(joins)} joins from the key search')
        try:
            tables, readme, rep = dv.derive(name, DAB, joins, column_values(name), log)
        except Exception as e:
            log(f'{name}: failed: {type(e).__name__}: {str(e)[:200]}'); continue
        if not tables: log(f'{name}: nothing derived'); continue
        dv.write(tables, readme, OUT / name)
        log(f'{name}: {len(tables)} tables -> {OUT / name}')


if __name__ == '__main__':
    main()
