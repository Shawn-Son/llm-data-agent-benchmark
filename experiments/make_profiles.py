"""Data profiles (dabcheck.profile) for the `profile` and `all` conditions of experiments/live_probe.py.

    python experiments/make_profiles.py PANCANCER_ATLAS googlelocal ...     # -> ~/dab-live/profiles/<ds>.md

Joins come from experiments/exp_heldout_keys.py (results/heldout_keys/<ds>.json) when it has run.
"""
from __future__ import annotations
import json, os, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dabcheck.profile import profile_text

DAB = Path(os.environ.get('DAB_ROOT', Path.home() / 'DataAgentBench')).resolve()
OUT = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve() / 'profiles'

if __name__ == '__main__':
    OUT.mkdir(parents=True, exist_ok=True)
    for name in sys.argv[1:]:
        t0 = time.time()
        f = HERE / 'results' / 'heldout_keys' / f'{name}.json'
        joins = json.loads(f.read_text()).get('joins', []) if f.exists() else []
        text = profile_text(name, DAB, joins)
        (OUT / f'{name}.md').write_text(text)
        print(f'{name}: {len(text)} characters, {time.time() - t0:.0f}s', flush=True)
