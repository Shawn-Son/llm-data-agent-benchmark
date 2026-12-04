"""DER step 4: build derived.sqlite, README.md and MANIFEST.json for one dataset, and stage them for a run.

Layout (like FDJ / DocETL): <out>/derived/<dataset>/{derived.sqlite, README.md, MANIFEST.json}; a run stages
derived.sqlite and README.md read-only into <work>/derived/.
"""
from __future__ import annotations
import json, os, re, shutil, sqlite3, stat, time, traceback
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..dabdata import DABDataset
from .profile import Candidate, candidates, close_connections, column_rows, key_column, table_columns
from .sandbox import isolation
from .search import Reader, search_reader

DIRNAME = 'derived'
SOURCE_CHARS = 300          # source_value is cut to this many characters (the full value stays in the source table)
KIND_TEXT = {'number_in_text': 'numbers inside text', 'date_text': 'dates in mixed formats', 'join_key': 'join key'}
SQLTYPE = {'bool': 'INTEGER', 'int': 'INTEGER', 'float': 'REAL', 'str': 'TEXT', 'date': 'TEXT'}


def _ident(s: str) -> str: return re.sub(r'\W', '_', str(s))


def out_table(c: Candidate) -> str:
    return ('keymap' if c.kind == 'join_key' else 'derived') + f'__{_ident(c.alias)}__{_ident(c.table)}__{_ident(c.column)}'


def _rowid_doc(kind: str) -> str:
    return {'sqlite': 'the sqlite rowid', 'duckdb': 'the duckdb rowid', 'mongo': 'the document _id (as a string)',
            'postgres': "the row's position in the PostgreSQL dump (1-based; not a column of the live table)"}.get(kind, 'row id')


def _write_table(con: sqlite3.Connection, name: str, c: Candidate, r: Reader, rows: List[tuple]) -> int:
    if c.kind == 'join_key':
        con.execute(f'CREATE TABLE "{name}" (source_value TEXT PRIMARY KEY, canonical TEXT)')
        con.executemany(f'INSERT INTO "{name}" VALUES (?, ?)',
                        [(v, (o or {}).get('canonical')) for v, o in r.outputs.items()])
        return len(r.outputs)
    cols = {k: ('f_' + k if k in ('source_row_id', 'source_key', 'source_value') else k) for k in r.fields}
    con.execute(f'CREATE TABLE "{name}" (source_row_id TEXT, source_key TEXT, source_value TEXT, '
                + ', '.join(f'"{cols[k]}" {SQLTYPE[t]}' for k, t in r.fields.items()) + ')')
    batch, n = [], 0
    for rid, key, v in rows:
        o = r.outputs.get(v) or {}
        sv = v if len(v) <= SOURCE_CHARS else v[:SOURCE_CHARS] + ' [...]'
        batch.append((None if rid is None else str(rid), None if key is None else str(key), sv) + tuple(o.get(k) for k in r.fields))
        if len(batch) >= 10000:
            con.executemany(f'INSERT INTO "{name}" VALUES ({",".join("?" * (3 + len(r.fields)))})', batch); n += len(batch); batch = []
    if batch: con.executemany(f'INSERT INTO "{name}" VALUES ({",".join("?" * (3 + len(r.fields)))})', batch); n += len(batch)
    con.execute(f'CREATE INDEX "{name}__value" ON "{name}" (source_value)')
    return n


def readme(dataset: str, entries: List[Dict[str, Any]]) -> str:
    acc = [e for e in entries if e['status'] == 'accepted']
    out = [f'# Derived tables for dataset `{dataset}` (condition "der")', '',
           'File: `derived.sqlite` (SQLite, read-only), e.g. `sqlite3.connect("file:derived/derived.sqlite?mode=ro", uri=True)`.', '',
           'How these were made: before any question was seen, the text columns of this dataset\'s databases were '
           'profiled for numbers inside text, dates in mixed formats and join keys written differently in two tables. '
           'For each such column an LLM wrote a small reader program from the column name, the database description and '
           '30 sample values; the program was run on every value of the column and kept only if it passed a check on '
           'the data: at least 50% of rows with every field filled, extracted numbers whose digits are a number written '
           'in the text, for join keys at least 10 points more source values equal to a value of the other table, and at least 95% correct on 30 random distinct values '
           'judged by the LLM. The original databases are unchanged and remain the reference; these tables are '
           'machine-generated and may contain errors.', '']
    if not acc: out += ['No column passed the check; there are no derived tables.', '']
    for e in acc:
        ch = e.get('checks') or {}
        src = f"database `{e['alias']}` ({e['db_kind']}), table `{e['table']}`, column `{e['column']}`"
        out += [f"## Table `{e['table_out']}`", '', f"Source: {src}. Kind: {KIND_TEXT[e['kind']]}."]
        if e['kind'] == 'join_key':
            p = '.'.join(e['partner']); ov = ch.get('overlap') or {}
            out += [f"Columns: `source_value` (a distinct value of the source column), `canonical` (that value rewritten in "
                    f"the format of `{p}`). Rows: {e['rows']}.",
                    f"Join through it: source.`{e['column']}` = keymap.source_value AND keymap.canonical = `{p}`.",
                    f"Share of distinct source values found in `{p}`: as written {ov.get('raw', 0):.1%}; canonical exactly "
                    f"{ov.get('canonical_exact', 0):.1%}; canonical after lower-casing and dropping non-alphanumerics "
                    f"{ov.get('canonical_norm', 0):.1%}."]
        else:
            fl = ', '.join(f'`{k}` ({t})' for k, t in e['fields'].items())
            out += [f"Columns: `source_row_id` ({_rowid_doc(e['db_kind'])}), `source_key` "
                    + (f"(the row's `{e['key_column']}`)" if e.get('key_column') else '(empty: no id column found)')
                    + f", `source_value` (the source text, cut to {SOURCE_CHARS} characters), then {fl}. "
                    f"Rows: {e['rows']} (one per source row with a non-empty value; fields are NULL where the reader found nothing)."]
            if ch.get('numeric_rows'):
                out.append(f"Digit check: {ch['numeric_rows'] - ch['digit_fail_rows']} of {ch['numeric_rows']} rows with a number "
                           f"passed (the number's digits are written in the text).")
        out += [f"Coverage: {e['coverage']:.1%} of rows have every field. Judged precision: {ch.get('judged_correct')}/"
                f"{ch.get('judged')} ({e['precision']:.1%}) on 30 random distinct values (not weighted by row count). Rounds of program search: {e['rounds']}.",
                'Caveats: precision is judged by an LLM on a small sample; rows outside the sample can be wrong, and a '
                'NULL field means the reader found nothing, not that the value is absent. Check suspicious rows against '
                'the source table.', '', 'Reader program:', '', '```python', e['source'].strip(), '```', '']
    rest = [e for e in entries if e['status'] != 'accepted']
    if rest:
        out += ['## Columns that were checked but not accepted', '',
                'These columns looked messy but no reader passed; use the source values directly.', '']
        for e in rest:
            why = {'rejected': f"not accepted after {e.get('rounds')} rounds ({e.get('reason', '')})",
                   'not_attempted': 'not attempted (candidate cap)', 'budget': 'not accepted (LLM budget reached)',
                   'failed': f"not accepted (error: {e.get('error', '')[:120]})"}.get(e['status'], e['status'])
            extra = f" with `{'.'.join(e['partner'])}`" if e.get('partner') else ''
            out.append(f"- `{e['alias']}.{e['table']}.{e['column']}` ({KIND_TEXT[e['kind']]}{extra}): {why}")
        out.append('')
    return '\n'.join(out)


def build_dataset(ds: DABDataset, out_dir: Path, llm, budget_usd: float, *, sample: int = 2000, seed: int = 0,
                  max_candidates: int = 12, rounds: int = 3, workers: int = 8, timeout_s: float = 120,
                  echo: Callable[[str], None] = lambda s: print(s, flush=True)) -> Dict[str, Any]:
    """Profile, search and check readers, write <out_dir>/{derived.sqlite, README.md, MANIFEST.json}; returns the
    summary (candidates, accepted, coverage, precision, cost). `budget_usd` caps this dataset's LLM spend."""
    t0 = time.time()
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    desc_path = ds.dir / 'db_description.txt'          # the description without hints (never db_description_withhint.txt)
    description = desc_path.read_text(errors='replace') if desc_path.exists() else ''
    usage0 = getattr(getattr(llm, 'usage', None), 'cost_usd', 0.0)
    if hasattr(llm, 'budget_usd'):
        cap = usage0 + budget_usd
        llm.budget_usd = cap if llm.budget_usd is None else min(llm.budget_usd, cap)
    cands = candidates(ds, sample=sample, seed=seed)
    echo(f'DER {ds.name}: {len(cands)} candidates ' + ', '.join(f'{c.ref}:{c.kind}' for c in cands))
    tmp = out_dir / 'derived.sqlite.tmp'
    if tmp.exists(): tmp.unlink()
    con = sqlite3.connect(tmp)
    entries: List[Dict[str, Any]] = []
    manifest = {'dataset': ds.name, 'model': getattr(llm, 'model', None), 'isolation': isolation(), 'budget_usd': budget_usd,
                'sample': sample, 'seed': seed, 'max_candidates': max_candidates, 'rounds': rounds, 'candidates': entries}

    def save():
        manifest['cost_usd'] = round(getattr(getattr(llm, 'usage', None), 'cost_usd', 0.0) - usage0, 4)
        manifest['usage'] = llm.usage.as_dict() if hasattr(getattr(llm, 'usage', None), 'as_dict') else None
        manifest['seconds'] = round(time.time() - t0, 1)
        (out_dir / 'MANIFEST.json').write_text(json.dumps(manifest, indent=2, default=str) + '\n')
        (out_dir / 'README.md').write_text(readme(ds.name, entries))

    for i, c in enumerate(cands):
        e: Dict[str, Any] = {'alias': c.alias, 'table': c.table, 'column': c.column, 'kind': c.kind,
                             'partner': list(c.partner) if c.partner else None, 'score': c.score, 'db_kind': ds.kind(c.alias)}
        entries.append(e)
        if i >= max_candidates:
            e['status'] = 'not_attempted'; continue
        echo(f'DER {ds.name}: START {c.ref} {c.kind}')
        log: list = []
        try:
            kc = key_column(ds, c.alias, c.table, table_columns(ds, c.alias, c.table)) if c.kind != 'join_key' else None
            rows = list(column_rows(ds, c.alias, c.table, c.column, kc))
            partner = None
            if c.partner:
                pa, pt, pc = c.partner
                partner = ds.column(pa, pt, pc)
            r = search_reader(c, [v for _, _, v in rows], description, llm, rounds, partner_values=partner,
                              dbkind=ds.kind(c.alias), seed=seed, log=log, workers=workers, timeout_s=timeout_s)
            if r is None:
                e.update(status='rejected', rounds=len(log), reason=(log[-1].get('reason') if log else 'no round ran'))
            else:
                name = out_table(c)
                n = _write_table(con, name, c, r, rows); con.commit()
                e.update(status='accepted', table_out=name, rows=n, fields=r.fields, coverage=r.coverage,
                         precision=r.precision, rounds=r.rounds, checks=r.checks, source=r.source, key_column=kc)
        except Exception as ex:
            budget = type(ex).__name__ == 'BudgetExceeded'
            e.update(status='budget' if budget else 'failed', rounds=len(log), error=f'{type(ex).__name__}: {ex}'[:500])
            if not budget: e['trace'] = traceback.format_exc()[-1500:]
        e['log'] = log
        echo(f"DER {ds.name}: DONE {c.ref} {e['status']} " + json.dumps({k: e.get(k) for k in ('coverage', 'precision', 'rounds', 'reason', 'error')}))
        save()
    con.close()
    close_connections()
    os.replace(tmp, out_dir / 'derived.sqlite')
    save()
    acc = [e for e in entries if e['status'] == 'accepted']
    return {'dataset': ds.name, 'candidates': len(cands), 'attempted': min(len(cands), max_candidates), 'accepted': len(acc),
            'coverage': {e['table_out']: e['coverage'] for e in acc}, 'precision': {e['table_out']: e['precision'] for e in acc},
            'status': {e['alias'] + '.' + e['table'] + '.' + e['column'] + ':' + e['kind']: e['status'] for e in entries},
            'cost_usd': manifest['cost_usd'], 'seconds': manifest['seconds'], 'isolation_netns': manifest['isolation']['netns']}


# ---------------------------------------------------------------- staging

def stage_derived(root: Path, dataset: str, work: Path) -> Optional[Path]:
    """Copy <root>/derived/<dataset>/{derived.sqlite, README.md} to <work>/derived/ read-only; None (nothing staged)
    when the dataset has no accepted table."""
    src = Path(root) / DIRNAME / dataset
    m = src / 'MANIFEST.json'
    if not m.exists() or not (src / 'derived.sqlite').exists(): return None
    if not any(c.get('status') == 'accepted' for c in json.loads(m.read_text()).get('candidates', [])): return None
    dest = Path(work) / DIRNAME
    if dest.exists():
        for p in [dest, *dest.rglob('*')]: p.chmod(stat.S_IRWXU if p.is_dir() else stat.S_IRUSR | stat.S_IWUSR)
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for f in ('derived.sqlite', 'README.md'): shutil.copyfile(src / f, dest / f)
    for p in dest.iterdir(): p.chmod(stat.S_IRUSR | stat.S_IRGRP)
    return dest
