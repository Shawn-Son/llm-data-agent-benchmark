"""Resolve the card's date forks against the data, before the agent starts (no LLM).

The card lists the date columns the question's period could apply to (`date_field.field` and its alternatives).
A card cannot be trusted to pick the right one: on crmarenapro q12 the Haiku and the Sonnet cards both took the same
misreading as the agents. So instead of choosing, the harness applies the period to every candidate column and
measures which entities each reading selects. Only readings that select a materially different population are kept
as live forks; a fork whose readings agree, a column that holds no dates, and a column on another entity with no key
link are dropped. The step checker then warns only when an agent commits to one live reading, and the warning carries
the evidence (how many entities each reading selects, how many they share).

    resolution = resolve_forks(card, DABDataset(DAB_ROOT, 'crmarenapro'))
    card = dict(card, resolution=resolution)

The population is counted on the table of the card's chosen column (the base table). A reading on another table is
mapped to base entities through a key link found in the data: a pair of id-like columns whose normalised values match
('#800Wt..' = '800Wt..'), where at least one side is a key of its table.
"""
from __future__ import annotations
import datetime as dt
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .ops import tokens

MATERIAL = 0.9          # readings whose base-entity sets have Jaccard similarity below this are a live fork
MIN_PARSED = 0.5        # share of non-null values that must parse as dates for a column to count as a date column
_IDLIKE = re.compile(r'(?i)(^id$|_id$|id$|^id_|_ref$|ref$|key$|__c$|_no$|number$)')


def _norm_key(v: Any) -> Optional[str]:
    if v is None: return None
    s = str(v).strip().lstrip('#').strip().lower()
    if s in ('', 'none', 'null', 'nan'): return None
    if re.fullmatch(r'\d+\.0', s): s = s[:-2]
    return s


_ISO_DAY = re.compile(r'^(\d{4})-(\d{2})-(\d{2})(?:$|[T\s])')


def parse_dates(values: Sequence[Any]) -> List[Optional[dt.date]]:
    """The calendar date each value states, as written (no time-zone conversion), across mixed formats:
    '2023-04-25T10:45:30.000+0000', 'October 06, 2021 at 03:53 PM', '01 Sep 2019, 17:20', epoch seconds or milliseconds."""
    out: List[Optional[dt.date]] = [None] * len(values); rest: List[int] = []
    for i, v in enumerate(values):
        if v is None: continue
        if isinstance(v, dt.datetime): out[i] = v.date(); continue
        if isinstance(v, dt.date): out[i] = v; continue
        s = str(v).strip()
        m = _ISO_DAY.match(s)
        try:
            if m: out[i] = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            elif re.fullmatch(r'1\d{9}(?:\.\d+)?', s): out[i] = dt.datetime.fromtimestamp(float(s), dt.timezone.utc).date()
            elif re.fullmatch(r'1\d{12}', s): out[i] = dt.datetime.fromtimestamp(int(s) / 1000, dt.timezone.utc).date()
            elif re.search(r'[A-Za-z]{3}|\d[/.]\d', s): rest.append(i)
        except (ValueError, OverflowError, OSError): pass
    if rest:
        import pandas as pd
        clean = [re.sub(r'\s+at\s+', ' ', str(values[i])) for i in rest]
        try: parsed = pd.to_datetime(pd.Series(clean, dtype='object'), format='mixed', errors='coerce')
        except (ValueError, TypeError): parsed = pd.to_datetime(pd.Series(clean, dtype='object'), format='mixed', errors='coerce', utc=True)
        for i, x in zip(rest, parsed):
            if not pd.isna(x): out[i] = x.date()
    return out


# ------------------------------------------------------------------ finding columns in a dataset

class _Catalog:
    """Table and column names of every database of a dataset, and cached table loads. A MongoDB collection counts as a
    table whose columns are the top-level fields of its documents (read from the dump; needs pymongo's bson module)."""

    def __init__(self, ds):
        self.ds = ds; self.tables: Dict[str, Tuple[str, List[str]]] = {}   # lower table name -> (alias, columns)
        self.real: Dict[str, str] = {}; self._rows: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        self.skipped: List[str] = []
        for alias in ds.clients:
            if ds.kind(alias) == 'mongo':
                try:
                    for f in sorted(ds.path(alias).rglob('*.bson')):
                        fields: List[str] = []
                        for i, doc in enumerate(ds.documents(alias, f.stem)):
                            fields += [k for k in doc if k != '_id' and k not in fields]
                            if i >= 200: break
                        if fields: self.tables.setdefault(f.stem.lower(), (alias, fields)); self.real.setdefault(f.stem.lower(), f.stem)
                except Exception as e: self.skipped.append(f'{alias}: {type(e).__name__}')      # no bson module, or no dump
                continue
            try: sc = ds.sql_schemas(sample_rows=0, schema_rows=1, aliases=[alias])[alias]
            except Exception as e: self.skipped.append(f'{alias}: {type(e).__name__}'); continue      # a database not downloaded
            for t in sc.tables.values():
                self.tables.setdefault(t.name.lower(), (alias, t.column_names())); self.real.setdefault(t.name.lower(), t.name)

    def find(self, spec: str) -> Optional[Tuple[str, str, str]]:
        """'Table.Column' or 'db.Table.Column' -> (alias, table, column), matched case-insensitively."""
        parts = [p.strip().strip('"`[]') for p in str(spec or '').split('.') if p.strip()]
        if len(parts) < 2: return None
        table, col = parts[-2].lower(), parts[-1].lower()
        if table not in self.tables: return None
        alias, cols = self.tables[table]
        real = next((c for c in cols if c.lower() == col), None)
        return (alias, self.real[table], real) if real else None

    def rows(self, alias: str, table: str) -> List[Dict[str, Any]]:
        if (alias, table) not in self._rows:
            cols = self.tables[table.lower()][1]
            self._rows[(alias, table)] = self.ds.rows(alias, table, cols)
        return self._rows[(alias, table)]


def _key_column(rows: List[Dict[str, Any]], columns: List[str]) -> Optional[str]:
    """An id-like column whose normalised values are unique (the table's key), preferring one named 'id'."""
    n = len(rows)
    if not n: return None
    cands = sorted((c for c in columns if _IDLIKE.search(c)), key=lambda c: (c.lower() != 'id', len(c)))
    for c in cands:
        vals = [_norm_key(r.get(c)) for r in rows]
        present = [v for v in vals if v is not None]
        if len(present) >= 0.95 * n and len(set(present)) == len(present): return c
    return None


def _link(a_rows, a_cols, b_rows, b_cols) -> Optional[Dict[str, Any]]:
    """Best key link between two tables: id-like columns whose normalised values match, one side being a key."""
    def profile(rows, cols):
        out = {}
        for c in cols:
            if not _IDLIKE.search(c): continue
            vals = [_norm_key(r.get(c)) for r in rows]
            present = [v for v in vals if v is not None]
            distinct = set(present)
            if len(distinct) < 5: continue
            out[c] = (distinct, len(distinct) == len(present) and len(present) >= 0.95 * len(rows))
        return out
    pa, pb = profile(a_rows, a_cols), profile(b_rows, b_cols)
    best = None
    for ca, (va, ka) in pa.items():
        for cb, (vb, kb) in pb.items():
            if not (ka or kb): continue                      # neither side identifies rows: not a link between these entities
            hit = len(va & vb)
            if hit < 5 or hit < 0.3 * min(len(va), len(vb)): continue
            if best is None or hit > best['matched']: best = {'a': ca, 'b': cb, 'matched': hit, 'a_is_key': ka, 'b_is_key': kb}
    return best


# ------------------------------------------------------------------ resolution

def _in_window(d: Optional[dt.date], lo: Optional[dt.date], hi: Optional[dt.date]) -> bool:
    return d is not None and (lo is None or d >= lo) and (hi is None or d <= hi)


def resolve_forks(card: Dict[str, Any], ds, *, threshold: float = MATERIAL) -> Dict[str, Any]:
    """Apply the card's period to every candidate date column and compare the base entities each selects."""
    df, w = card.get('date_field') or {}, card.get('window') or {}
    lo = dt.date.fromisoformat(w['start']) if w.get('start') else None
    hi = dt.date.fromisoformat(w['end']) if w.get('end') else None
    specs = list(dict.fromkeys([s for s in [df.get('field')] + list(df.get('alternatives') or []) if s]))
    out: Dict[str, Any] = {'threshold': threshold, 'window': [w.get('start'), w.get('end')], 'readings': [], 'pairs': [], 'live': []}
    if len(specs) < 2 or not (lo or hi):                  # one candidate column cannot fork: no data is read
        out['status'] = 'nothing to resolve' if specs else 'no date field'; return out
    cat = _Catalog(ds)
    if cat.skipped: out['skipped_databases'] = cat.skipped
    located = [(s, cat.find(s)) for s in specs]
    base = next((loc for s, loc in located if loc), None)
    if base is None: out['status'] = 'no candidate column found in the data'; return out
    b_alias, b_table, _ = base
    b_rows = cat.rows(b_alias, b_table); b_cols = cat.tables[b_table.lower()][1]
    b_key = _key_column(b_rows, b_cols)
    out['base'] = {'table': b_table, 'key': b_key or '(row position)', 'rows': len(b_rows)}
    b_ids = [(_norm_key(r.get(b_key)) if b_key else i) for i, r in enumerate(b_rows)]

    selected: Dict[str, Set[Any]] = {}
    for spec, loc in located:
        rd: Dict[str, Any] = {'column': spec}
        out['readings'].append(rd)
        if loc is None: rd['status'] = 'not in the data'; continue
        alias, table, col = loc
        rd['table'], rd['name'] = table, col
        rows = b_rows if (alias, table) == (b_alias, b_table) else cat.rows(alias, table)
        dates = parse_dates([r.get(col) for r in rows])
        present = sum(1 for r in rows if _norm_key(r.get(col)) is not None)
        parsed = sum(1 for d in dates if d is not None)
        rd['parsed'] = f'{parsed}/{present}'
        if not present or parsed < MIN_PARSED * present: rd['status'] = 'not a date column'; continue
        hits = [i for i, d in enumerate(dates) if _in_window(d, lo, hi)]
        rd['rows_in_window'] = len(hits)
        if (alias, table) == (b_alias, b_table):
            sel = {b_ids[i] for i in hits}
        else:
            ln = _link(b_rows, b_cols, rows, cat.tables[table.lower()][1])
            if ln is None: rd['status'] = 'no key link to the base table'; continue
            rd['link'] = f"{b_table}.{ln['a']} = {table}.{ln['b']}"
            b_of = {}
            for bid, r in zip(b_ids, b_rows):
                k = _norm_key(r.get(ln['a']))
                if k is not None: b_of.setdefault(k, set()).add(bid)
            sel = set()
            for i in hits:
                sel |= b_of.get(_norm_key(rows[i].get(ln['b'])), set())
        sel.discard(None)
        rd['entities'] = len(sel); rd['status'] = 'ok' if sel else 'selects nothing'
        if sel: selected[spec] = sel
    ok = list(selected)
    for i, a in enumerate(ok):
        for b in ok[i + 1:]:
            inter = len(selected[a] & selected[b]); union = len(selected[a] | selected[b])
            j = inter / union if union else 1.0
            out['pairs'].append({'a': a, 'b': b, 'shared': inter, 'jaccard': round(j, 3), 'material': j < threshold})
    out['live'] = sorted({c for p in out['pairs'] if p['material'] for c in (p['a'], p['b'])}, key=specs.index)
    out['status'] = 'live fork' if out['live'] else ('readings agree' if len(ok) > 1 else 'one usable reading')
    return out


def reading_for(resolution: Dict[str, Any], column: str, table: str = '') -> Optional[Dict[str, Any]]:
    """The usable reading a step's column belongs to (by column name; the step's table breaks ties)."""
    from .check import same_column
    cands = [r for r in resolution.get('readings') or [] if r.get('status') == 'ok' and same_column(column, r['column'])]
    if table and len(cands) > 1:
        cands = [r for r in cands if r.get('table', '').lower() == table.lower()] or cands
    return cands[0] if cands else None


def contrasts(resolution: Dict[str, Any], column_spec: str) -> List[Dict[str, Any]]:
    """The live readings that differ materially from this one, with the evidence."""
    out = []
    by = {r['column']: r for r in resolution.get('readings') or []}
    for p in resolution.get('pairs') or []:
        if not p['material'] or column_spec not in (p['a'], p['b']): continue
        other = p['b'] if p['a'] == column_spec else p['a']
        out.append({'column': other, 'entities': by[other].get('entities'), 'shared': p['shared'], 'jaccard': p['jaccard']})
    return out
