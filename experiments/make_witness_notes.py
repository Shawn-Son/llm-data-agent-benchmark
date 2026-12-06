"""Notes about a dataset's data, distilled from the disagreements that the differential reports resolved.

    python experiments/make_witness_notes.py [--out notes-witness] [--name dab]

Where three attempts at a question disagreed, experiments/diff_evidence.py found the rows that separate them and their
raw records. What explains such rows is a fact about the DATA (two ways of linking, three ways of writing a count, a key
written with and without padding), and it holds for other questions on the same databases too.
1. Per question with a differential report, EXTRACT_MODEL reads the question, the report and the resolving session's
   answer (runs-adjdiff/adjdiff trial 1; never a grade) and lists up to three facts about the data that the rows of the
   report show. A fact must quote values from the report; facts about the question's own result are left out.
2. Per question of the dataset, the notes are the facts from the dataset's OTHER questions (leave one question out).
   They go to <DAB_LIVE>/<--out>/<dataset>/q<N>.md, read by the `notes` condition of live_probe.py with DAB_NOTES=<--out>.
No ground truth and no grade is read. Writes results/witness_notes_<name>.json (the facts per source question).
"""
from __future__ import annotations
import argparse, concurrent.futures, json, os, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dabcheck.llm import LLM

LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()
DAB = Path(os.environ.get('DAB_ROOT', Path.home() / 'DataAgentBench')).resolve()
EXTRACT_MODEL = 'claude-haiku-5-5'
ASK = '''Above: a question about a set of databases, a report that a program wrote after comparing the rows three independent attempts used (the rows that separate the attempts, and raw records of those rows), and the answer of the session that then resolved the disagreement.
List the facts about the DATA that explain why the attempts ended with different rows. Rules:
- A fact describes how the data is written or organised: a column with several formats or spellings, a link table with several link types, keys written in two ways, records that are duplicated, text from which a number must be parsed, placeholder values, and so on. Name the database, table and column.
- Each fact must be visible in the rows of the report: quote the values that show it.
- Write each fact so that it helps someone answering a DIFFERENT question on the same databases: say what to watch out for, not what this question's answer is. Do not mention the attempts.
- Leave out anything that is only a reading of this question's wording.
- At most three facts; an empty list if the report shows no such fact.
Reply with JSON only: {"facts": ["...", "..."]}'''


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--diffs', default='diffs'); ap.add_argument('--resolved', default='runs-adjdiff/adjdiff'); ap.add_argument('--out', default='notes-witness')
    ap.add_argument('--workers', type=int, default=8); ap.add_argument('--name', default='dab')
    a = ap.parse_args()
    key = next(l.split('=', 1)[1].strip().strip('"\'') for l in (HERE.parent / '.env').read_text().splitlines() if l.startswith('ANTHROPIC_API_KEY='))
    llm = LLM(model=EXTRACT_MODEL, cheap_model=EXTRACT_MODEL, api_key=key, allowed_models={EXTRACT_MODEL}, budget_usd=0.5, cache_dir=LIVE / 'notes-cache')
    jobs = sorted((p.parts[-2], int(p.stem[1:])) for p in (LIVE / a.diffs).glob('*/q*.md'))

    def extract(job):
        ds, q = job
        v = json.loads((DAB / f'query_{ds}' / f'query{q}' / 'query.json').read_text()); question = (v if isinstance(v, str) else v['query']).strip()
        report = (LIVE / a.diffs / ds / f'q{q}.md').read_text()
        if 'SEPARATING' not in report and 'DIFFERENT VALUE' not in report: return job, []
        ans = LIVE / a.resolved / ds / f'query{q}' / 'trial1' / 'answer.txt'
        resolved = ans.read_text(errors='replace').strip()[:2500] if ans.exists() else '(none)'
        try: r = llm.json(f'QUESTION:\n{question}\n\nREPORT OF THE PROGRAM:\n{report}\n\nANSWER OF THE RESOLVING SESSION:\n{resolved}\n\n{ASK}', max_tokens=1200, tag=f'wnote:{ds}:{q}', retries=2) or {}
        except Exception: r = {}
        return job, [str(f).strip() for f in (r.get('facts') or []) if str(f).strip()][:3]

    with concurrent.futures.ThreadPoolExecutor(a.workers) as pool: facts = dict(pool.map(extract, jobs))
    by_ds = defaultdict(dict)
    for (ds, q), fs in facts.items():
        if fs: by_ds[ds][q] = fs
    written = []
    for ds, src in by_ds.items():
        for qdir in sorted((DAB / f'query_{ds}').glob('query[0-9]*')):
            q = int(qdir.name[5:])
            notes = [f for sq, fs in sorted(src.items()) if sq != q for f in fs]
            if not notes: continue
            out = LIVE / a.out / ds / f'q{q}.md'; out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text('\n'.join('- ' + f for f in dict.fromkeys(notes)) + '\n'); written.append(f'{ds}:{q}')
    (HERE / 'results' / f'witness_notes_{a.name}.json').write_text(json.dumps({'facts': {f'{ds}:{q}': fs for (ds, q), fs in sorted(facts.items())}, 'questions_with_notes': written}, indent=1))
    print(f"{len(jobs)} reports, facts from {sum(bool(f) for f in facts.values())} of them ({sum(len(f) for f in facts.values())} facts); "
          f"notes written for {len(written)} questions of {len(by_ds)} datasets; ${llm.usage.cost_usd:.2f}")
    print(' '.join(written))


if __name__ == '__main__':
    main()
