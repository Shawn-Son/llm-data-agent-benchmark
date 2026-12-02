"""New profile rules (name variants, stale documents) over every dataset: which columns get a line (offline, no API).

    python experiments/profile_rules_check.py > experiments/results/profile_rules_check.txt
"""
import sys, time, re
sys.path.insert(0, '/home/fsyang/llm-data-agent-benchmark')
from pathlib import Path
from dabcheck.profile import profile_text
root = Path('/home/fsyang/DataAgentBench')
for d in sorted(p.name[6:] for p in root.glob('query_*') if p.is_dir()):
    t0 = time.time()
    try: text = profile_text(d, root)
    except Exception as e: print(f'== {d}: ERROR {type(e).__name__}: {e}'[:300], flush=True); continue
    hits = [l for l in text.splitlines() if 'may name one thing' in l or 'report as past' in l]
    print(f'== {d} ({time.time() - t0:.0f}s): {len(hits)} lines', flush=True)
    for l in hits: print('   ', l[:900], flush=True)
