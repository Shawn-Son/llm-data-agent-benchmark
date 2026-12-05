"""Shared notes: what earlier sessions learned about a dataset's data, for sessions on its other questions.

    python experiments/make_notes.py [--datasets civic_unstructured ...] [--sources haiku sonnet] [--workers 8]

1. Each recorded baseline session (question, steps, answer; never its grade) is read by EXTRACT_MODEL, which lists the
   facts about the DATA that the session established: how keys, names, dates and numbers are written, which column
   holds what, which records are odd. Facts about the question's own result are left out.
2. Per dataset, MERGE_MODEL merges the facts into one list; each merged fact keeps the questions whose sessions support it.
3. Per question, the notes are the merged facts supported by a session of ANOTHER question of the dataset (leave one
   question out), most-supported first. They go to ~/dab-live/notes/<dataset>/q<N>.md, for the `notes` condition of
   experiments/live_probe.py.
No ground truth and no grade is read anywhere here.
"""
from __future__ import annotations
import argparse, concurrent.futures, json, os, re, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
from dabcheck.llm import LLM

LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()
DAB = Path(os.environ.get('DAB_ROOT', Path.home() / 'DataAgentBench')).resolve()
SOURCES = {'haiku': LIVE / 'runs-derived' / 'probe-silent', 'sonnet': LIVE / 'runs-sonnet' / 'probe-silent'}
OUT = LIVE / 'notes'
EXTRACT_MODEL, MERGE_MODEL = 'claude-haiku-5-5', 'claude-sonnet-5-5'

EXTRACT = '''Below is one session of a data agent: the question it was asked, the steps it ran with their outputs, and its answer.
List what this session ESTABLISHED ABOUT THE DATA that would matter to someone answering a DIFFERENT question on the same databases.
Keep a fact only if the session's own outputs show it. Good facts: how a key, name, date or amount is written and how to read it; two spellings of one thing; a column that does not hold what its name says; records that are duplicated, misdated or placeholders; which join works and which silently drops rows; a rule the session verified.
Leave out: the answer to this question, counts or totals that only this question needs, plans, and anything the session only guessed.
Reply with JSON only: {"facts": [{"fact": "one or two sentences, concrete, naming the table and column", "evidence": "the output that shows it, short"}]} with at most 8 facts; an empty list if the session established nothing reusable.'''

MERGE = '''Below are facts about one dataset, each established by an agent session on some question (the question numbers are given). Different sessions repeat, overlap and sometimes contradict each other.
Merge them into one list for a newcomer to these databases:
- one entry per distinct fact; merge duplicates and near-duplicates, and union their question numbers;
- keep each entry concrete (table, column, how the values look, what to do about it) and keep the best piece of evidence;
- where sessions contradict each other, keep one entry that says so and gives both views;
- drop entries that state the result of one question (a total, a count, a ranked name) and nothing reusable.
Reply with JSON only: {"facts": [{"fact": "...", "evidence": "...", "questions": [1, 4], "sessions": 3}]} where sessions is how many input facts were merged into the entry.'''


def digest(folder: Path, per_step: int = 1400, total: int = 24000) -> str:
    steps, used = [], 0
    sj = folder / 'stepcheck' / 'steps.jsonl'
    for i, line in enumerate(sj.read_text(errors='replace').splitlines() if sj.exists() else [], 1):
        try: st = json.loads(line)
        except ValueError: continue
        inp = st.get('input') or {}
        piece = f"[step {i}] {str(inp.get('command') or inp.get('content') or inp.get('new_string') or '')[:per_step]}\n-> {str(st.get('output') or '')[:per_step]}"
        if used + len(piece) > total: steps.append('[later steps left out]'); break
        steps.append(piece); used += len(piece)
    return '\n'.join(steps)


def question(ds: str, q: int) -> str:
    v = json.loads((DAB / f'query_{ds}' / f'query{q}' / 'query.json').read_text())
    return (v if isinstance(v, str) else v['query']).strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--datasets', nargs='*', default=[]); ap.add_argument('--sources', nargs='*', default=list(SOURCES))
    ap.add_argument('--workers', type=int, default=8); ap.add_argument('--budget', type=float, default=6.0)
    a = ap.parse_args()
    key = next(l.split('=', 1)[1].strip() for l in (HERE.parent / '.env').read_text().splitlines() if l.startswith('ANTHROPIC_API_KEY='))
    llm = LLM(model=EXTRACT_MODEL, cheap_model=EXTRACT_MODEL, api_key=key, allowed_models={EXTRACT_MODEL, MERGE_MODEL}, budget_usd=a.budget,
              cache_dir=LIVE / 'notes-cache')
    jobs = []
    for src in a.sources:
        for f in sorted(SOURCES[src].glob('*/query*/trial[123]')):
            ds, q = f.parts[-3], int(f.parts[-2][5:])
            if (a.datasets and ds not in a.datasets) or not (f / 'answer.txt').exists(): continue
            jobs.append((src, ds, q, f))

    def extract(job):
        src, ds, q, f = job
        user = f"QUESTION:\n{question(ds, q)}\n\nSTEPS:\n{digest(f)}\n\nANSWER:\n{(f / 'answer.txt').read_text(errors='replace')[:2500]}\n\n{EXTRACT}"
        try: facts = (llm.json(user, max_tokens=2500, tag=f'notes:{ds}:{q}') or {}).get('facts') or []
        except Exception as e: print(f'  extract failed {ds} q{q} {f.name}: {type(e).__name__}: {e}'[:160], flush=True); facts = []
        return ds, q, src, [x for x in facts if isinstance(x, dict) and x.get('fact')]

    by_ds = defaultdict(list)
    with concurrent.futures.ThreadPoolExecutor(a.workers) as pool:
        for ds, q, src, facts in pool.map(extract, jobs):
            by_ds[ds] += [dict(x, q=q, src=src) for x in facts]
    print(f'{len(jobs)} sessions, {sum(map(len, by_ds.values()))} facts, ${llm.usage.cost_usd:.2f} so far', flush=True)

    def merge(ds):
        facts = by_ds[ds]
        listing = '\n'.join(f"- (q{x['q']}) {x['fact']} [evidence: {str(x.get('evidence', ''))[:200]}]" for x in facts)[:150000]
        try: merged = (llm.json(f'DATASET: {ds}\n\nFACTS:\n{listing}\n\n{MERGE}', model=MERGE_MODEL, max_tokens=12000, tag=f'merge:{ds}') or {}).get('facts') or []
        except Exception as e: print(f'  merge failed {ds}: {type(e).__name__}: {e}'[:160], flush=True); merged = []
        return ds, [m for m in merged if isinstance(m, dict) and m.get('fact')]

    with concurrent.futures.ThreadPoolExecutor(4) as pool: merged = dict(pool.map(merge, sorted(by_ds)))
    for ds, facts in merged.items():
        d = OUT / ds; d.mkdir(parents=True, exist_ok=True)
        (d / 'facts.json').write_text(json.dumps({'raw': by_ds[ds], 'merged': facts}, indent=1))
        qs = sorted({int(p.name[5:]) for p in (DAB / f'query_{ds}').glob('query[0-9]*')})
        for q in qs:
            keep = [m for m in facts if set(int(x) for x in m.get('questions') or [] if str(x).isdigit()) - {q}]
            keep.sort(key=lambda m: -int(m.get('sessions') or 1))
            lines = [f"- {m['fact']}" + (f" (seen: {m['evidence'][:160]})" if m.get('evidence') else '') for m in keep[:30]]
            (d / f'q{q}.md').write_text('\n'.join(lines) + '\n' if lines else '')
        print(f"{ds}: {len(by_ds[ds])} facts -> {len(facts)} merged", flush=True)
    print(f'total cost ${llm.usage.cost_usd:.2f}; notes in {OUT}')


if __name__ == '__main__':
    main()
