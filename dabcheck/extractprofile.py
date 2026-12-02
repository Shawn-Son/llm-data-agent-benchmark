"""Dataset-agnostic extraction profile: given only a DataAgentBench dataset name, find the text columns worth parsing and
derive columns from them with the programs of `extractsearch`, scored by one fixed list of data invariants.

No question, anchor word, label vocabulary or answer is used. All parameters are in FROZEN and were fixed on the
development datasets (cve, DEPS_DEV_V1, krama, yelp, usaspending) before any held-out dataset was profiled.

Pipeline
1. Tables: every SQL table (sqlite, duckdb, PostgreSQL dump) and MongoDB collection, sampled to FROZEN['sample'] rows.
   Long string or blob columns are documents: tables embedded in them (tab/comma-separated lines under a header that
   recurs in several documents, HTML <table>s) become tables of their own.
2. Columns, by what their values look like:
   - json: structured, not parsed here;
   - date: whole values are dates (shapes -> field order, `search_date_formats`);
   - quantity: 'number unit' with several units (`search_units`);
   - prose: anchors next to numbers (`discover_anchors`) -> numeric fields (`search_numeric_fields`) or, when an anchor
     repeats inside a row with a name before each value, keyed fields (`search_keyed`); embedded dates; title-case label
     lists (`search_labels`); records of (count, rate) pairs (`search_ratio_records`); boolean flags written plainly and
     negated (`polar_flags`); wordings labelled by a numeric level (`search_level_labels`) when the column is templated.
3. Links: a prose column that mentions the values of a key column of another table (`vocab_lookup`), and short name
   columns that match a name column of another table after boilerplate words are dropped (`link_rate`).
4. Cross-source agreement: a derived numeric field is compared with the numeric columns of a linked table. For (count,
   rate) records it chooses between the pairings the ratio invariant leaves (implied count/rate*constant vs the linked
   value), and the choice is carried to all rows written with the same phrasing.

Invariants (the only scores used to accept a field): coverage, no truncated capture, one value per row (per name for keyed
fields), no number claimed by two fields, cross-source agreement; for dates the share of values read and the agreement of
ambiguous shapes with unambiguous ones; for labels recurrence and label shape; for levels the samples on the wrong side.
"""
from __future__ import annotations
import glob, html as _html, json, math, random, re, sqlite3, csv, io
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import yaml

from . import extractsearch as es

FROZEN: Dict[str, Any] = {
    'sample': 4000, 'seed': 584, 'doc_min_len': 1000, 'doc_all_rows_max': 20000, 'embedded_min_rows': 20, 'embedded_min_docs': 2,
    'json_share': 0.8, 'date_share': 0.8, 'date_read': 0.9, 'quantity_min_units': 2,
    'prose_words': 4, 'prose_share': 0.5, 'prose_min_len': 20, 'prose_max_len': 3000, 'text_cut': 3000,
    'anchor_min_rows': 10, 'anchor_min_share': 0.05, 'anchor_specificity': 0.3, 'max_anchors': 8,
    'repeated_share': 0.3, 'numeric_min_coverage': 0.5, 'numeric_max_conflict': 0.05,
    'keyed_min_coverage': 0.5, 'keyed_min_recurrence': 0.5,
    'embedded_date_share': 0.3, 'label_share': 0.3, 'label_min_like': 0.9, 'label_min_recurrence': 0.5,
    'ratio_share': 0.5, 'template_max': 60, 'template_cover': 0.9, 'level_one_number': 0.9,
    'flag_min_share': 0.01, 'flag_min_union': 0.5,
    'mention_min_rate': 0.5, 'mention_probe_rate': 0.05, 'vocab_max': 500000, 'name_link_min': 0.5,
    'crossval_tol': math.log(1.25), 'crossval_margin': math.log(1.1), 'phrasing_min_rows': 3, 'phrasing_min_agree': 0.9,
}


@dataclass
class Table:
    name: str
    source: str
    columns: List[str]
    rows: List[tuple]
    n_rows: Optional[int]
    origin: Dict[str, Any] = field(default_factory=dict)
    complete: bool = False                    # rows holds every row (embedded tables, small tables)

    def col(self, c: str) -> List[Any]:
        i = self.columns.index(c); return [r[i] for r in self.rows]


# ====================================================================== loading

def _s(v: Any) -> Any:
    if isinstance(v, (dict, list)): return json.dumps(v, default=str, ensure_ascii=False)
    if isinstance(v, (bytes, bytearray, memoryview)):
        b = bytes(v)
        try: return b.decode('utf-8')
        except UnicodeDecodeError: return None
    return v


def _sample(rows: List[tuple], k: int, seed: int) -> List[tuple]:
    if len(rows) <= k: return rows
    return random.Random(seed).sample(rows, k)


def _sql_tables(alias: str, kind: str, path: Path, k: int, seed: int) -> List[Table]:
    out = []
    if kind == 'sqlite':
        con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            cols = [r[1] for r in con.execute(f'PRAGMA table_info("{t}")')]
            n = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            if n <= k: rows = con.execute(f'SELECT * FROM "{t}"').fetchall()
            else:
                stride = max(1, n // k)
                rows = con.execute(f'SELECT * FROM "{t}" WHERE rowid % {stride} = 0 LIMIT {k}').fetchall()
            out.append(Table(f'{alias}.{t}', 'sqlite', cols, [tuple(_s(x) for x in r) for r in rows], n, {'alias': alias, 'table': t, 'path': str(path)}, n <= k))
        con.close()
    elif kind == 'duckdb':
        import duckdb
        con = duckdb.connect(str(path), read_only=True)
        for (t,) in con.execute('SHOW TABLES').fetchall():
            cols = [r[0] for r in con.execute(f'DESCRIBE "{t}"').fetchall()]
            n = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            q = f'SELECT * FROM "{t}"' + ('' if n <= k else f' USING SAMPLE reservoir({k} ROWS) REPEATABLE ({seed})')
            rows = con.execute(q).fetchall()
            out.append(Table(f'{alias}.{t}', 'duckdb', cols, [tuple(_s(x) for x in r) for r in rows], n, {'alias': alias, 'table': t, 'path': str(path)}, n <= k))
        con.close()
    elif kind == 'postgres':
        from .util.pgdump import load_pgdump
        big = path.stat().st_size > 200e6
        con = load_pgdump(str(path), max_rows=k if big else None)
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            cols = [r[1] for r in con.execute(f'PRAGMA table_info("{t}")')]
            rows = con.execute(f'SELECT * FROM "{t}"').fetchall()
            out.append(Table(f'{alias}.{t}', 'postgres', cols, _sample(rows, k, seed), None if big else len(rows),
                             {'alias': alias, 'table': t, 'path': str(path), 'head_sample': big}, (not big) and len(rows) <= k))
    return out


def _mongo_tables(alias: str, folder: Path, k: int, seed: int) -> Tuple[List[Table], List[Tuple[str, str]]]:
    import bson
    out, docs = [], []
    for f in sorted(glob.glob(str(folder / '*.bson')) + glob.glob(str(folder / '*' / '*.bson'))):
        coll = Path(f).stem; rng = random.Random(seed); keep: List[dict] = []; n = 0; keys: Dict[str, None] = {}
        with open(f, 'rb') as fh:
            for d in bson.decode_file_iter(fh):
                n += 1
                for key, v in d.items():
                    keys.setdefault(key, None)
                    if isinstance(v, str) and len(v) >= FROZEN['doc_min_len']: docs.append((f'{alias}.{coll}.{key}', v))
                small = {key: (v if not (isinstance(v, str) and len(v) >= FROZEN['doc_min_len']) else None) for key, v in d.items()}
                if len(keep) < k: keep.append(small)
                else:
                    j = rng.randrange(n)
                    if j < k: keep[j] = small
        cols = [c for c in keys if c != '_id']
        out.append(Table(f'{alias}.{coll}', 'mongo', cols, [tuple(_s(d.get(c)) for c in cols) for d in keep], n,
                         {'alias': alias, 'collection': coll, 'path': f}, n <= k))
    return out, docs


def _doc_columns(t: Table) -> List[str]:
    out = []
    for i, c in enumerate(t.columns):
        vals = [r[i] for r in t.rows if isinstance(r[i], str)]
        if vals and sorted(len(v) for v in vals)[len(vals) // 2] >= FROZEN['doc_min_len']: out.append(c)
    return out


def _all_values(t: Table, c: str) -> List[Any]:
    """Every value of a column (documents: all rows if the table is small enough, else the sample)."""
    if t.complete or (t.n_rows or 0) > FROZEN['doc_all_rows_max'] or t.source not in ('sqlite', 'duckdb'): return t.col(c)
    o = t.origin
    if t.source == 'sqlite':
        con = sqlite3.connect(f"file:{o['path']}?mode=ro", uri=True)
        try: return [_s(r[0]) for r in con.execute(f'SELECT "{c}" FROM "{o["table"]}"')]
        finally: con.close()
    import duckdb
    con = duckdb.connect(o['path'], read_only=True)
    try: return [_s(r[0]) for r in con.execute(f'SELECT "{c}" FROM "{o["table"]}"').fetchall()]
    finally: con.close()


def _html_tables(doc: str) -> List[Tuple[Tuple[str, ...], List[List[str]]]]:
    out = []
    for t in re.findall(r'<table.*?</table>', doc, re.S | re.I):
        trs = re.findall(r'<tr.*?</tr>', t, re.S | re.I)
        cells = [[re.sub(r'\s+', ' ', _html.unescape(re.sub(r'<[^>]+>', '', x))).strip() for x in re.findall(r'<t[hd][^>]*>(.*?)</t[hd]>', r, re.S | re.I)] for r in trs]
        if len(cells) < 2: continue
        head = tuple(cells[0]); body = [c for c in cells[1:] if len(c) == len(head)]
        if len(head) >= 3 and len(body) >= FROZEN['embedded_min_rows']: out.append((head, body))
    return out


def _delimited(doc: str) -> Optional[Tuple[Tuple[str, ...], List[List[str]]]]:
    """A tab- or comma-separated table under a header found in the first five lines."""
    lines = [l for l in doc.split('\n')]
    for h in range(min(5, len(lines))):
        for sep in ('\t', ','):
            head = next(csv.reader([lines[h]], delimiter=sep)) if lines[h] else []
            if len(head) < 2 or any(not x.strip() for x in head): continue
            body = [next(csv.reader([l], delimiter=sep)) for l in lines[h + 1:] if l.strip()]
            same = [b for b in body if len(b) == len(head)]
            if len(same) >= FROZEN['embedded_min_rows'] and len(same) >= 0.8 * len(body):
                return tuple(x.strip() for x in head), same
    return None


def embedded_tables(docs: Sequence[Tuple[str, str]]) -> List[Table]:
    """Tables inside documents. Delimited tables are grouped by header and kept when the header recurs in >= 2 documents;
    an HTML table needs >= 3 columns and >= 20 rows."""
    groups: Dict[Tuple[str, ...], Dict[str, Any]] = {}
    out = []
    for src, d in docs:
        if not isinstance(d, str): continue
        if '<table' in d[:2_000_000].lower():
            for k, (head, body) in enumerate(_html_tables(d)):
                out.append(Table(f'{src}#html{k}', 'html', list(head), [tuple(b) for b in body], len(body), {'from': src}, True))
            continue
        try: got = _delimited(d)
        except csv.Error: got = None                           # a field over the csv limit: not a table
        if got:
            g = groups.setdefault(got[0], {'docs': 0, 'rows': [], 'src': src}); g['docs'] += 1; g['rows'] += [tuple(r) for r in got[1]]
    for k, (head, g) in enumerate(groups.items()):
        if g['docs'] >= FROZEN['embedded_min_docs'] and len(g['rows']) >= FROZEN['embedded_min_rows']:
            out.append(Table(f"{g['src']}#table[{' | '.join(head)[:60]}]", 'embedded', list(head), g['rows'], len(g['rows']),
                             {'from': g['src'], 'documents': g['docs']}, True))
    return out


def load_tables(name: str, root: Path) -> Tuple[List[Table], List[str]]:
    d = Path(root) / f'query_{name}'
    cfg = yaml.safe_load((d / 'db_config.yaml').read_text())['db_clients']
    tables, docs, notes = [], [], []
    k, seed = FROZEN['sample'], FROZEN['seed']
    for alias, c in cfg.items():
        kind = c['db_type']; rel = c.get('db_path') or c.get('sql_file') or c.get('dump_folder')
        path = d / rel
        if not path.exists() or (path.is_file() and path.stat().st_size < 1000):
            notes.append(f'{alias}: {rel} missing or a placeholder ({path.stat().st_size if path.exists() else 0} bytes)'); continue
        try:
            if kind == 'mongo':
                t, dd = _mongo_tables(alias, path, k, seed); tables += t; docs += dd
            else:
                tables += _sql_tables(alias, kind, path, k, seed)
        except Exception as e:                                  # a dataset that cannot be read is reported, not fatal
            notes.append(f'{alias}: could not read ({type(e).__name__}: {str(e)[:120]})')
    for t in list(tables):
        for c in _doc_columns(t):
            docs += [(f'{t.name}.{c}', v) for v in _all_values(t, c) if isinstance(v, str)]
    tables += embedded_tables(docs)
    seen: Counter = Counter()
    for t in tables:                                          # table names must be unique (headers are cut to 60 chars)
        seen[t.name] += 1
        if seen[t.name] > 1: t.name = f'{t.name}~{seen[t.name]}'
    return tables, notes


# ====================================================================== column profiling

_ID_LIKE = re.compile(r'^[\w.\-/@#:+]{1,80}$')


def _strings(vals: Sequence[Any]) -> List[str]:
    return [v for v in vals if isinstance(v, str) and v.strip()]


def _date_token(v: str) -> Optional[str]:
    """The date a short value is about: a date token covering at least half of the value ('23 Jan 2011, 00:58')."""
    v = v.strip()
    if len(v) > 40: return None
    m = es.DATE_RX.search(v)
    if not m or len(m.group(0)) < 0.5 * len(v): return None
    return m.group(0) if any(val for _, val in es._candidates(m.group(0))) else None    # 'USA-20230119-45-029' is an id


def parse_date_value(dp, v: Any):
    tok = _date_token(str(v or ''))
    return dp.parse(tok) if tok else None


def column_kind(vals: Sequence[Any]) -> str:
    s = _strings(vals)
    if len(s) < 20: return 'few'
    if sum(1 for v in s if v.lstrip()[:1] in '{[') >= FROZEN['json_share'] * len(s): return 'json'
    if sorted(len(v) for v in s)[len(s) // 2] >= FROZEN['doc_min_len']: return 'document'
    if sum(1 for v in s if _date_token(v)) >= FROZEN['date_share'] * len(s): return 'date'
    if sum(1 for v in s if es._QTY.match(v)) >= 0.8 * len(s): return 'quantity'
    lens = sorted(len(v) for v in s); med = lens[len(lens) // 2]
    if sum(1 for v in s if len(v.split()) >= FROZEN['prose_words']) >= FROZEN['prose_share'] * len(s) and FROZEN['prose_min_len'] <= med <= FROZEN['prose_max_len']:
        return 'prose'
    if sum(1 for v in s if _ID_LIKE.match(v.strip())) >= 0.9 * len(s): return 'key'
    if sum(1 for v in s if len(v.split()) <= 8) >= 0.9 * len(s): return 'name'
    return 'other'


def _accept_numeric(m: Dict[str, Any], values: Sequence[Any] = ()) -> Tuple[bool, str]:
    cov = m['covered']
    vals = [v for v in values if v is not None]
    if vals and Counter(vals).most_common(1)[0][1] >= 0.9 * len(vals): return False, 'one constant value (a unit, not data)'
    if m['coverage'] < FROZEN['numeric_min_coverage']: return False, f"coverage {m['coverage']:.2f}"
    bad = m['multi_value_rows'] + m['truncated_rows'] + m['claimed_by_other_anchor_rows']
    if cov and bad / cov > FROZEN['numeric_max_conflict']: return False, f'conflicts {bad}/{cov}'
    return True, 'ok'


def profile_prose(texts: List[str], contexts: List[str], log=print) -> List[Dict[str, Any]]:
    texts = [(t or '')[:FROZEN['text_cut']] for t in texts]
    n = len(texts); out: List[Dict[str, Any]] = []
    # dates written inside the text
    toks_rows = [[m.group(0) for m in es.DATE_RX.finditer(t)] for t in texts]
    excl = None; date_prog = None
    if sum(1 for r in toks_rows if r) >= FROZEN['embedded_date_share'] * n:
        dp = es.search_date_formats([x for r in toks_rows for x in r])
        read = sum(1 for r in toks_rows for x in r if dp.parse(x)); total = sum(len(r) for r in toks_rows)
        rows_one = sum(1 for r in toks_rows if sum(1 for x in r if dp.parse(x)) == 1)
        ok = total and read / total >= FROZEN['date_read']
        out.append({'kind': 'embedded_date', 'program': dp, 'accepted': bool(ok), 'readable': dp.readable(),
                    'metrics': {'rows_with_date_token': sum(1 for r in toks_rows if r), 'tokens': total, 'tokens_read': read,
                                'rows_with_exactly_one_date': rows_one, 'rows': n,
                                'year_ambiguous': sum(r['year_ambiguous'] for r in dp.report.values())}})
        if ok: excl = [[sp for sp, _, d in dp.find(t) if d] for t in texts]; date_prog = dp
    # anchored numeric fields (single and repeated)
    anchors = es.discover_anchors(texts, min_rows=FROZEN['anchor_min_rows'], min_share=FROZEN['anchor_min_share'],
                                  specificity=FROZEN['anchor_specificity'], max_anchors=FROZEN['max_anchors'])
    single = []
    for a in anchors:
        if es.repeated_share(texts, a['anchor']) >= FROZEN['repeated_share']:
            r = es.search_keyed(texts, a['anchor']); m = r['metrics']
            ok = m['coverage'] >= FROZEN['keyed_min_coverage'] and m['name_recurrence'] >= FROZEN['keyed_min_recurrence'] and m['truncated_rows'] == 0
            out.append({'kind': 'keyed_numeric', 'anchor': a['anchor'], 'program': r['program'], 'readable': r['program'].readable(),
                        'accepted': ok, 'metrics': m, 'discovery': a})
        else: single.append(a)
    if single:
        res = es.search_numeric_fields(texts, [a['anchor'] for a in single])
        for a in single:
            r = res[a['anchor']]; m = {k: v for k, v in r['metrics'].items() if k != 'score'}
            ok, why = _accept_numeric(m, [r['program'].extract(t) for t in texts]) if r['program'].templates else (False, 'no template kept')
            out.append({'kind': 'numeric', 'anchor': a['anchor'], 'program': r['program'], 'readable': r['program'].readable(),
                        'accepted': ok, 'why': why, 'metrics': m, 'discovery': a})
    # label lists
    with_runs = sum(1 for t in texts if any(len(items) >= 2 and not near and not any(es._STATE.match(i) for i in items) for items, near in es._runs(t)))
    if with_runs >= FROZEN['label_share'] * n:
        lab = es.search_labels(texts); m = lab['metrics']
        ok = m['label_like'] >= FROZEN['label_min_like'] and m['recurrence'] >= FROZEN['label_min_recurrence']
        out.append({'kind': 'labels', 'program': lab['program'], 'readable': lab['program'].readable(), 'accepted': ok,
                    'metrics': {k: v for k, v in m.items()}, 'candidates': lab['candidates']})
    # (count, rate) records
    rr = es.search_ratio_records(texts, excl)
    paired = rr['per_grammar'][rr['grammar']]['rows_paired']
    if paired >= FROZEN['ratio_share'] * n:
        out.append({'kind': 'ratio_records', 'grammar': rr['grammar'], 'constants': rr['constants'], 'records': rr['records'],
                    'readable': f"grammar {rr['grammar']}, constants {rr['constants']}, 2 (count, rate) pairs per row", 'accepted': True,
                    'metrics': {'rows_paired': paired, 'rows': n, 'per_grammar': rr['per_grammar']}, 'date_program': date_prog})
    # templated columns: boolean flags and wordings labelled by a level
    tpl = es.templated(texts, FROZEN['template_max'], FROZEN['template_cover'])
    flags = es.polar_flags(texts, FROZEN['flag_min_share'], FROZEN['flag_min_union'])
    for f in flags:
        out.append({'kind': 'flag', 'program': es.FlagProgram(f['flag']), 'readable': es.FlagProgram(f['flag']).readable(),
                    'accepted': f['conflict_rows'] <= FROZEN['numeric_max_conflict'] * (f['true_rows'] + f['false_rows']), 'metrics': f})
    if tpl is not None:
        one = sum(1 for t in texts if len(re.findall(r'\d+(?:\.\d+)?', t)) == 1)
        if one >= FROZEN['level_one_number'] * n:
            lv = es.search_level_labels(texts, contexts)
            if lv:
                out.append({'kind': 'level_labels', 'program': lv['labels'], 'readable': f"{len(lv['labels'])} wordings -> high/low; grouping {lv['grouping']}",
                            'accepted': lv['wrong_side'] <= FROZEN['numeric_max_conflict'] * lv['rows'],
                            'metrics': {k: v for k, v in lv.items() if k != 'labels'}})
    return out


def profile_table(t: Table, log=print) -> List[Dict[str, Any]]:
    fields = []
    rows = _sample(t.rows, FROZEN['sample'], FROZEN['seed'])
    for i, c in enumerate(t.columns):
        vals = [r[i] for r in rows]
        kind = column_kind(vals)
        base = {'table': t.name, 'column': c, 'column_kind': kind}
        if kind == 'date':
            s = _strings(vals); dp = es.search_date_formats([x for x in (_date_token(v) for v in s) if x])
            read = sum(1 for v in s if parse_date_value(dp, v))
            fields.append({**base, 'kind': 'date', 'program': dp, 'readable': dp.readable(), 'accepted': read >= FROZEN['date_read'] * len(s),
                           'metrics': {'values': len(s), 'read': read, 'year_ambiguous': sum(r['year_ambiguous'] for r in dp.report.values()),
                                       'shapes': {k: {x: y for x, y in v.items() if x != 'candidates'} for k, v in dp.report.items()}}})
        elif kind == 'quantity':
            q = es.search_units(vals)
            if q and len(q['units']) >= FROZEN['quantity_min_units']:
                fields.append({**base, 'kind': 'quantity', 'program': q['program'], 'readable': q['program'].readable(),
                               'accepted': len(q['program'].units) == len(q['units']), 'metrics': {'rows': q['rows'], 'matched': q['matched'], 'units': q['units']}})
        elif kind == 'prose':
            contexts = [' '.join(str(x) for x in r if isinstance(x, str)) for r in rows]
            for f in profile_prose([v if isinstance(v, str) else '' for v in vals], contexts, log):
                fields.append({**base, **f})
    return fields


# ====================================================================== links and cross-source agreement

def _numeric_columns(t: Table) -> List[str]:
    out = []
    for i, c in enumerate(t.columns):
        s = [str(r[i]).strip() for r in t.rows if r[i] is not None and str(r[i]).strip()]
        if s and sum(1 for v in s if re.fullmatch(r'[-+]?\d[\d,]*(?:\.\d+)?', v)) >= 0.9 * len(s): out.append(c)
    return out


def _distinct(t: Table, c: str, limit: int) -> List[str]:
    o = t.origin
    try:
        if t.source == 'sqlite':
            con = sqlite3.connect(f"file:{o['path']}?mode=ro", uri=True)
            try: return [str(r[0]) for r in con.execute(f'SELECT DISTINCT "{c}" FROM "{o["table"]}" WHERE "{c}" IS NOT NULL LIMIT {limit}')]
            finally: con.close()
        if t.source == 'duckdb':
            import duckdb
            con = duckdb.connect(o['path'], read_only=True)
            try: return [str(r[0]) for r in con.execute(f'SELECT DISTINCT "{c}" FROM "{o["table"]}" WHERE "{c}" IS NOT NULL LIMIT {limit}').fetchall()]
            finally: con.close()
    except Exception:
        pass
    return [str(v) for v in set(t.col(c)) if v is not None]


def find_links(tables: List[Table], fields: List[Dict[str, Any]], kinds: Dict[Tuple[str, str], str]) -> List[Dict[str, Any]]:
    links = []
    by = {t.name: t for t in tables}
    keycols = [(t, c) for t in tables for c in t.columns if kinds.get((t.name, c)) == 'key']
    namecols = [(t, c) for t in tables for c in t.columns if kinds.get((t.name, c)) in ('name', 'key')]
    prose = [(by[t], c) for (t, c), k in kinds.items() if k == 'prose']
    for t, c in prose:                                        # prose that mentions the values of a key column
        texts = [v[:FROZEN['text_cut']] for v in t.col(c) if isinstance(v, str)]
        texts = _sample(texts, FROZEN['sample'], FROZEN['seed'])
        if not texts: continue
        best = None
        toks = [{x.strip('.,;:()"\'').lower() for x in tx.split()} for tx in texts]
        for u, k in keycols:
            if u.name == t.name: continue
            vs = {str(v).lower() for v in u.col(k) if v is not None and len(str(v)) >= 3 and not str(v).isdigit()}
            if len(vs) < 20: continue
            probe = sum(1 for tk in toks if tk & vs) / len(texts)
            if probe < FROZEN['mention_probe_rate']: continue
            full = [v for v in _distinct(u, k, FROZEN['vocab_max']) if len(v) >= 3 and not v.isdigit()]
            res = es.vocab_lookup(texts, full, re.compile(r'\S+'))
            rate = sum(1 for x in res['names'] if x) / len(texts)
            if best is None or rate > best['rate']:
                best = {'kind': 'mention', 'from': f'{t.name}.{c}', 'to': f'{u.name}.{k}', 'rate': round(rate, 4),
                        'exactly_one': res['exactly_one'], 'several': res['several'], 'vocabulary': full}
        if best and best['rate'] >= FROZEN['mention_min_rate']: links.append(best)
    # name links: short text columns of tables with derived numbers -> short text columns of tables with numeric columns
    src_cols = defaultdict(set)
    for f in fields:
        if f.get('accepted') and f['kind'] in ('ratio_records', 'numeric'): src_cols[f['table']].add(f['column'])

    def short(t, c):
        if kinds.get((t.name, c)) not in ('name', 'key', 'prose'): return False
        v = [str(x) for x in t.col(c)[:FROZEN['sample']] if x]
        return bool(v) and sorted(len(x) for x in v)[len(v) // 2] <= 120

    def distinct_sample(t, c):
        vals = sorted({str(v) for v in t.col(c)[:200000] if v})
        return vals if len(vals) <= FROZEN['sample'] else random.Random(FROZEN['seed']).sample(vals, FROZEN['sample'])
    targets = [(u, k) for u in tables if _numeric_columns(u) for k in u.columns if short(u, k)]
    for t in tables:
        if t.name not in src_cols: continue
        for c in t.columns:
            if c in src_cols[t.name] or not short(t, c): continue
            keys = distinct_sample(t, c)
            if sum(1 for x in keys if re.search('[A-Za-z]', x)) < 0.5 * len(keys): continue    # names, not numbers
            for u, k in targets:
                if u.name == t.name: continue
                rate, na, nb = es.link_rate(keys, distinct_sample(u, k))
                if rate >= FROZEN['name_link_min']:
                    links.append({'kind': 'name', 'from': f'{t.name}.{c}', 'to': f'{u.name}.{k}', 'rate': round(rate, 4)})
    return links


def _phrasing(key: str, text: str, grammar: str, excl) -> str:
    spans = sorted([(a, b, 'D') for a, b in (excl or [])] + [(sp[0], sp[1], 'N') for sp, _ in es.numbers_in(text, grammar, excl or ())])
    out, pos = [], 0
    for a, b, k in spans: out.append(text[pos:a]); out.append(k); pos = b
    out.append(text[pos:])
    return ''.join(out).replace(key, 'KEY') if key else ''.join(out)


def crossvalidate_records(t: Table, f: Dict[str, Any], links: List[Dict[str, Any]], tables: Dict[str, Table]) -> Dict[str, Any]:
    """Choose, per row, among the (count, rate) pairings: the pairing whose count/rate x constant agrees (within 25%, with
    a 10% margin over the other pairing) with a numeric column of a table linked by name; then carry the position pattern
    to every row of the same phrasing (>= 3 decided rows, >= 90% agreement)."""
    col = f['column']; mult = max(f['constants']) if f['constants'] else 1.0
    texts = [(v or '')[:FROZEN['text_cut']] for v in t.col(col)]           # every row of the table, not the sample
    dp = f.get('date_program')
    excludes = [[sp for sp, _, d in dp.find(x) if d] for x in texts] if dp else [None] * len(texts)
    recs = es.search_ratio_records(texts, excludes if dp else None, grammars=[f['grammar']])['records']
    link = next((l for l in links if l['kind'] == 'name' and l['from'].startswith(t.name + '.')), None)
    keycol = link['from'][len(t.name) + 1:] if link else None
    target = None
    if link:
        uname, ucol = link['to'].rsplit('.', 1); u = tables[uname]
        rate, na, nb = es.link_rate([str(v) for v in t.col(keycol)], [str(v) for v in u.col(ucol)])
        nums = _numeric_columns(u)
        idx = {nb(r[u.columns.index(ucol)]): [float(str(r[u.columns.index(x)]).replace(',', '')) for x in nums
                                               if r[u.columns.index(x)] not in (None, '') and re.fullmatch(r'[-+]?\d[\d,]*(?:\.\d+)?', str(r[u.columns.index(x)]).strip())]
               for r in u.rows}
        target = (na, idx, nums, link)
    rows, st = [], Counter()
    keys = t.col(keycol) if keycol else [None] * len(texts)
    for k, txt, r, ex in zip(keys, texts, recs, excludes):
        A = None
        if r and target:
            na, idx, _, _ = target; vals = idx.get(na(k))
            if vals:
                def dist(x): return min(abs(math.log(max(x['ratio'] * mult, 1e-9) / v)) for v in vals if v > 0)
                rk = sorted(r['alternatives'], key=dist)
                if dist(rk[0]) < FROZEN['crossval_tol'] and (len(rk) == 1 or dist(rk[1]) > dist(rk[0]) + FROZEN['crossval_margin']): A = rk[0]
        rows.append((r, A, _phrasing(k, txt or '', f['grammar'], ex) if r else None))
    learned: Dict[str, Counter] = defaultdict(Counter)
    for r, A, ph in rows:
        if A: learned[ph][tuple(map(tuple, A['index']))] += 1
    rule = {ph: c.most_common(1)[0][0] for ph, c in learned.items()
            if sum(c.values()) >= FROZEN['phrasing_min_rows'] and c.most_common(1)[0][1] / sum(c.values()) >= FROZEN['phrasing_min_agree']}
    chosen = []
    for r, A, ph in rows:
        if not r: chosen.append(None); st['unpaired'] += 1; continue
        P = next((x for x in r['alternatives'] if ph in rule and tuple(map(tuple, x['index'])) == rule[ph]), None)
        if A and P: st['A_and_P'] += 1; st['A_P_agree'] += int(A['index'] == P['index'])
        elif P: st['P_only'] += 1
        elif A: st['A_only'] += 1
        else: st['undecided'] += 1
        chosen.append(P or A)
    st['phrasings'] = len({ph for _, _, ph in rows if ph}); st['phrasings_with_rule'] = len(rule)
    return {'chosen': chosen, 'records': recs, 'stats': dict(st), 'link': link, 'multiplier': mult,
            'linked_numeric_columns': target[2] if target else []}


# ====================================================================== whole dataset

def profile_dataset(name: str, root, log=print) -> Dict[str, Any]:
    tables, notes = load_tables(name, Path(root))
    by = {t.name: t for t in tables}
    kinds, fields = {}, []
    for t in tables:
        smp = _sample(t.rows, FROZEN['sample'], FROZEN['seed'])
        for i, c in enumerate(t.columns): kinds[(t.name, c)] = column_kind([r[i] for r in smp])
        log(f'  profiling {t.name} ({len(t.rows)} rows sampled of {t.n_rows})')
        fields += profile_table(t, log)
    links = find_links(tables, fields, kinds)
    for f in fields:
        if f['kind'] == 'ratio_records':
            cv = crossvalidate_records(by[f['table']], f, links, by)
            f['crossval'] = cv
            f['accepted'] = bool(cv['link']) and cv['stats'].get('undecided', 0) + cv['stats'].get('unpaired', 0) <= 0.05 * len(cv['chosen'])
    return {'dataset': name, 'tables': tables, 'by_name': by, 'kinds': kinds, 'fields': fields, 'links': links, 'notes': notes}


def report(profile: Dict[str, Any]) -> Dict[str, Any]:
    """JSON-safe summary of a profile."""
    def clean(f):
        out = {k: v for k, v in f.items() if k not in ('program', 'records', 'date_program', 'crossval', 'candidates')}
        if 'crossval' in f: out['crossval'] = {k: v for k, v in f['crossval'].items() if k not in ('chosen', 'records')}
        return out
    cols = Counter(profile['kinds'].values())
    return {'dataset': profile['dataset'], 'notes': profile['notes'],
            'tables': [{'name': t.name, 'source': t.source, 'rows': t.n_rows, 'sampled': len(t.rows),
                        'columns': {c: profile['kinds'][(t.name, c)] for c in t.columns}} for t in profile['tables']],
            'column_kinds': dict(cols),
            'fields': [clean(f) for f in profile['fields']],
            'links': [{k: v for k, v in l.items() if k != 'vocabulary'} for l in profile['links']]}


def field_of(profile, table_suffix: str, column: str, kind: str, anchor: Optional[str] = None):
    for f in profile['fields']:
        if f['table'].endswith(table_suffix) and f['column'] == column and f['kind'] == kind and (anchor is None or f.get('anchor') == anchor):
            return f
    return None
