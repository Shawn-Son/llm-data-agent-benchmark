"""Decoders written by an LLM from labelled pairs, counterexample-guided (dabcheck.propose.propose_decoder), against the
program search (dabcheck.keysearch.learn) on the same splits.

    python experiments/exp_propose_decoders.py [--only cve synthetic] [--models claude-opus-5-5 claude-haiku-5-5]

cve: the (noisy key, CVE) pairs keysearch.mine_examples finds in the KEV rows, shuffled and split 70/30 exactly as in
exp_cve_keysearch.py (whose program search scored 390 right of 456 held-out pairs). synthetic: the encodings of
tests/test_keysearch.py, 25 training and 15 test pairs per encoding, all encodings mixed in one problem.
Writes results/propose_decoders.{json,md}.
"""
from __future__ import annotations
import argparse, json, random, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE.parent / 'tests')); sys.path.insert(0, str(HERE))
from dabcheck import keysearch as ks
from dabcheck import propose as pr
from dabcheck.llm import LLM


def cve_split():
    import exp_cve_keysearch as ec
    kev = ec.kev_db()
    cols = [r[1] for r in kev.execute('PRAGMA table_info(kev_entries)')]
    rows = [(r[0], [str(x) for x in r[1:] if x is not None]) for r in kev.execute('SELECT ' + ', '.join(f'"{c}"' for c in cols) + ' FROM kev_entries')]
    pairs, _ = ks.mine_examples(rows)
    random.Random(0).shuffle(pairs)
    cut = int(0.7 * len(pairs)); return pairs[:cut], pairs[cut:]


def synthetic_split():
    import test_keysearch as tk
    rng = random.Random(7)
    train = [(tk._key(rng, f, c), c) for f in tk.FAMILIES for c in tk._cves(rng, 25)]
    test = [(tk._key(rng, f, c), c) for f in tk.FAMILIES for c in tk._cves(rng, 15)]
    return train, test


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--only', nargs='*', default=['synthetic', 'cve'])
    ap.add_argument('--models', nargs='*', default=['claude-opus-5-5', 'claude-haiku-5-5'])
    ap.add_argument('--rounds', type=int, default=4)
    ap.add_argument('--budget', type=float, default=10.0)
    ap.add_argument('--dsl', action='store_true', help='also run the program search on the synthetic split (the cve one is in cve_keysearch.json)')
    args = ap.parse_args()
    t0 = time.time(); log = lambda m: print(f'[{time.time() - t0:7.1f}s] {m}', flush=True)
    llm = LLM(model=args.models[0], cheap_model=args.models[-1], budget_usd=args.budget)
    out = []
    for name in args.only:
        train, test = (cve_split if name == 'cve' else synthetic_split)()
        row = {'problem': name, 'train': len(train), 'test': len(test)}
        if name == 'cve':
            try: row['dsl_test'] = json.loads((HERE / 'results' / 'cve_keysearch.json').read_text()).get('heldout')
            except (OSError, ValueError): pass
        elif args.dsl:
            dec = ks.learn(train, min_support=3); right = sum(1 for k, c in test if dec.decode(k) == {c})
            wrong = sum(1 for k, c in test if dec.decode(k) and dec.decode(k) != {c})
            row['dsl_test'] = {'right': right, 'wrong': wrong, 'n': len(test)}
        log(f'{name}: {len(train)} train / {len(test)} test pairs; program search {row.get("dsl_test")}')
        for m in args.models:
            res = pr.propose_decoder(llm, train, test, model=m, rounds=args.rounds, log=log)
            row[m] = res; row.setdefault('fallbacks', []).extend(x for x in llm.fallbacks if x not in row.get('fallbacks', []))
            b = res['best']
            log(f"  {m}: test {b['test'] if b else None}")
        out.append(row)
        (HERE / 'results' / 'propose_decoders.json').write_text(json.dumps(out, indent=1, default=str))
    md = ['# Decoders written by an LLM from labelled pairs (counterexample-guided)', '', f'`experiments/exp_propose_decoders.py`; LLM spend ${llm.usage.cost_usd:.2f}; requests a safety classifier declined and a fallback model served: {len(llm.fallbacks)}.', '',
          '| Problem | train / test pairs | program search (test right / wrong) | ' + ' | '.join(f'{m} (test right / wrong / none; rounds)' for m in args.models) + ' |',
          '|---|---|---|' + '---|' * len(args.models)]
    for r in out:
        d = r.get('dsl_test') or {}
        cells = [r['problem'], f"{r['train']} / {r['test']}", f"{d.get('right', '-')} / {d.get('wrong', '-')}"]
        for m in args.models:
            b = r[m]['best']
            cells.append(f"{b['test']['right']} / {b['test']['wrong']} / {b['test']['none']}; {len(r[m]['rounds'])}" if b else 'none')
        md.append('| ' + ' | '.join(cells) + ' |')
    (HERE / 'results' / 'propose_decoders.md').write_text('\n'.join(md) + '\n')
    log(f'spend ${llm.usage.cost_usd:.2f}; requests served by a fallback model: {llm.fallbacks}')


if __name__ == '__main__':
    main()
