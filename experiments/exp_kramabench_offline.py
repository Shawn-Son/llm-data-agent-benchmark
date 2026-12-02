"""The frozen checker on KramaBench, offline (no agent, no API): how often its traps occur, and its false alarms.

    python experiments/exp_kramabench_offline.py --root <adapter output> --repo <Kramabench clone> [--workers 6]

Needs experiments/kramabench_adapter.py to have written <root>/query_<domain>/. Per domain:
  profile   dabcheck.profile.profile_text on the domain's tables; a task is exposed when a table it reads has a notable
            fact (placeholders, values written several ways, numbers written as text, name variants, stale documents)
  probes    each task's reference solution (solutions/<domain>/<task id>.py) replayed through the Monitor as one Python
            step, with the probes and fork notices on and the card rules off, then finish() with the reference answer.
            The files the code names (string literals ending in .csv / .xlsx) are given to the monitor as the tables the
            step read: the harness wiring that SQL statements give it on DAB (the checker's logic is unchanged).
            The reference is right, so every warning is a false alarm (a notice an agent following it would not need).
DAB's krama dataset was built from five of these domains (all but archeology); archeology is the unseen one.
Writes results/kramabench_offline.{json,md}.
"""
from __future__ import annotations
import argparse, json, os, re, sys, time
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dabcheck.dabdata import DABDataset
from dabcheck.profile import profile_text
from dabcheck.stepcheck import Monitor, Step, normalize_card
from dabcheck.stepcheck.probe import ProbeEngine

SEEN_IN_DAB = {'astronomy', 'biomedical', 'environment', 'legal', 'wildfire'}
FACT = re.compile(r'placeholders|written several ways|of values are numbers|may name one thing|report as past')


def profile_facts(root: Path, domain: str) -> dict:
    """{table: [notable facts]} from the profile text (the facts the checker would state)."""
    text = profile_text(domain, root); facts, table = {}, None
    for line in text.splitlines():
        m = re.match(r'- (\S+?)(?: \(and \d+ more tables with the same columns\))?, \S+ rows:', line)
        if m: table = m.group(1).split('.')[-1].lower(); continue
        if table and line.startswith('  - ') and FACT.search(line): facts.setdefault(table, []).append(line.strip()[2:][:300])
    return facts


def one_domain(job):
    root, repo, domain = job
    t0 = time.time()
    tasks = json.loads((root / f'query_{domain}' / 'kramabench_tasks.json').read_text())
    answers = {t['id']: t['answer'] for t in json.loads((repo / 'workload' / f'{domain}.json').read_text())}
    try: facts = profile_facts(root, domain)
    except Exception as e: facts = {}; print(f'{domain}: profile failed {type(e).__name__}: {e}', flush=True)
    engine = ProbeEngine(DABDataset(root, domain), timeout=60)
    by_file = {}
    for line in (root / f'query_{domain}' / 'db_description.txt').read_text().splitlines()[1:]:
        m = re.match(r'- (\S+): (.+), \d+ rows$', line)
        if m: by_file.setdefault(Path(m.group(2)).stem.lower(), []).append(m.group(1))
    rows = []
    for t in tasks:
        sol = repo / 'solutions' / domain / f"{t['id']}.py"
        exposed = {tb: facts[tb.lower()] for tb in t['tables'] if tb.lower() in facts}
        r = {'domain': domain, 'id': t['id'], 'seen_in_dab': domain in SEEN_IN_DAB, 'tables': len(t['tables']),
             'exposed': exposed, 'warnings': [], 'probes': {}, 'solution': sol.exists()}
        if sol.exists():
            mon = Monitor(normalize_card({'question': t['query']}), probes=engine, fork_notices=True, rules=False)
            code = sol.read_text()
            mon.tables_seen = [tb for f in re.findall(r'[\w\-. ,()]+\.(?:csv|xlsx|xls)', code) for tb in by_file.get(Path(f.strip()).stem.lower(), [])]
            r['tables_read'] = len(mon.tables_seen)
            try:
                sent = mon.observe(Step(1, 'Write', [('python', code)], ''))
                sent += mon.finish(2, answer=str(answers.get(t['id'], '')))
            except Exception as e: sent = []; r['error'] = f'{type(e).__name__}: {e}'[:200]
            r['warnings'] = [{'key': w.key, 'kind': w.kind, 'text': w.message()[:400]} for w in sent]
            r['probes'] = dict(Counter(p['probe'] for p in mon.probe_log))
            r['ops'] = [f'{o.kind}:{o.column}' for o in Step(1, 'Write', [('python', code)], '').ops()]
        rows.append(r)
    print(f'{domain}: {len(rows)} tasks, {time.time() - t0:.0f}s, probes ran {dict(engine.ran)}, skipped {dict(engine.skipped.most_common(5))}', flush=True)
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--root', required=True); ap.add_argument('--repo', required=True); ap.add_argument('--workers', type=int, default=6)
    a = ap.parse_args()
    root, repo = Path(a.root), Path(a.repo)
    doms = sorted(p.name[6:] for p in root.glob('query_*'))
    with Pool(min(a.workers, len(doms))) as pool: rows = [r for part in pool.imap_unordered(one_domain, [(root, repo, d) for d in doms]) for r in part]
    rows.sort(key=lambda r: (r['domain'], r['id']))
    (HERE / 'results' / 'kramabench_offline.json').write_text(json.dumps(rows, indent=1, default=str))
    md = ['# The frozen checker on KramaBench, offline', '',
          'No agent and no API: trap exposure from the data profile, and warnings on the reference solutions (all false alarms,',
          'since the references are right). DAB krama reused the data of every domain but archeology.', '',
          '| Domain | tasks | seen in DAB | exposed tasks (a table with a notable fact) | solutions replayed | false alarms (tasks) | warning kinds |',
          '|---|---|---|---|---|---|---|']
    for d in doms:
        rs = [r for r in rows if r['domain'] == d]
        kinds = Counter(w['key'].split(':')[0] if not w['key'].startswith('answer:') else ':'.join(w['key'].split(':')[:2]) for r in rs for w in r['warnings'])
        md.append(f"| {d} | {len(rs)} | {'yes' if d in SEEN_IN_DAB else 'no'} | {sum(1 for r in rs if r['exposed'])} | "
                  f"{sum(1 for r in rs if r['solution'])} | {sum(1 for r in rs if r['warnings'])} | {dict(kinds) or '-'} |")
    md += ['', '## Facts that expose tasks (one example table per kind)', '']
    seen = set()
    for r in rows:
        for tb, fs in r['exposed'].items():
            for f in fs:
                k = (r['domain'], f.split(':')[1][:40] if ':' in f else f[:40])
                if k in seen: continue
                seen.add(k); md.append(f"- {r['domain']} {tb}: {f[:260]}")
    md += ['', '## Warnings on reference solutions', '']
    md += [f"- {r['id']}: {w['key']} - {w['text'][:240]}" for r in rows for w in r['warnings']]
    (HERE / 'results' / 'kramabench_offline.md').write_text('\n'.join(md) + '\n')
    print('\n'.join(md[:14]))


if __name__ == '__main__':
    main()
