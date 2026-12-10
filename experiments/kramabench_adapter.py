"""KramaBench data lakes in DataAgentBench's layout, so that the frozen checker reads them unchanged (offline).

    python experiments/kramabench_adapter.py --repo <Kramabench clone> --out <dir>      # -> <out>/query_<domain>/

Per domain: every file a task names in `data_sources` (globs resolved) is loaded into one SQLite file as text, one table
per CSV and per Excel sheet (`file` or `file__sheet`); values stay as written (no type inference, empty cells as '').
db_config.yaml and a db_description.txt listing the tables are written next to it. Files that are not tables (.txt
fixed-width, .sp3, .html, .gpkg, .py) are listed as skipped. Nothing from the KramaBench repository is executed.
"""
from __future__ import annotations
import argparse, fnmatch, json, os, re, sqlite3
from pathlib import Path

DOMAINS = ('archeology', 'astronomy', 'biomedical', 'environment', 'legal', 'wildfire')
MAX_ROWS = 300_000


def resolve(data: Path, pattern: str) -> list:
    files = [p for p in data.rglob('*') if p.is_file()]
    rel = lambda p: str(p.relative_to(data)).lower()
    pat = pattern.lower()                       # task files name folders with another case than the repository
    hits = [p for p in files if fnmatch.fnmatch(rel(p), pat) or fnmatch.fnmatch(rel(p), '*/' + pat) or p.name.lower() == pat]
    return sorted(hits)


def table_name(s: str, used: set) -> str:
    n = re.sub(r'[^A-Za-z0-9]+', '_', s).strip('_')[:60] or 't'
    base, k = n, 2
    while n.lower() in used: n = f'{base}_{k}'; k += 1
    used.add(n.lower()); return n


def frames(path: Path):
    import pandas as pd
    if path.suffix.lower() == '.csv':
        for enc in ('utf-8', 'latin-1'):
            try: yield path.stem, pd.read_csv(path, dtype=str, keep_default_na=False, encoding=enc, on_bad_lines='skip', nrows=MAX_ROWS); return
            except UnicodeDecodeError: continue
    elif path.suffix.lower() in ('.xlsx', '.xls'):
        for sheet, df in pd.read_excel(path, sheet_name=None, dtype=str, keep_default_na=False).items():
            yield f'{path.stem}__{sheet}', df.head(MAX_ROWS)


def build(repo: Path, out: Path, domain: str) -> dict:
    tasks = json.loads((repo / 'workload' / f'{domain}.json').read_text())
    data = repo / 'data' / domain
    d = out / f'query_{domain}'; (d / 'query_dataset').mkdir(parents=True, exist_ok=True)
    db = d / 'query_dataset' / f'{domain}.db'; db.unlink(missing_ok=True)
    con = sqlite3.connect(db); used: set = set(); loaded, skipped, source_tables = [], [], {}
    for src in sorted({s for t in tasks for s in t['data_sources']}):
        paths = resolve(data, src)
        if not paths: skipped.append(f'{src} (not in the repository)'); continue
        for p in paths[:200]:
            if p.suffix.lower() not in ('.csv', '.xlsx', '.xls'): skipped.append(str(p.relative_to(data))); continue
            try:
                for name, df in frames(p):
                    if df is None or df.shape[1] == 0: continue
                    t = table_name(name, used)
                    cols, seen = [], set()
                    for c in df.columns:
                        c = re.sub(r'\s+', ' ', str(c).replace('"', "'")).strip()[:120] or 'col'; c2, k = c, 2
                        while c2.lower() in seen: c2 = f'{c}_{k}'; k += 1
                        seen.add(c2.lower()); cols.append(c2)
                    con.execute(f'CREATE TABLE "{t}" (' + ', '.join(f'"{c}" TEXT' for c in cols) + ')')
                    con.executemany(f'INSERT INTO "{t}" VALUES (' + ','.join('?' * len(cols)) + ')', df.astype(str).values.tolist())
                    loaded.append((t, str(p.relative_to(data)), len(df))); source_tables.setdefault(src, []).append(t)
            except Exception as e: skipped.append(f'{p.relative_to(data)} ({type(e).__name__})')
    con.commit(); con.close()
    (d / 'db_config.yaml').write_text(f'db_clients:\n  {domain}_lake:\n    db_type: sqlite\n    db_path: query_dataset/{domain}.db\n')
    (d / 'db_description.txt').write_text(f'The {domain} data lake of KramaBench, one table per file (and per Excel sheet):\n' +
                                          '\n'.join(f'- {t}: {f}, {n} rows' for t, f, n in loaded) + '\n')
    (d / 'kramabench_tasks.json').write_text(json.dumps([{'id': t['id'], 'query': t['query'], 'data_sources': t['data_sources'],
                                                          'tables': sorted({x for s in t['data_sources'] for x in source_tables.get(s, [])})}
                                                         for t in tasks], indent=1))
    return {'domain': domain, 'tasks': len(tasks), 'tables': len(loaded), 'rows': sum(n for *_, n in loaded), 'skipped': skipped}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--repo', required=True); ap.add_argument('--out', required=True)
    ap.add_argument('--domains', nargs='*', default=list(DOMAINS))
    a = ap.parse_args()
    for dom in a.domains:
        r = build(Path(a.repo), Path(a.out), dom)
        print(f"{r['domain']}: {r['tasks']} tasks, {r['tables']} tables, {r['rows']} rows; skipped {len(r['skipped'])}: {r['skipped'][:6]}", flush=True)


if __name__ == '__main__':
    main()
