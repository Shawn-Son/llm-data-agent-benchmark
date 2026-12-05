"""Adjudication variants on the questions whose three baseline attempts disagree (same 40 questions, 3 trials each).

    python experiments/exp_adj_variants.py NAME=runs-adj1/adjudicate NAME2=runs-adjhi/adjudicate ...

Per variant: mean pass rate on the questions it ran, the baseline's on the same questions, the pass@1 of the whole
pipeline over all 101 questions (attempt 1 where the attempts agree), per-trial spread, sign test against the
baseline, and cost per session. The question list is ~/dab-live/slurm/disagree40.txt (attempts judged to differ).
"""
from __future__ import annotations
import json, os, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
import failure_taxonomy as F
import exp_conditions as C

LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()


def main():
    base = F.load(F.MODELS['haiku']); bp = {k: sum(x['passed'] for x in v[:3]) / 3 for k, v in base.items()}
    dis = [(s.split(':')[0], int(s.split(':')[1])) for s in (Path.home() / 'dab-live' / 'slurm' / 'disagree40.txt').read_text().split()]
    rest = sum(base[k][0]['passed'] for k in base if k not in dis)
    print('| Variant | questions | sessions | on disagreeing questions | baseline there | whole pipeline (101 q) | per trial | up / down | sign p | $ per session |')
    print('|---|---|---|---|---|---|---|---|---|---|')
    for spec in sys.argv[1:]:
        name, path = spec.split('=')
        d, cost = C.load(LIVE / path)
        ks = [k for k in dis if k in d]
        if not ks: print(f'| {name} | 0 | | | | | | | | |'); continue
        m = sum(sum(d[k]) / len(d[k]) for k in ks) / len(ks); b = sum(bp[k] for k in ks) / len(ks)
        nt = min(len(d[k]) for k in ks)
        trials = [(sum(d[k][t] for k in ks) + (rest if len(ks) == len(dis) else 0)) / (101 if len(ks) == len(dis) else len(ks)) for t in range(nt)]
        up = sum(1 for k in ks if sum(d[k]) / len(d[k]) > bp[k] + .01); dn = sum(1 for k in ks if sum(d[k]) / len(d[k]) < bp[k] - .01)
        whole = f'{(m * len(ks) + rest) / 101:.3f}' if len(ks) == len(dis) else 'n/a'
        n = sum(len(v) for v in d.values())
        print(f"| {name} | {len(ks)} | {sum(len(d[k]) for k in ks)} | {m:.3f} | {b:.3f} | {whole} | {', '.join(f'{t:.3f}' for t in trials)} | {up} / {dn} | {C.sign_p(up, dn):.3f} | {cost / max(n, 1):.4f} |")


if __name__ == '__main__':
    main()
