"""python -m dabcheck.derived --out DIR --provider toolkit --model gpt-5.6-terra --budget USD [--dataset NAME ...]

Writes <out>/derived/<dataset>/{derived.sqlite, README.md, MANIFEST.json} and <out>/derived/summary_<tag>.json.
--budget caps the whole invocation; each dataset gets an even share of what is left when it starts
((budget - spent) / datasets left), so one dataset cannot starve the others. Default datasets: those of
docs/final30_questions.json (which include the pilot datasets cve and krama).
"""
from __future__ import annotations
import argparse, json, os, sys, traceback
from pathlib import Path

from ..dabdata import DABDataset
from .build import DIRNAME, build_dataset

PROJECT = Path(__file__).resolve().parents[2]


def default_datasets():
    v = json.loads((PROJECT / 'docs' / 'final30_questions.json').read_text())
    qs = v['questions'] if isinstance(v, dict) else v
    return sorted({q['dataset'] for q in qs})


def main(argv=None):
    p = argparse.ArgumentParser(prog='python -m dabcheck.derived')
    p.add_argument('--out', required=True, help='parent folder; outputs go to <out>/derived/<dataset>/')
    p.add_argument('--dab-root', default=os.environ.get('DAB_ROOT', '/home/minhyeok/dab-reproduction'))
    p.add_argument('--provider', choices=['toolkit', 'anthropic'], default='toolkit')
    p.add_argument('--model', default='gpt-5.6-terra')
    p.add_argument('--budget', type=float, required=True, help='USD cap (nominal for the toolkit) for this invocation')
    p.add_argument('--dataset', action='append', help='limit to these datasets (repeatable)')
    p.add_argument('--sample', type=int, default=2000)
    p.add_argument('--seed', type=int, default=0)
    p.add_argument('--max-candidates', type=int, default=12)
    p.add_argument('--rounds', type=int, default=3)
    p.add_argument('--workers', type=int, default=8, help='concurrent judge calls')
    a = p.parse_args(argv)
    from .. import llm as llm_mod
    if a.provider == 'toolkit':
        llm = llm_mod.ToolkitLLM(model=a.model, cheap_model=a.model, allowed_models={a.model}, budget_usd=a.budget)
    else:
        llm = llm_mod.LLM(model=a.model, cheap_model=a.model, allowed_models={a.model}, budget_usd=a.budget)
    names = a.dataset or default_datasets()
    root = Path(a.out) / DIRNAME; root.mkdir(parents=True, exist_ok=True)
    summary = {'model': a.model, 'provider': a.provider, 'budget_usd': a.budget, 'datasets': {}}
    tag = names[0] if len(names) == 1 else 'all'
    for i, name in enumerate(names):
        share = max(0.0, a.budget - llm.usage.cost_usd) / (len(names) - i)
        llm.budget_usd = a.budget
        try:
            info = build_dataset(DABDataset(a.dab_root, name), root / name, llm, share, sample=a.sample, seed=a.seed,
                                 max_candidates=a.max_candidates, rounds=a.rounds, workers=a.workers)
        except Exception as e:
            info = {'dataset': name, 'status': 'failed', 'error': f'{type(e).__name__}: {e}'[:500], 'trace': traceback.format_exc()[-1500:]}
        info['budget_share_usd'] = round(share, 4)
        summary['datasets'][name] = info
        summary['usage'] = llm.usage.as_dict()
        (root / f'summary_{tag}.json').write_text(json.dumps(summary, indent=2, default=str) + '\n')
        print('DATASET', name, json.dumps({k: info.get(k) for k in ('candidates', 'accepted', 'cost_usd', 'error')}), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
