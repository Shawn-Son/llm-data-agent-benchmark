"""Differential witnesses: the rows that separate several attempts at one question.

Each attempt comes with an evidence table: the rows its answer is computed from (written by re-running the attempt, see
the `evidence` condition of experiments/live_probe.py). The tables are written independently, so their column names,
column order and number formats differ. This module lines them up and compares them; nothing in it knows the question
or which attempt is right.

1. Column matching (`match_columns`). Two columns of two tables match by what they hold, then by their names: the
   score is the overlap of their normalised value sets (containment in the smaller set), plus a small bonus when the
   names share a token. Each column is matched at most once (best pairs first).
2. Key choice (`choose_key`). The key is the matched column (or pair of columns) that identifies rows in every table:
   it is close to unique in each table, and its values overlap across the tables. Among such columns the one with the
   highest uniqueness times overlap wins; text is preferred to numbers, which collide by chance.
3. Membership (`diff`). Every key value gets the set of attempts whose table holds it. The patterns other than "all
   attempts" are the separating rows (the witnesses). For keys held by several attempts, the matched value columns are
   compared: numbers within a relative tolerance, texts after normalising.
   Attempts often write their rows at different levels of detail (one row per sample against one row per site). Then
   no column identifies rows in every table, and `compare` falls back in two steps: the pairs of tables that do share
   a key are compared pair by pair; failing that, the distinct values of the best-matching column are compared
   (`entity_key`), which still shows which sites, years or names one attempt works on and another does not.
   `consensus` turns the membership into a vote per row: a row is kept when most attempts hold it, with the value
   most of them give. Attempts that each lose different rows can so yield a row set none of them had.
4. Sources (`find_sources`, `raw_records`). For the witnesses the raw records are looked up in the databases: the
   column whose values contain most of the key values is taken as the source of the key, and the witness rows are
   read from that table.
`report` writes the result as text for the adjudicating session.
"""
from __future__ import annotations
import csv, io, itertools, math, re, sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

MAX_ROWS = 20000
FLAG = re.compile(r'(?i)^(in_?answer|in_?final|selected|is_?answer|in_?top\w*)$')
NUM = re.compile(r'^[-+]?(\d[\d,]*\.?\d*|\.\d+)([eE][-+]?\d+)?%?$')


def norm(v) -> str:
    """A value as it is compared: case, surrounding space and number formatting do not count."""
    s = re.sub(r'\s+', ' ', str(v if v is not None else '')).strip().casefold()
    n = number(s)
    if n is not None and not re.match(r'^0\d', s): return repr(round(n, 6)) if n != int(n) else str(int(n))    # '12.0' = '12'; '007' stays a text
    return s.strip('"\'')


def number(v) -> Optional[float]:
    s = str(v if v is not None else '').strip().replace('$', '')
    if not s or not NUM.match(s): return None
    try: x = float(s.replace(',', '').rstrip('%'))
    except ValueError: return None
    return x if math.isfinite(x) else None


@dataclass
class Table:
    name: str
    columns: List[str]
    rows: List[Dict[str, str]]
    note: str = ''
    flag: Optional[str] = None                      # the in_answer column, when the table has one

    def values(self, col: str) -> List[str]: return [r.get(col, '') for r in self.rows]

    def numeric(self, col: str) -> bool:
        v = [x for x in self.values(col) if str(x).strip()]
        return bool(v) and sum(number(x) is not None for x in v) >= 0.9 * len(v)

    def uniqueness(self, cols: Sequence[str]) -> float:
        keys = [tuple(norm(r.get(c, '')) for c in cols) for r in self.rows]
        keys = [k for k in keys if any(k)]
        return len(set(keys)) / len(keys) if keys else 0.0


def read_table(name: str, source, max_rows: int = MAX_ROWS) -> Table:
    """An evidence table from a CSV file or its text. A table that cannot be read comes back empty, with the reason."""
    try:
        text = Path(source).read_text(errors='replace') if isinstance(source, Path) else str(source)
        text = text.lstrip('﻿')
        if not text.strip(): return Table(name, [], [], 'empty file')
        try: dialect = csv.Sniffer().sniff(text[:4000], delimiters=',;\t|')
        except csv.Error: dialect = csv.excel
        rd = csv.reader(io.StringIO(text), dialect)
        header = [h.strip() for h in next(rd)]
        header = [h or f'col{i + 1}' for i, h in enumerate(header)]
        rows, more = [], False
        for r in rd:
            if not any(x.strip() for x in r): continue
            if len(rows) >= max_rows: more = True; break
            rows.append({h: (r[i].strip() if i < len(r) else '') for i, h in enumerate(header)})
    except Exception as e:
        return Table(name, [], [], f'unreadable ({type(e).__name__})')
    flag = next((h for h in header if FLAG.match(h.replace(' ', '_'))), None)
    return Table(name, header, rows, f'only the first {max_rows} rows read' if more else '', flag)


# ------------------------------------------------------------------ 1. column matching

def _tokens(name: str) -> set:
    return {t for t in re.split(r'[^a-z0-9]+', re.sub(r'([a-z])([A-Z])', r'\1 \2', name).lower()) if t and t not in ('the', 'of', 'col')}


def column_score(a: Table, ca: str, b: Table, cb: str) -> float:
    """Overlap of the two columns' values (containment in the smaller distinct set), plus a bonus for a shared name."""
    va, vb = {norm(x) for x in a.values(ca)} - {''}, {norm(x) for x in b.values(cb)} - {''}
    if not va or not vb: return 0.0
    overlap = len(va & vb) / min(len(va), len(vb))
    ta, tb = _tokens(ca), _tokens(cb)
    name = 1.0 if ca.lower() == cb.lower() else (len(ta & tb) / len(ta | tb) if ta and tb else 0.0)
    return overlap + 0.25 * name


def match_columns(a: Table, b: Table, floor: float = 0.3) -> Dict[str, str]:
    """{column of a: column of b}; best pairs first, each column used once. Flag columns match each other only."""
    pairs = sorted(((column_score(a, ca, b, cb), ca, cb) for ca in a.columns for cb in b.columns
                    if ca != a.flag and cb != b.flag), reverse=True)
    out, used = {}, set()
    for s, ca, cb in pairs:
        if s < floor: break
        if ca in out or cb in used: continue
        out[ca] = cb; used.add(cb)
    return out


# ------------------------------------------------------------------ 2. key choice

@dataclass
class Key:
    columns: Dict[str, Tuple[str, ...]]          # table name -> its key columns, in the order of the reference table
    score: float
    why: str
    exact: bool = True                           # False: not a row key, only a column whose distinct values are compared


def choose_key(tables: List[Table], matches: Dict[str, Dict[str, str]]) -> Optional[Key]:
    """The matched column(s) that identify rows in every table. `matches[t.name]` maps the reference table's columns
    (tables[0]) to the columns of t. Single columns first; pairs when no single column is close to unique."""
    ref = tables[0]
    shared = [c for c in ref.columns if c != ref.flag and all(c in matches[t.name] for t in tables[1:])]
    per = lambda cols: {ref.name: cols, **{t.name: tuple(matches[t.name][c] for c in cols) for t in tables[1:]}}

    def rate(cols: Tuple[str, ...]):
        p = per(cols)
        uniq = min(t.uniqueness(p[t.name]) for t in tables)
        sets = [{tuple(norm(r.get(c, '')) for c in p[t.name]) for r in t.rows} for t in tables]
        pairs = [len(x & y) / min(len(x), len(y)) for x, y in itertools.combinations(sets, 2) if x and y]
        overlap = sum(pairs) / len(pairs) if pairs else 0.0
        numeric = all(t.numeric(c) for t in tables for c in p[t.name])
        measure = numeric and not all(_id_like(t, c) for t in tables for c in p[t.name])
        score = (uniq * (0.5 + 0.5 * overlap) + (0.0 if numeric else 0.1) - (0.3 if measure else 0.0)       # numbers collide by chance
                 - 0.02 * (len(cols) - 1) - 0.01 * min(ref.columns.index(c) for c in cols))                    # identifying columns come first
        return score, uniq, f'unique in {uniq:.0%} of rows, {overlap:.0%} of values shared'

    best = None
    for size in (1, 2):
        for cols in itertools.combinations(shared, size):
            score, uniq, why = rate(cols)
            if best is None or score > best[0]: best = (score, cols, why, uniq)
        if best and best[3] >= 0.98: break            # a single column already identifies the rows
    if best is None: return None
    return Key(per(best[1]), best[0], best[2])


def entity_key(tables: List[Table], matches: Dict[str, Dict[str, str]]) -> Optional[Key]:
    """For tables at different levels of detail: the matched column whose distinct values overlap most across the
    tables. It does not identify rows; its distinct values are what gets compared."""
    ref = tables[0]
    best = None
    for c in ref.columns:
        if c == ref.flag or not all(c in matches[t.name] for t in tables[1:]): continue
        p = {ref.name: (c,), **{t.name: (matches[t.name][c],) for t in tables[1:]}}
        if all(t.numeric(p[t.name][0]) and not _id_like(t, p[t.name][0]) for t in tables): continue          # a measure, not an entity
        sets = [{norm(x) for x in t.values(p[t.name][0])} - {''} for t in tables]
        pairs = [len(x & y) / min(len(x), len(y)) for x, y in itertools.combinations(sets, 2) if x and y]
        if not pairs or min(len(x) for x in sets) < 2: continue
        overlap = sum(pairs) / len(pairs)
        score = overlap + 0.02 * min(math.log10(max(len(x) for x in sets)), 3)             # among equals, the column with more values
        if best is None or score > best[0]: best = (score, p, overlap)
    if best is None or best[2] < 0.3: return None
    return Key(best[1], best[0], f'{best[2]:.0%} of its distinct values shared', exact=False)


def _id_like(t: Table, col: str) -> bool:
    """A numeric column that reads as an identifier: whole numbers, close to unique, or named as one."""
    if re.search(r'(?i)(^|_)(id|key|code|no|number|idx|index)$', col.strip()): return True
    v = [number(x) for x in t.values(col)]
    v = [x for x in v if x is not None]
    return bool(v) and all(x == int(x) for x in v) and len(set(v)) >= 0.98 * len(v) and len(v) > 5


# ------------------------------------------------------------------ 3. membership and value differences

@dataclass
class Diff:
    tables: List[Table]
    key: Optional[Key]
    matches: Dict[str, Dict[str, str]] = field(default_factory=dict)
    patterns: Dict[Tuple[str, ...], List[tuple]] = field(default_factory=dict)        # attempts holding the key -> keys
    rows: Dict[str, Dict[tuple, Dict[str, str]]] = field(default_factory=dict)        # table -> key -> first row
    value_diffs: List[dict] = field(default_factory=list)
    answer_sets: Dict[str, set] = field(default_factory=dict)                         # table -> keys with in_answer = 1
    measure: Optional[str] = None                                                     # reference column the rows are ranked by
    problem: str = ''

    @property
    def witnesses(self) -> int:
        return sum(len(v) for p, v in self.patterns.items() if len(p) < len(self.tables))


def _truthy(v) -> bool: return norm(v) in ('1', 'true', 'yes', 'y', 't')


def diff(tables: List[Table], tol: float = 1e-6) -> Diff:
    """Line the tables up on a common key and compare them. Tables without rows are left out and named in `problem`."""
    usable = [t for t in tables if t.rows]
    if len(usable) < 2:
        return Diff(tables, None, problem='fewer than two attempts have evidence rows: ' + ', '.join(f'{t.name} ({t.note or "no rows"})' for t in tables if not t.rows))
    ref = max(usable, key=lambda t: len(t.columns))          # the widest table is the reference: its columns name the others'
    usable = [ref] + [t for t in usable if t is not ref]
    matches = {t.name: match_columns(ref, t) for t in usable[1:]}
    key = choose_key(usable, matches)
    d = Diff(usable, key, matches)
    missing = [t.name for t in tables if not t.rows]
    if missing: d.problem = 'no evidence rows for ' + ', '.join(missing)
    if key is None or key.score < 0.45:
        key = d.key = entity_key(usable, matches)
        if key is None:
            d.problem = (d.problem + '; ' if d.problem else '') + 'the tables share no column that identifies their rows'
            return d
    cut = [t.name for t in usable if len(t.rows) >= MAX_ROWS]
    if cut: d.problem = (d.problem + '; ' if d.problem else '') + f"the table of {', '.join(cut)} stops at {MAX_ROWS} rows, so rows listed as missing from it may lie beyond the cut"
    for t in usable:
        d.rows[t.name] = {}
        for r in t.rows:
            k = tuple(norm(r.get(c, '')) for c in key.columns[t.name])
            if any(k): d.rows[t.name].setdefault(k, r)
        if t.flag: d.answer_sets[t.name] = {tuple(norm(r.get(c, '')) for c in key.columns[t.name]) for r in t.rows if _truthy(r.get(t.flag))}
    member = defaultdict(list)
    for k in set().union(*(d.rows[t.name] for t in usable)):
        member[tuple(t.name for t in usable if k in d.rows[t.name])].append(k)
    d.patterns = dict(member)
    # value columns: matched in every table and not part of the key
    values = [c for c in ref.columns if c not in key.columns[ref.name] and c != ref.flag and all(c in matches[t.name] for t in usable[1:])]
    numeric = [c for c in values if all(t.numeric(c if t is ref else matches[t.name][c]) for t in usable)]
    d.measure = numeric[-1] if numeric else next((c for c in ref.columns if c not in key.columns[ref.name] and ref.numeric(c)), None)
    col = lambda t, c: c if t is ref else matches[t.name][c]
    for k in set().union(*(set(d.rows[t.name]) for t in usable)) if key.exact else ():
        held = [t for t in usable if k in d.rows[t.name]]
        if len(held) < 2: continue
        for c in values:
            raw = {t.name: d.rows[t.name][k].get(col(t, c), '') for t in held}
            nums = {n: number(v) for n, v in raw.items()}
            if all(x is not None for x in nums.values()):
                lo, hi = min(nums.values()), max(nums.values())
                same = hi - lo <= tol * max(abs(hi), abs(lo), 1e-12) or hi == lo
            else: same = len({norm(v) for v in raw.values()}) == 1
            if not same: d.value_diffs.append({'key': k, 'column': c, 'values': raw})
    return d


def compare(tables: List[Table]) -> List[Diff]:
    """The comparisons that can be made: all attempts on one row key; else every pair that shares a row key; else the
    distinct values of the best-matching column (or a Diff that only says why nothing could be lined up)."""
    d = diff(tables)
    usable = [t for t in tables if t.rows]
    if len(usable) < 3 or (d.key is not None and d.key.exact): return [d]
    pairs = [diff([x, y]) for x, y in itertools.combinations(usable, 2)]
    good = [p for p in pairs if p.key is not None and p.key.exact]
    if not good: return [d]
    left = [t.name for t in usable if not any(t in p.tables for p in good)]
    if left:
        for p in good: p.problem = (p.problem + '; ' if p.problem else '') + f"the rows of {', '.join(left)} could not be lined up with the others (another level of detail)"
    return good


def _vote(values: List[str], tol: float = 1e-6) -> str:
    """The value most attempts give for one cell: the most frequent (compared as `norm`), else the median of numbers,
    else the first."""
    values = [v for v in values if str(v).strip()]
    if not values: return ''
    count = Counter(norm(v) for v in values)
    top, n = count.most_common(1)[0]
    if n > len(values) / 2 or len(count) == 1: return next(v for v in values if norm(v) == top)
    nums = [number(v) for v in values]
    if all(x is not None for x in nums):
        mid = sorted(nums)[len(nums) // 2] if len(nums) % 2 else None
        if mid is not None: return next(v for v, x in zip(values, nums) if x == mid)
    return values[0]


def consensus(d: Diff) -> Optional[Tuple[Table, dict]]:
    """The row set by majority vote over the attempts: every key that more than half of the attempts hold, each cell
    with the value most of its holders give. Needs one row key shared by at least three complete tables. Returns the
    table (the reference table's columns plus `held_by`) and counts {votes: rows, 'dropped': rows held by a minority}."""
    if d.key is None or not d.key.exact or len(d.tables) < 3 or any(len(t.rows) >= MAX_ROWS for t in d.tables): return None
    ref, need = d.tables[0], len(d.tables) // 2 + 1
    col = lambda t, c: c if t is ref else d.matches[t.name].get(c)
    cols = [c for c in ref.columns if c != ref.flag]
    rows, stats = [], Counter()
    order = {k: i for i, k in enumerate(d.rows[ref.name])}
    for pattern, keys in d.patterns.items():
        if len(pattern) < need: stats['dropped'] += len(keys); continue
        stats[str(len(pattern))] += len(keys)
        holders = [t for t in d.tables if t.name in pattern]
        for k in keys:
            r = {c: _vote([d.rows[t.name][k].get(col(t, c), '') for t in holders if col(t, c)]) for c in cols}
            r['held_by'] = ''.join(sorted(pattern))
            rows.append((order.get(k, len(order)), k, r))
    rows.sort(key=lambda x: (x[0], x[1]))
    return Table('consensus', cols + ['held_by'], [r for _, _, r in rows]), dict(stats)


def to_csv(t: Table) -> str:
    out = io.StringIO(); w = csv.writer(out, lineterminator='\n')
    w.writerow(t.columns)
    for r in t.rows: w.writerow([r.get(c, '') for c in t.columns])
    return out.getvalue()


# ------------------------------------------------------------------ 4. raw records

def find_sources(databases: Dict[str, str], keys: Sequence[str], sample: int = 40, max_tables: int = 60, seconds: float = 90.0, per_query: float = 8.0) -> List[dict]:
    """Columns of the SQLite/DuckDB databases that hold the key values: [{db, table, column, hits, of}] by hits.
    `databases`: {alias: path}. One query per column on a sample of the keys; a query that runs longer than `per_query`
    seconds is given up (very large tables), and the whole search stops after `seconds`."""
    import time
    probe = [k for k in dict.fromkeys(keys) if k and number(k) is None][:sample] or [k for k in dict.fromkeys(keys) if k][:sample]
    if not probe: return []
    found, t0 = [], time.time()
    for alias, path in databases.items():
        try: con, kind = _open(path)
        except Exception: continue
        try:
            for table, cols in _schema(con, kind)[:max_tables]:
                for c in cols:
                    if time.time() - t0 > seconds: return sorted(found, key=lambda f: -f['hits'])
                    marks = ','.join('?' * len(probe))
                    cast = f'CAST("{c}" AS VARCHAR)' if kind == 'duckdb' else f'"{c}"'
                    if kind == 'sqlite':
                        start = time.time(); con.set_progress_handler(lambda: time.time() - start > per_query, 20000)
                    try: n = con.execute(f'SELECT COUNT(DISTINCT lower(trim({cast}))) FROM "{table}" WHERE lower(trim({cast})) IN ({marks})', probe).fetchone()[0]
                    except Exception: continue
                    if n: found.append({'db': alias, 'path': path, 'kind': kind, 'table': table, 'column': c, 'hits': n, 'of': len(probe)})
        finally: con.close()
    return sorted(found, key=lambda f: -f['hits'])


def _open(path: str):
    head = open(path, 'rb').read(16)
    if head.startswith(b'SQLite format 3'):
        return sqlite3.connect(f'file:{path}?mode=ro', uri=True), 'sqlite'
    import duckdb
    return duckdb.connect(path, read_only=True), 'duckdb'


def _schema(con, kind: str) -> List[Tuple[str, List[str]]]:
    if kind == 'sqlite':
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return [(n, [c[1] for c in con.execute(f'PRAGMA table_info("{n}")')]) for n in names]
    out = defaultdict(list)
    for t, c in con.execute("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema NOT IN ('information_schema','pg_catalog') ORDER BY table_name, ordinal_position").fetchall():
        out[t].append(c)
    return list(out.items())


def raw_records(source: dict, keys: Sequence[str], per_key: int = 2, width: int = 260) -> Dict[str, List[dict]]:
    """The rows of the source table for each key (values cut to `width` characters)."""
    out = {}
    try: con, kind = _open(source['path'])
    except Exception: return out
    try:
        t, c = source['table'], source['column']
        cast = f'CAST("{c}" AS VARCHAR)' if kind == 'duckdb' else f'"{c}"'
        for k in keys:
            try:
                cur = con.execute(f'SELECT * FROM "{t}" WHERE lower(trim({cast})) = ? LIMIT {per_key}', [k])
                names = [x[0] for x in cur.description]
                rows = [{n: _cut(v, width) for n, v in zip(names, r)} for r in cur.fetchall()]
            except Exception: continue
            if rows: out[k] = rows
    finally: con.close()
    return out


def _cut(v, width: int) -> str:
    s = re.sub(r'\s+', ' ', str(v)) if v is not None else ''
    return s if len(s) <= width else s[:width] + f'... [{len(s)} characters]'


# ------------------------------------------------------------------ report

def _show(k: tuple) -> str: return ' | '.join(k)


def _rank(d: Diff, keys: List[tuple], names: Tuple[str, ...]) -> List[tuple]:
    """Witnesses that matter first: rows marked as part of an answer, then by the measure (largest first)."""
    ref = d.tables[0]

    def weight(k):
        flagged = any(k in d.answer_sets.get(n, ()) for n in names)
        m = None
        if d.measure:
            for n in names:
                t = next(t for t in d.tables if t.name == n)
                c = d.measure if t is ref else d.matches[n].get(d.measure)
                m = number(d.rows[n][k].get(c, '')) if c else None
                if m is not None: break
        return (not flagged, -(m if m is not None else float('-inf')), k)
    return sorted(keys, key=weight)


def report(d: Diff, databases: Optional[Dict[str, str]] = None, notes: Optional[Dict[str, str]] = None, per_pattern: int = 6, limit: int = 9000) -> str:
    """The comparison as text. `notes`: per attempt, what its re-run said (reproduced or not)."""
    names = [t.name for t in d.tables]
    L = ['Evidence rows per attempt: ' + '; '.join(f"{t.name}: {len(t.rows)} rows, columns {', '.join(t.columns[:8])}" + (f' ({t.note})' if t.note else '') for t in d.tables) + '.']
    for n, text in (notes or {}).items():
        if text: L.append(f'Re-run of {n}: {text}')
    if d.problem: L.append('Note: ' + d.problem + '.')
    if d.key is None:
        L.append('The row sets could not be lined up, so no row-level comparison was made. Compare the attempts from their steps.')
        return '\n'.join(L)
    unit = 'rows' if d.key.exact else 'values'
    if d.key.exact: L.append('Rows are matched on ' + ' = '.join(f"{n}.{'+'.join(d.key.columns[n])}" for n in names) + f' ({d.key.why}).')
    else: L.append('The attempts wrote their rows at different levels of detail, so rows cannot be matched one to one. Compared instead: the '
                   'distinct values of ' + ' = '.join(f"{n}.{d.key.columns[n][0]}" for n in names) + f' ({d.key.why}).')
    total = sum(len(v) for v in d.patterns.values())
    L.append(f'{total} distinct ' + ('keys' if d.key.exact else 'values') + f' over all attempts. Who has which {unit}:')
    for p, keys in sorted(d.patterns.items(), key=lambda x: (-len(x[0]), -len(x[1]))):
        who = 'all of ' + ', '.join(p) if len(p) == len(names) else ('only ' + p[0] if len(p) == 1 else ' and '.join(p) + ', not ' + ', '.join(n for n in names if n not in p))
        L.append(f'  {who}: {len(keys)} {unit}')
    if d.answer_sets:
        sets = {n: s for n, s in d.answer_sets.items() if s}
        if len(sets) >= 2:
            every = set.intersection(*sets.values())
            L.append('Rows marked as part of the final answer: ' + '; '.join(f'{n}: {len(s)}' for n, s in sets.items()) + f'; {len(every)} are marked by all of them.')
            for n, s in sets.items():
                extra = sorted(s - every)[:per_pattern]
                if extra: L.append(f'  in the answer of {n} but not of every attempt: ' + '; '.join(_show(k) for k in extra))
    witnesses = []
    if d.witnesses == 0: L.append(f'No {unit[:-1]} is held by some attempts and not by others: the attempts work on the same {unit}.')
    else:
        L.append(f'SEPARATING {unit.upper()} ({d.witnesses} in total; the first {per_pattern} of each group, answer rows and largest values first):')
        for p, keys in sorted(d.patterns.items(), key=lambda x: (-len(x[0]), -len(x[1]))):
            if len(p) == len(names): continue
            L.append(f"  held by {', '.join(p)}; missing from {', '.join(n for n in names if n not in p)}:")
            for i, k in enumerate(_rank(d, keys, p)[:per_pattern]):
                r = d.rows[p[0]][k]
                rest = '; '.join(f'{c}={_cut(v, 40)}' for c, v in r.items() if c not in d.key.columns[p[0]] and str(v).strip())[:170]
                L.append(f'    {_show(k)}' + (f'  [{rest}]' if rest else ''))
                if i < 2: witnesses.append(k)             # raw records: the first two rows of every group
    if d.value_diffs:
        by = Counter(v['column'] for v in d.value_diffs)
        L.append(f'SAME ROW, DIFFERENT VALUE ({len(d.value_diffs)} cells; by column: ' + ', '.join(f'{c}: {n}' for c, n in by.most_common(5)) + '). Examples:')
        seen = Counter()
        for v in sorted(d.value_diffs, key=lambda v: (v['column'], v['key'])):
            if seen[v['column']] >= 5: continue
            seen[v['column']] += 1
            L.append(f"    {_show(v['key'])}, {v['column']}: " + '; '.join(f'{n}={_cut(x, 50)}' for n, x in v['values'].items()))
            if seen[v['column']] <= 2: witnesses.append(v['key'])
    elif d.key.exact: L.append('For rows held by several attempts, the matched value columns agree.')
    if databases and witnesses:
        ref_keys = [k[0] for ks in d.patterns.values() for k in ks]
        src = find_sources(databases, ref_keys)
        if src:
            s = src[0]
            L.append(f"RAW RECORDS of the rows above, from {s['db']}.{s['table']} (its column {s['column']} holds {s['hits']} of {s['of']} sampled key values):")
            recs = raw_records(s, [k[0] for k in dict.fromkeys(witnesses)][:12], width=180)
            for k, rows in recs.items():
                for r in rows[:1]: L.append(f'    {k}: ' + '; '.join(f'{c}={v}' for c, v in r.items() if v != ''))
            if not recs: L.append('    (none of these rows was found there)')
        else: L.append('The key values were not found as they are in any database column, so no raw records are shown.')
    text = '\n'.join(L)
    return text if len(text) <= limit else text[:limit] + '\n[report cut here]'


def report_all(diffs: List[Diff], databases: Optional[Dict[str, str]] = None, notes: Optional[Dict[str, str]] = None, limit: int = 9000) -> str:
    """One text for all comparisons of a question (`compare`): one section per comparison."""
    if len(diffs) == 1: return report(diffs[0], databases, notes, limit=limit)
    parts = ['No single key lines up all attempts, so the attempts are compared in pairs.']
    for d in diffs:
        names = sorted(t.name for t in d.tables)
        parts.append(f"--- {' and '.join(names)} ---\n" + report(d, databases, {n: v for n, v in (notes or {}).items() if n in names}, per_pattern=4, limit=limit // len(diffs)))
    return '\n\n'.join(parts)
