"""The frozen checker on BIRD Mini-Dev (SQLite), offline (no agent, no API): trap exposure and false alarms.

    python experiments/exp_bird_offline.py --minidev <MINIDEV folder> --out <dir> [--workers 11]

Each database is wrapped in DataAgentBench's layout (<out>/query_<db_id>/db_config.yaml pointing at its .sqlite).
  profile   dabcheck.profile.profile_text per database; a question is exposed when a table its gold SQL reads has a
            notable fact (placeholders, values written several ways, numbers written as text, name variants)
  probes    the gold SQL replayed through the Monitor as one query step (probes and fork notices on, card rules off);
            then finish() with the gold result as the answer (the answer-time forks). The gold SQL is the reference,
            so a warning is a false alarm, unless the gold SQL is itself wrong (BIRD has known annotation errors):
            the warnings are listed for reading.
Writes results/bird_offline.{json,md}.
"""
from __future__ import annotations
import argparse, json, os, re, sqlite3, sys, time
from collections import Counter, defaultdict
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dabcheck.dabdata import DABDataset
from dabcheck.methods import tables_in
from dabcheck.profile import profile_text
from dabcheck.stepcheck import Monitor, Step, normalize_card
from dabcheck.stepcheck.probe import ProbeEngine
from dabcheck.stepcheck.trace import blocks_from_tool

FACT = re.compile(r'placeholders|written several ways|of values are numbers|may name one thing|report as past')


def wrap(minidev: Path, out: Path, db: str) -> Path:
    d = out / f'query_{db}'; (d / 'query_dataset').mkdir(parents=True, exist_ok=True)
    link = d / 'query_dataset' / f'{db}.sqlite'
    if not link.exists(): link.symlink_to(minidev / 'dev_databases' / db / f'{db}.sqlite')
    (d / 'db_config.yaml').write_text(f'db_clients:\n  {db}:\n    db_type: sqlite\n    db_path: query_dataset/{db}.sqlite\n')
    return d


def profile_facts(root: Path, db: str) -> dict:
    facts, table = {}, None
    for line in profile_text(db, root).splitlines():
        m = re.match(r'- (\S+?)(?: \(and \d+ more tables with the same columns\))?, \S+ rows:', line)
        if m: table = m.group(1).split('.')[-1].lower(); continue
        if table and line.startswith('  - ') and FACT.search(line): facts.setdefault(table, []).append(line.strip()[2:][:300])
    return facts


def answer_text(path: Path, sql: str, limit: int = 50) -> str:
    con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        cur = con.execute(sql); cols = [c[0] for c in cur.description or []]
        rows = cur.fetchmany(limit)
        return ' | '.join(cols) + '\n' + '\n'.join(' | '.join(str(v) for v in r) for r in rows)
    finally: con.close()


def one_db(job):
    minidev, out, db, qs = job
    t0 = time.time(); wrap(minidev, out, db)
    try: facts = profile_facts(out, db)
    except Exception as e: facts = {}; print(f'{db}: profile failed {type(e).__name__}: {e}', flush=True)
    engine = ProbeEngine(DABDataset(out, db), timeout=60)
    rows = []
    for q in qs:
        sql = q['SQL']
        try: tables = sorted({t.lower() for t in tables_in(sql)})
        except Exception: tables = []
        r = {'db': db, 'id': q['question_id'], 'difficulty': q['difficulty'], 'exposed': {t: facts[t] for t in tables if t in facts}}
        mon = Monitor(normalize_card({'question': q['question'] + ' ' + (q.get('evidence') or '')}), probes=engine, fork_notices=True, rules=False)
        try:
            ans = answer_text(minidev / 'dev_databases' / db / f'{db}.sqlite', sql)
            sent = mon.observe(Step(1, 'query_db', blocks_from_tool('query_db', {'query': sql}), ans))
            sent += mon.finish(2, answer=ans)
        except Exception as e: sent = []; r['error'] = f'{type(e).__name__}: {e}'[:200]
        r['warnings'] = [{'key': w.key, 'kind': w.kind, 'text': w.message()[:500]} for w in sent]
        r['probes'] = dict(Counter(p['probe'] for p in mon.probe_log))
        r['question'] = q['question']; r['evidence'] = q.get('evidence'); r['sql'] = sql
        rows.append(r)
    print(f'{db}: {len(rows)} questions, {time.time() - t0:.0f}s, probes ran {dict(engine.ran)}, skipped {dict(engine.skipped.most_common(4))}', flush=True)
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--minidev', required=True); ap.add_argument('--out', required=True); ap.add_argument('--workers', type=int, default=11)
    a = ap.parse_args()
    minidev, out = Path(a.minidev), Path(a.out)
    qs = json.loads((minidev / 'mini_dev_sqlite.json').read_text())
    by = defaultdict(list)
    for q in qs: by[q['db_id']].append(q)
    with Pool(min(a.workers, len(by))) as pool:
        rows = [r for part in pool.imap_unordered(one_db, [(minidev, out, db, v) for db, v in sorted(by.items())]) for r in part]
    rows.sort(key=lambda r: (r['db'], r['id']))
    (HERE / 'results' / 'bird_offline.json').write_text(json.dumps(rows, indent=1, default=str))
    kind = lambda k: ':'.join(k.split(':')[:2]) if k.startswith('answer:') else k.split(':')[0]
    md = ['# The frozen checker on BIRD Mini-Dev (SQLite), offline', '',
          'No agent and no API. Exposure: a table the gold SQL reads has a notable profile fact. Warnings: the probes and the',
          'answer-time forks on the gold SQL and its result; the gold SQL is the reference, so each is a false alarm unless the',
          'gold SQL is wrong.', '',
          f"{len(rows)} questions; exposed {sum(1 for r in rows if r['exposed'])}; probes ran on {sum(1 for r in rows if r['probes'])}; "
          f"warned on {sum(1 for r in rows if r['warnings'])}; errors {sum(1 for r in rows if r.get('error'))}.", '',
          '| Database | questions | exposed | probes ran | warned | warning kinds |', '|---|---|---|---|---|---|']
    for db in sorted(by):
        rs = [r for r in rows if r['db'] == db]
        md.append(f"| {db} | {len(rs)} | {sum(1 for r in rs if r['exposed'])} | {sum(1 for r in rs if r['probes'])} | "
                  f"{sum(1 for r in rs if r['warnings'])} | {dict(Counter(kind(w['key']) for r in rs for w in r['warnings'])) or '-'} |")
    md += ['', '## Profile facts on tables the gold SQL reads (first per table)', '']
    seen = set()
    for r in rows:
        for t, fs in r['exposed'].items():
            if (r['db'], t) in seen: continue
            seen.add((r['db'], t)); md += [f"- {r['db']}.{t}: {f[:240]}" for f in fs[:3]]
    md += ['', '## Warnings on the gold SQL (read each: false alarm, or a wrong gold SQL?)', '']
    for r in rows:
        for w in r['warnings']:
            md += [f"- {r['db']} q{r['id']} ({r['difficulty']}): {w['key']}", f"  - {w['text'][:400]}", f"  - question: {r['question'][:200]}",
                   f"  - evidence: {(r['evidence'] or '')[:200]}", f"  - gold: {r['sql'][:300]}"]
    (HERE / 'results' / 'bird_offline.md').write_text('\n'.join(md) + '\n')
    print('\n'.join(md[:20]))


if __name__ == '__main__':
    main()
