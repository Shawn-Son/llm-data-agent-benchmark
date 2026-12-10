"""DER step 1: profile the text columns of a dataset and pick candidate columns (spec Sec. 2.3, DER step 1).

A column is a candidate when, on a seeded sample of at most `sample` non-null values,
  (a) number_in_text: >= 30% of values hold a number inside other text and the mean length is > 15,
  (b) join_key:       its distinct-value overlap with another table's column rises by >= 10 points after
                      P2's normalization (dabcheck.probes.norm.key_norm); a match of a formatted number ('7.5' -> '75')
                      does not count, and a JSON-list column is not a partner (both gave junk keys in the first run),
  (c) date_text:      >= 30% of values parse as dates but fewer than 90% are ISO.
Only the dataset's databases are read (DABDataset); no description, hint, question or answer file.
"""
from __future__ import annotations
import random, re
from collections import Counter, defaultdict, namedtuple
from dataclasses import dataclass
from typing import Any, Dict, Iterator, List, Optional, Tuple

from ..dabdata import DABDataset
from ..probes.norm import key_norm

POOL_ROWS = 20000          # rows read per table for profiling (the sample is drawn from these)
MAX_KEY_LEN = 64           # a join key is short: mean length of the sampled values
MIN_KEY_DISTINCT = 20      # a join key has at least this many distinct sampled values
NUMBER_SHARE, NUMBER_MEAN_LEN = 0.30, 15
DATE_SHARE, ISO_SHARE = 0.30, 0.90
KEY_RISE = 0.10
MAX_POSTINGS = 50        # see candidates(): values shared by more columns are not used for key matching


@dataclass(frozen=True)
class Candidate:
    alias: str
    table: str
    column: str
    kind: str                         # 'number_in_text' | 'join_key' | 'date_text'
    partner: Optional[tuple] = None   # (alias, table, column) of the other side of a join key
    score: float = 0.0                # share (a, c) or overlap rise (b), for ordering

    @property
    def ref(self) -> str: return f'{self.alias}.{self.table}.{self.column}'


# ---------------------------------------------------------------- value tests

_ISO = re.compile(r'^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$')
_MON = r'(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?'
_TIME = r'(?:[ T,]+(?:at\s+)?\d{1,2}:\d{2}(?::\d{2})?(?:\s*[ap]\.?m\.?)?(?:\s*[a-z]{2,4})?)?'
_DATES = [re.compile(p + _TIME + r'$', re.I) for p in (
    r'^\d{4}-\d{1,2}-\d{1,2}',
    r'^\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}',
    r'^\d{4}[/.]\d{1,2}[/.]\d{1,2}',
    r'^(?:[a-z]+day,?\s+)?' + _MON + r'\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}',
    r'^(?:[a-z]+day,?\s+)?\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?' + _MON + r',?\s+\d{4}',
    r'^' + _MON + r',?\s+\d{4}',
    r'^\d{4}\s*' + _MON + r'\s*\d{1,2}',
)]
_YMD8 = re.compile(r'^(19|20)\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])$')


def is_iso(v: str) -> bool: return bool(_ISO.match(v.strip()))


def is_date(v: str) -> bool:
    s = v.strip()
    if len(s) < 6 or len(s) > 40: return False
    return is_iso(s) or bool(_YMD8.match(s)) or any(p.match(s) for p in _DATES)


def has_number_in_text(v: str) -> bool:
    """A number inside other text: a digit, a letter and whitespace (words, not an id, hash or url), not an ISO date."""
    s = v.strip()
    return (any(ch.isdigit() for ch in s) and any(ch.isalpha() for ch in s) and any(ch.isspace() for ch in s)
            and not is_iso(s) and not s.lower().startswith(('http://', 'https://', 'www.')))


_NUMBERLIKE = re.compile(r'[\s\d.,:;+\-/%$#()]*')


def key_match_counts(v: str) -> bool:
    """A normalized match of source value v counts as a key match unless v is a formatted number ('7.5', '(#1.66)',
    '3:45'): normalization would turn those into other numbers. Digits with leading zeros ('00042') do count."""
    s = v.strip()
    return s.isdigit() or not _NUMBERLIKE.fullmatch(s)


def looks_like_container(values) -> bool:
    """JSON lists / objects (a column of id lists is not a key partner)."""
    vals = [str(v).lstrip() for v in values][:200]
    return bool(vals) and sum(1 for v in vals if v[:1] in ('[', '{')) >= 0.5 * len(vals)


# ---------------------------------------------------------------- reading the dataset

_DUCK: Dict[tuple, Any] = {}


def _query(ds: DABDataset, alias: str, sql: str) -> List[tuple]:
    """ds.query, with one read-only duckdb connection kept per database (DABDataset opens one per call, about a
    second each on stockmarket's 2,753-table file)."""
    if ds.kind(alias) != 'duckdb': return ds.query(alias, sql)
    key = (str(ds.path(alias)),)
    if key not in _DUCK:
        import duckdb
        _DUCK[key] = duckdb.connect(key[0], read_only=True)
    return _DUCK[key].execute(sql).fetchall()


def close_connections():
    for con in _DUCK.values():
        try: con.close()
        except Exception: pass
    _DUCK.clear()

def tables(ds: DABDataset, alias: str) -> List[str]:
    k = ds.kind(alias)
    if k in ('sqlite', 'postgres'):
        return [r[0] for r in _query(ds, alias, "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    if k == 'duckdb':
        return [r[0] for r in _query(ds, alias, "SELECT table_name FROM information_schema.tables WHERE table_type='BASE TABLE' ORDER BY table_name")]
    if k == 'mongo':
        return sorted({p.stem for p in ds.path(alias).rglob('*.bson')})
    return []


def table_columns(ds: DABDataset, alias: str, table: str) -> List[str]:
    k = ds.kind(alias)
    if k in ('sqlite', 'postgres'): return [r[1] for r in _query(ds, alias, f'PRAGMA table_info("{table}")')]
    if k == 'duckdb':
        return [r[0] for r in _query(ds, alias, f"SELECT column_name FROM information_schema.columns WHERE table_name='{table}' ORDER BY ordinal_position")]
    seen: Dict[str, None] = {}
    for i, d in enumerate(ds.documents(alias, table)):
        for key in d: seen.setdefault(key, None)
        if i >= 2000: break
    return list(seen)


def key_column(ds: DABDataset, alias: str, table: str, cols: List[str]) -> Optional[str]:
    """The column the agent can join a derived row back on: a declared sqlite primary key, else the first column
    named id / *_id / *Id, else mongo's _id."""
    if ds.kind(alias) == 'sqlite':
        pk = [r[1] for r in _query(ds, alias, f'PRAGMA table_info("{table}")') if r[5]]
        if len(pk) == 1: return pk[0]
    for c in cols:
        if c != '_id' and (c.lower() == 'id' or c.lower().endswith('_id') or c.endswith('Id') or c.endswith('ID')): return c
    return '_id' if '_id' in cols else None


def _scalar(v: Any) -> Any:
    if v is None or isinstance(v, (str, int, float, bool)): return v
    return None   # nested documents, arrays, bytes, dates: not text columns


def pool_rows(ds: DABDataset, alias: str, table: str, cols: List[str], n: int = POOL_ROWS) -> List[Dict[str, Any]]:
    if ds.kind(alias) == 'mongo':
        out = []
        for i, d in enumerate(ds.documents(alias, table)):
            if i >= n: break
            out.append({c: _scalar(d.get(c)) for c in cols})
        return out
    sel = ', '.join(f'"{c}"' for c in cols)
    return [dict(zip(cols, r)) for r in _query(ds, alias, f'SELECT {sel} FROM "{table}" LIMIT {int(n)}')]


def column_rows(ds: DABDataset, alias: str, table: str, column: str,
                key: Optional[str] = None) -> Iterator[Tuple[Any, Any, str]]:
    """(source_row_id, source_key, value) for every row whose value is a non-empty string. The row id is the sqlite /
    duckdb rowid, the row's position in the pg_dump (1-based) for postgres, and str(_id) for mongo."""
    if ds.kind(alias) == 'mongo':
        for d in ds.documents(alias, table):
            v = d.get(column)
            if isinstance(v, str) and v.strip():
                yield str(d.get('_id')), (str(d.get(key)) if key and d.get(key) is not None else None), v
        return
    kc = f', "{key}"' if key else ', NULL'
    for rid, k, v in _query(ds, alias, f'SELECT rowid{kc}, "{column}" FROM "{table}"'):
        if isinstance(v, str) and v.strip(): yield rid, k, v


# ---------------------------------------------------------------- candidates

_Col = namedtuple('_Col', 'alias table column sample raw normed text mean_len')


def _profile(ds: DABDataset, sample: int, seed: int) -> List[_Col]:
    out = []
    for alias in ds.clients:
        for t in tables(ds, alias):
            cols = table_columns(ds, alias, t)
            if not cols: continue
            rows = pool_rows(ds, alias, t, cols)
            for c in cols:
                vals = [r[c] for r in rows if r[c] is not None and not isinstance(r[c], bool)]
                if not vals: continue
                strs = [v for v in vals if isinstance(v, str) and v.strip()]
                text = len(strs) >= 0.5 * len(vals)
                pool = strs if text else [v for v in vals if isinstance(v, int)]
                if not pool: continue
                rng = random.Random(f'{seed}:{alias}:{t}:{c}')
                smp = rng.sample(pool, sample) if len(pool) > sample else list(pool)
                mean_len = sum(len(str(v)) for v in smp) / len(smp)
                short = mean_len <= MAX_KEY_LEN
                raw = {str(v) for v in pool} if short else set()
                normed = {key_norm(v) for v in pool} - {''} if short else set()
                out.append(_Col(alias, t, c, smp, raw, normed, text, mean_len))
    return out


def candidates(ds: DABDataset, sample: int = 2000, seed: int = 0) -> List[Candidate]:
    cols = _profile(ds, sample, seed)
    found: List[Candidate] = []
    for col in cols:
        if not col.text: continue
        n = len(col.sample)
        dates = sum(1 for v in col.sample if is_date(v)) / n
        iso = sum(1 for v in col.sample if is_iso(v)) / n
        if dates >= DATE_SHARE and iso < ISO_SHARE:
            found.append(Candidate(col.alias, col.table, col.column, 'date_text', None, round(dates, 4))); continue
        nums = sum(1 for v in col.sample if has_number_in_text(v)) / n
        if nums >= NUMBER_SHARE and col.mean_len > NUMBER_MEAN_LEN:
            found.append(Candidate(col.alias, col.table, col.column, 'number_in_text', None, round(nums, 4)))
    # (b) join keys: overlap of A's distinct sampled values with B's pool, raw vs normalized; one candidate per pair.
    # Inverted indexes (value -> columns holding it); a value held by more than MAX_POSTINGS columns (dates shared by
    # thousands of per-ticker tables, 'yes'/'no', ...) says nothing about which column is A's partner and is skipped.
    best: Dict[frozenset, Candidate] = {}
    keys = [c for c in cols if c.mean_len <= MAX_KEY_LEN and len(c.raw) >= MIN_KEY_DISTINCT and not looks_like_container(c.sample)]
    raw_ix: Dict[str, List[int]] = defaultdict(list); norm_ix: Dict[str, List[int]] = defaultdict(list)
    for j, b in enumerate(keys):
        for v in b.raw: raw_ix[v].append(j)
        for v in b.normed: norm_ix[v].append(j)
    raw_ix = {v: js for v, js in raw_ix.items() if len(js) <= MAX_POSTINGS}
    norm_ix = {v: js for v, js in norm_ix.items() if len(js) <= MAX_POSTINGS}
    for a in keys:
        if not a.text: continue
        dist = list(dict.fromkeys(str(v) for v in a.sample))
        if len(dist) < MIN_KEY_DISTINCT: continue
        raw_hits: Counter = Counter(); norm_hits: Counter = Counter()
        for v in dist:
            raw_hits.update(raw_ix.get(v, ()))
            nv = key_norm(v)
            if nv and key_match_counts(v): norm_hits.update(norm_ix.get(nv, ()))
        for j, nh in norm_hits.items():
            b = keys[j]
            if (a.alias, a.table) == (b.alias, b.table): continue
            rise = (nh - raw_hits.get(j, 0)) / len(dist)
            if rise < KEY_RISE: continue
            pair = frozenset([(a.alias, a.table, a.column), (b.alias, b.table, b.column)])
            cand = Candidate(a.alias, a.table, a.column, 'join_key', (b.alias, b.table, b.column), round(rise, 4))
            old = best.get(pair)
            if old is None or cand.score > old.score or (cand.score == old.score and cand.ref < old.ref): best[pair] = cand
    per_col: Dict[tuple, Candidate] = {}       # one partner per source column (its keymap table is named after it)
    for cand in sorted(best.values(), key=lambda c: (-c.score, c.alias, c.table, c.column, c.partner)):
        per_col.setdefault((cand.alias, cand.table, cand.column), cand)
    found += sorted(per_col.values(), key=lambda c: (c.alias, c.table, c.column))
    found.sort(key=lambda c: -c.score)     # stable: ties keep profile order
    return found
