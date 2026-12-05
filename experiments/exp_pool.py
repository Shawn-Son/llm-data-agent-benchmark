"""Policies pooled over several benchmarks: the per-question scores of experiments/exp_final.py, put together.

    python experiments/exp_pool.py dab=results/final_dab_t123.json krama=results/final_krama_t123.json --policies 'vote over 3' 'adjudication (high)' 'early stopping (high)'

Per policy: pass@1 over all questions, the paired difference from one attempt with a 95% bootstrap interval over
questions (resampled within each benchmark), questions up / down and the sign test.
"""
from __future__ import annotations
import argparse, json, random, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from exp_final import sign_p


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('files', nargs='+'); ap.add_argument('--policies', nargs='+', required=True); ap.add_argument('--boot', type=int, default=10000)
    a = ap.parse_args()
    sets = {n: json.loads((HERE / f).read_text())['rows'] for n, f in (s.split('=') for s in a.files)}
    print(f"| Policy | questions ({', '.join(f'{n} {len(r)}' for n, r in sets.items())}) | pass@1 | one attempt | difference | 95% interval | up / down | sign test p |")
    print('|---|---|---|---|---|---|---|---|')
    for pol in a.policies:
        per = {n: [(r[pol], r['one attempt']) for r in rows.values() if pol in r] for n, rows in sets.items()}
        allv = [x for v in per.values() for x in v]
        d = [x - y for x, y in allv]
        rnd, means = random.Random(0), []
        for _ in range(a.boot):
            tot = 0.0
            for v in per.values():
                for _ in v:
                    x, y = v[rnd.randrange(len(v))]; tot += x - y
            means.append(tot / len(allv))
        means.sort()
        up, down = sum(x > 0.01 for x in d), sum(x < -0.01 for x in d)
        print(f"| {pol} | {len(allv)} | {sum(x for x, _ in allv) / len(allv):.3f} | {sum(y for _, y in allv) / len(allv):.3f} | {sum(d) / len(d):+.3f} | "
              f"{means[int(0.025 * a.boot)]:+.3f} to {means[int(0.975 * a.boot) - 1]:+.3f} | {up} / {down} | {sign_p(up, down):.3f} |")


if __name__ == '__main__':
    main()
