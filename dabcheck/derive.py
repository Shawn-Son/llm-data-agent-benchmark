"""Derived tables for any dataset, from the dataset alone: the generic form of experiments/derive_tables.py.

    tables, readme, report = derive('PANCANCER_ATLAS', dab_root, joins=[...])

Two sources, both frozen before any test benchmark is read:
  values   every field `extractprofile.profile_dataset` accepts (its invariants: coverage, no truncated capture, one
           value per row, agreement of ambiguous date shapes with unambiguous ones, ...), applied to every distinct value
           of its column: numbers next to an anchor word, numbers keyed by a name, whole-value dates, the one date written
           inside a text, label lists, boolean flags, quantities in one unit.
  keys     every join between key columns whose keys match better on a canonical form than as written (the joins of
           experiments/exp_heldout_keys.py, `keysearch.search_join`): the pairs of values that name the same key.
Each table maps a value of a source column to what was derived from it, so it is used by joining on the source column:
    SELECT ... FROM t JOIN derived.<table> d ON d.source_value = t.<column>
The README states, for every table, the program in words and how much of the column it covers, so that the agent can
judge it. Nothing here reads a question, a hint or an answer.
"""
from __future__ import annotations
import re, sqlite3
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import extractprofile as xp
from . import keysearch as ks

MAX_DISTINCT = 500_000
_PG: Dict[str, Any] = {}


def distinct_values(t: 'xp.Table', c: str, cap: int = MAX_DISTINCT) -> List[Any]:
    """Every distinct value of a column over all rows (the sample when the source cannot be read again)."""
    o = t.origin
    try:
        if t.complete or t.source in ('html', 'embedded'): vals = t.col(c)
        elif t.source == 'sqlite':
            con = sqlite3.connect(f"file:{o['path']}?mode=ro", uri=True)
            try: vals = [r[0] for r in con.execute(f'SELECT DISTINCT "{c}" FROM "{o["table"]}" LIMIT {cap}')]
            finally: con.close()
        elif t.source == 'duckdb':
            import duckdb
            con = duckdb.connect(o['path'], read_only=True)
            try: vals = [r[0] for r in con.execute(f'SELECT DISTINCT "{c}" FROM "{o["table"]}" LIMIT {cap}').fetchall()]
            finally: con.close()
        elif t.source == 'postgres' and not o.get('head_sample'):
            from .util.pgdump import load_pgdump
            if o['path'] not in _PG: _PG[o['path']] = load_pgdump(o['path'])
            vals = [r[0] for r in _PG[o['path']].execute(f'SELECT DISTINCT "{c}" FROM "{o["table"]}" LIMIT {cap}')]
        elif t.source == 'mongo':
            import bson
            seen: Dict[Any, None] = {}
            with open(o['path'], 'rb') as fh:
                for d in bson.decode_file_iter(fh):
                    v = xp._s(d.get(c))
                    if v is not None and v not in seen:
                        seen[v] = None
                        if len(seen) >= cap: break
            vals = list(seen)
        else: vals = t.col(c)
    except Exception:
        vals = t.col(c)
    out, seen2 = [], set()
    for v in vals:
        v = xp._s(v)
        if v is None or v in seen2: continue
        seen2.add(v); out.append(v)
    return out


def _iso(d: Optional[Tuple[int, int, int]]) -> Optional[str]:
    if not d: return None
    y, m, dd = d
    return f'{y:04d}-{m:02d}-{dd:02d}'


def _name(*parts: str) -> str:
    s = '__'.join(re.sub(r'[^0-9A-Za-z]+', '_', p).strip('_') for p in parts if p)
    return s[:60]


def _rows_for(f: Dict[str, Any], values: Sequence[Any]) -> Tuple[List[str], List[tuple]]:
    """(columns, rows) of the table for one accepted field."""
    k, prog = f['kind'], f.get('program')
    rows: List[tuple] = []
    if k == 'numeric':
        for v in values:
            if isinstance(v, str):
                x = prog.extract(v)
                if x is not None: rows.append((v, x))
        return ['source_value', 'value'], rows
    if k == 'keyed_numeric':
        for v in values:
            if isinstance(v, str):
                for name, x in (prog.extract(v) or {}).items(): rows.append((v, name, x))
        return ['source_value', 'name', 'value'], rows
    if k == 'date':
        for v in values:
            d = _iso(xp.parse_date_value(prog, v))
            if d: rows.append((str(v), d))
        return ['source_value', 'date'], rows
    if k == 'embedded_date':
        for v in values:
            if isinstance(v, str):
                ds = {_iso(d) for _, _, d in prog.find(v[:xp.FROZEN['text_cut']]) if d}
                if len(ds) == 1: rows.append((v, ds.pop()))
        return ['source_value', 'date'], rows
    if k == 'labels':
        for v in values:
            if isinstance(v, str):
                for lab in prog.extract(v) or []: rows.append((v, lab))
        return ['source_value', 'label'], rows
    if k == 'flag':
        for v in values:
            if isinstance(v, str):
                x = prog.extract(v)
                if x is not None: rows.append((v, int(x)))
        return ['source_value', 'flag'], rows
    if k == 'quantity':
        for v in values:
            x = prog.extract(v)
            if x is not None: rows.append((str(v), x))
        return ['source_value', 'value'], rows
    return [], []


def _describe(f: Dict[str, Any], tname: str, n_rows: int, n_values: int) -> str:
    k = f['kind']
    what = {'numeric': f"the number written next to '{f.get('anchor')}'", 'keyed_numeric': f"each number written next to '{f.get('anchor')}', with the name before it",
            'date': 'the date the value states, as YYYY-MM-DD', 'embedded_date': 'the one date the text mentions, as YYYY-MM-DD (texts with several dates are left out)',
            'labels': 'the labels listed in the text, one row per label', 'flag': 'whether the text states the flag (1) or its negation (0)',
            'quantity': 'the quantity converted to one unit'}[k]
    return (f"- {tname}: from {f['table']}.{f['column']}, {what}. Program: {f.get('readable', '')}. "
            f"{n_rows} rows for {n_values} distinct source values. Join on source_value = {f['column']}.")


_ISO = re.compile(r'^\s*\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?\s*$')


def _already_iso(rows: Sequence[tuple]) -> bool:
    """A date column whose values are already ISO dates that SQL compares correctly: nothing to derive."""
    return bool(rows) and sum(1 for src, d in rows if _ISO.match(str(src)) and str(src).strip()[:10] == d) >= 0.98 * len(rows)


def derive_values(profile: Dict[str, Any], log: Callable[[str], None] = print) -> Tuple[Dict[str, Tuple[List[str], List[tuple]]], List[str]]:
    """One table per derived field. Fields of tables that are partitions of one table (same columns: one table per
    ticker) are merged into one table with a source_table column."""
    by = profile['by_name']
    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    for f in profile['fields']:
        if not f.get('accepted') or f['kind'] not in ('numeric', 'keyed_numeric', 'date', 'embedded_date', 'labels', 'flag', 'quantity'): continue
        t = by.get(f['table'])
        if t is None or f['column'] not in t.columns: continue
        groups.setdefault((f['kind'], tuple(sorted(t.columns)), f['column'], f.get('anchor') or ''), []).append(f)
    tables, lines = {}, []
    for (kind, _, column, anchor), fs in groups.items():
        all_rows, n_vals, cols = [], 0, None
        for f in fs:
            vals = distinct_values(by[f['table']], f['column'])
            c, rows = _rows_for(f, vals)
            if kind == 'date' and _already_iso(rows): continue
            n_vals += len(vals); cols = c
            all_rows += [(f['table'].split('.')[-1],) + r for r in rows] if len(fs) > 1 else rows
        if not all_rows: continue
        if len(fs) > 1: cols = ['source_table'] + cols
        f0 = fs[0]
        tname = _name(kind, f0['table'].split('.')[-1] if len(fs) == 1 else f'{len(fs)}_tables', column, anchor)
        while tname in tables: tname += '_'
        tables[tname] = (cols, all_rows)
        line = _describe(f0, tname, len(all_rows), n_vals)
        if len(fs) > 1: line = line.replace(f"from {f0['table']}.", f"from the {len(fs)} tables with the columns of {f0['table']} (source_table says which).", 1)
        lines.append(line)
        log(f'  {tname}: {len(all_rows)} rows from {n_vals} distinct values')
    return tables, lines


def derive_keys(joins: Iterable[Dict[str, Any]], values: Callable[[str], List[Any]], log: Callable[[str], None] = print):
    """Joins whose canonical forms match more keys than the values as written, as one table key_canonical
    (source_column, form, source_value, key): two columns join on equal keys, each read in the form the README names.
    `values('table.column')` returns the distinct values of a column."""
    gaining = [j for j in joins if j['matches'] > j['raw_matches']]
    if not gaining: return {}, []
    rows, done = [], set()
    for j in gaining:
        for col, form in ((j['a'], j['form_a']), (j['b'], j['form_b'])):
            if (col, form) in done: continue
            done.add((col, form)); fn = ks.CANONICAL_FORMS[form]
            for v in values(col):
                k = fn(str(v))
                if k: rows.append((col, form, str(v), k))
    forms: Dict[str, List[str]] = {}
    for col, form in sorted(done, key=lambda x: (x[1], x[0])): forms.setdefault(form, []).append(col)
    lines = ['- key_canonical(source_column, form, source_value, key): key columns whose values are written in several ways, '
             'each read in a canonical form. Two columns join on equal key (filter each side on its source_column and form). Forms:']
    lines += [f"    '{form}': {', '.join(cols)}" for form, cols in forms.items()]
    lines.append('  Joins this pairs better than the values as written (keys that pair; as written):')
    lines.append('    ' + '; '.join(f"{j['a']} = {j['b']} ({j['matches']}; {j['raw_matches']})" for j in gaining))
    log(f'  key_canonical: {len(rows)} rows for {len(done)} columns, {len(gaining)} joins')
    return {'key_canonical': (['source_column', 'form', 'source_value', 'key'], rows)}, lines


HEAD = ('DERIVED TABLES (database derived_db in db_config.yaml, SQLite file derived/derived.sqlite). They were computed '
        'from this dataset alone, before any question was read, by programs that were checked on the data. Each maps a '
        'value of a source column to what was read from it. They can be wrong where the program is: check what you use.\n')


def derive(name: str, root, joins: Sequence[Dict[str, Any]] = (), values: Optional[Callable[[str], List[Any]]] = None,
           log: Callable[[str], None] = print) -> Tuple[Dict[str, Tuple[List[str], List[tuple]]], str, Dict[str, Any]]:
    profile = xp.profile_dataset(name, root, log=lambda m: None)
    tables, lines = derive_values(profile, log)
    if joins and values is not None:
        kt, kl = derive_keys(joins, values, log); tables.update(kt); lines += kl
    readme = HEAD + '\n'.join(lines) + '\n' if lines else ''
    return tables, readme, {'dataset': name, 'tables': {t: len(r) for t, (_, r) in tables.items()}}


def write(tables: Dict[str, Tuple[List[str], List[tuple]]], readme: str, out_dir: Path) -> None:
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / 'derived.part'; tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    for t, (cols, rows) in tables.items():
        con.execute(f'CREATE TABLE "{t}" (' + ', '.join(f'"{c}"' for c in cols) + ')')
        con.executemany(f'INSERT INTO "{t}" VALUES (' + ', '.join('?' for _ in cols) + ')', rows)
        con.execute(f'CREATE INDEX "{t}_src" ON "{t}" (' + ', '.join(f'"{c}"' for c in cols[:3 if t == "key_canonical" else 1]) + ')')
        if t == 'key_canonical': con.execute('CREATE INDEX key_canonical_key ON key_canonical (source_column, form, key)')
    con.commit(); con.close()
    tmp.rename(out_dir / 'derived.sqlite')
    (out_dir / 'README.md').write_text(readme)
