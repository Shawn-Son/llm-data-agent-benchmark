"""Metamorphic test of an attempt's program: rewrite values of the data into another written form that the same column
already uses, and run the program again. The meaning of the data does not change, so a correct answer must not change;
a program whose answer changes reads the column in a way that depends on how a value happens to be written.

Only rewrites that lose nothing are made, and only between forms that the column itself holds, so a program that handles
the column as it is must handle the rewritten column too:
  dates    a column with dates in two or more of the FORMATS below: every value moves to the next format the column
           uses (a value is left alone when the target format cannot hold it, e.g. seconds in a format without seconds)
  variants a column in which one value is written with different case or spacing ('MIT', 'mit ', 'Mit'): the two most
           frequent writings of each such value change places
`plan` finds the columns (from a sample), `mutate_value` rewrites one value, `mutate_sqlite` / `mutate_duckdb` write a
rewritten copy of a database file. Nothing here knows a question or an answer.
"""
from __future__ import annotations
import datetime as dt, re, shutil, sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

# (name, regex, strptime format, has a time, has seconds)
FORMATS = [
    ('iso seconds', r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}', '%Y-%m-%d %H:%M:%S', True, True),
    ('iso T seconds', r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}', '%Y-%m-%dT%H:%M:%S', True, True),
    ('iso date', r'\d{4}-\d{2}-\d{2}', '%Y-%m-%d', False, False),
    ('slash ymd', r'\d{4}/\d{2}/\d{2}', '%Y/%m/%d', False, False),
    ('month d, y at h:m am', r'[A-Z][a-z]+ \d{2}, \d{4} at \d{2}:\d{2} [AP]M', '%B %d, %Y at %I:%M %p', True, False),
    ('d mon y, h:m', r'\d{2} [A-Z][a-z]{2} \d{4}, \d{2}:\d{2}', '%d %b %Y, %H:%M', True, False),
    ('month d, y', r'[A-Z][a-z]+ \d{2}, \d{4}', '%B %d, %Y', False, False),
    ('mon d, y', r'[A-Z][a-z]{2} \d{2}, \d{4}', '%b %d, %Y', False, False),
    ('d month y', r'\d{2} [A-Z][a-z]+ \d{4}', '%d %B %Y', False, False),
    ('d mon y', r'\d{2} [A-Z][a-z]{2} \d{4}', '%d %b %Y', False, False),
]
_RX = [(n, re.compile('^' + rx + '$'), f, t, s) for n, rx, f, t, s in FORMATS]


def date_format(v) -> Optional[Tuple[int, dt.datetime]]:
    """(index into FORMATS, the moment) when the value is written exactly in one of the formats."""
    if not isinstance(v, str): return None
    for i, (_, rx, f, _, _) in enumerate(_RX):
        if rx.match(v):
            try: d = dt.datetime.strptime(v, f)
            except ValueError: continue
            if d.strftime(f) == v: return i, d            # written exactly as the format writes it: the rewrite can be undone
    return None


def _key(v: str) -> str: return re.sub(r'\s+', ' ', v).strip().casefold()


@dataclass
class ColumnPlan:
    kind: str                                   # 'dates' or 'variants'
    formats: List[int] = field(default_factory=list)          # dates: the formats the column uses, most frequent first
    swap: Dict[str, str] = field(default_factory=dict)        # variants: writing -> the writing it changes places with
    share: float = 0.0                          # share of the sampled values the rewrite touches
    example: Tuple[str, str] = ('', '')


def plan_column(values: Sequence, min_share: float = 0.05, min_count: int = 3) -> Optional[ColumnPlan]:
    """What can be rewritten in a column, from a sample of its values (None: nothing)."""
    vals = [v for v in values if isinstance(v, str) and v.strip()]
    if len(vals) < 20: return None
    fm = Counter()
    for v in vals:
        r = date_format(v)
        if r: fm[r[0]] += 1
    used = [i for i, n in fm.most_common() if n >= max(min_count, min_share * len(vals))]
    if len(used) >= 2 and sum(fm[i] for i in used) >= 0.5 * len(vals):
        p = ColumnPlan('dates', used)
        ex = next(((v, mutate_value(v, p)) for v in vals if mutate_value(v, p) != v), None)
        if ex:
            p.example = ex; p.share = sum(mutate_value(v, p) != v for v in vals) / len(vals)
            return p
    groups = defaultdict(Counter)
    for v in vals: groups[_key(v)][v] += 1
    swap = {}
    for k, c in groups.items():
        if len(c) < 2: continue
        (a, na), (b, nb) = c.most_common(2)
        if nb >= min_count: swap[a] = b; swap[b] = a
    if swap:
        touched = sum(v in swap for v in vals) / len(vals)
        if touched >= min_share:
            a = next(iter(swap))
            return ColumnPlan('variants', swap=swap, share=touched, example=(a, swap[a]))
    return None


def mutate_value(v, p: ColumnPlan):
    """The value in its other written form (unchanged when the plan does not apply to it or the rewrite would lose something)."""
    if not isinstance(v, str): return v
    if p.kind == 'variants': return p.swap.get(v, v)
    r = date_format(v)
    if r is None or r[0] not in p.formats: return v
    i, d = r
    for step in range(1, len(p.formats)):                         # the next format of the column that can hold this moment
        j = p.formats[(p.formats.index(i) + step) % len(p.formats)]
        _, _, f, has_time, has_sec = _RX[j]
        if (d.hour or d.minute or d.second) and not has_time: continue
        if d.second and not has_sec: continue
        if not _RX[i][3] and has_time: continue                    # a plain date does not become a moment at midnight
        return d.strftime(f)
    return v


def _text_columns_sqlite(con) -> List[Tuple[str, str]]:
    out = []
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        for c in con.execute(f'PRAGMA table_info("{t}")').fetchall(): out.append((t, c[1]))
    return out


def plan_sqlite(path: str, sample: int = 4000) -> Dict[Tuple[str, str], ColumnPlan]:
    con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    plans = {}
    try:
        for t, c in _text_columns_sqlite(con):
            try: vals = [r[0] for r in con.execute(f'SELECT "{c}" FROM "{t}" WHERE typeof("{c}") = \'text\' LIMIT {sample}')]
            except sqlite3.Error: continue
            p = plan_column(vals)
            if p: plans[(t, c)] = p
    finally: con.close()
    return plans


def plan_duckdb(path: str, sample: int = 4000) -> Dict[Tuple[str, str], ColumnPlan]:
    import duckdb
    con = duckdb.connect(path, read_only=True)
    plans = {}
    try:
        cols = con.execute("SELECT table_name, column_name FROM information_schema.columns WHERE data_type IN ('VARCHAR', 'TEXT') AND table_schema NOT IN ('information_schema','pg_catalog')").fetchall()
        for t, c in cols:
            try: vals = [r[0] for r in con.execute(f'SELECT "{c}" FROM "{t}" WHERE "{c}" IS NOT NULL LIMIT {sample}').fetchall()]
            except Exception: continue
            p = plan_column(vals)
            if p: plans[(t, c)] = p
    finally: con.close()
    return plans


def is_sqlite(path: str) -> bool:
    with open(path, 'rb') as f: return f.read(16).startswith(b'SQLite format 3')


def plan(path: str) -> Dict[Tuple[str, str], ColumnPlan]:
    return plan_sqlite(path) if is_sqlite(path) else plan_duckdb(path)


def mutate(src: str, dst: str, plans: Dict[Tuple[str, str], ColumnPlan]) -> Dict[str, int]:
    """Copy the database file and rewrite the planned columns in the copy. Returns the rows changed per 'table.column'."""
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    changed = {}
    if is_sqlite(src):
        con = sqlite3.connect(dst)
        try:
            for (t, c), p in plans.items():
                con.create_function('dabmut', 1, lambda v, p=p: mutate_value(v, p), deterministic=True)
                cur = con.execute(f'UPDATE "{t}" SET "{c}" = dabmut("{c}") WHERE typeof("{c}") = \'text\' AND dabmut("{c}") <> "{c}"')
                changed[f'{t}.{c}'] = cur.rowcount
            con.commit()
        finally: con.close()
    else:
        import duckdb
        con = duckdb.connect(dst)
        try:
            for (t, c), p in plans.items():
                distinct = [r[0] for r in con.execute(f'SELECT DISTINCT "{c}" FROM "{t}" WHERE "{c}" IS NOT NULL').fetchall()]
                pairs = [(v, mutate_value(v, p)) for v in distinct]
                pairs = [(a, b) for a, b in pairs if a != b]
                if not pairs: changed[f'{t}.{c}'] = 0; continue
                con.execute('CREATE OR REPLACE TEMP TABLE dabmut_map (a VARCHAR, b VARCHAR)')
                con.executemany('INSERT INTO dabmut_map VALUES (?, ?)', pairs)
                n = con.execute(f'SELECT COUNT(*) FROM "{t}" WHERE "{c}" IN (SELECT a FROM dabmut_map)').fetchone()[0]
                con.execute(f'UPDATE "{t}" SET "{c}" = m.b FROM dabmut_map m WHERE "{t}"."{c}" = m.a')
                changed[f'{t}.{c}'] = n
        finally: con.close()
    return changed
