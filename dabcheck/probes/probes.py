"""Data probes P1-P4 (spec Sec. 2.3): rerun the agent's own query with one harmless change; report only a change.

P1 spelling   `col = 'lit'` / `col IN (...)` on a text column (SQL), or a pandas filter (`steps.Op` kind 'filter'):
              values whose norm equals norm(lit) are added; SQL: notice when the variant's result differs,
              pandas: notice when such values exist (they are the rows the filter leaves out).
P2 join key   equi-join `a.k = b.k`: the condition replaced by key_norm on both sides; notice when more distinct keys
              of `a` match. Counts and 5 example pairs.
P3 date text  text column compared with a date literal: distinct values read with dateutil (dayfirst=False) and
              compared as dates; notice when some rows fall on the other side. Counts and 5 examples.
P4 limit tie  `ORDER BY ... LIMIT k`: the statement with LIMIT k+1; notice when row k+1 equals row k on the keys.

Deterministic, no LLM. Every probe query goes through TaskDatabases.select (one SELECT, row cap, QUERY_TIMEOUT_S);
a timed-out or failing probe is skipped and logged; nothing runs after `deadline_s`.
"""
from __future__ import annotations
import re, time
from collections import Counter
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from .db import NotSelect, QueryTimeout, TaskDatabases
from .norm import key_norm, norm

SCAN_LIMIT = 200_000         # distinct values read from one column
QUERY_TIMEOUT_S = 20.0       # per probe query
RESULT_ROWS = 10_000         # rows read from the agent's statement and its variant
EXAMPLES = 5
MAX_STATEMENTS = 10          # per step
MAX_LIMIT_K = 1000           # P4 only for LIMIT k <= this
VALUE_CHARS = 80
P3_CHECK_EVERY = 500       # P3 checks the deadline every this many values it reads as dates


@dataclass
class Finding:
    probe: str                    # P1 | P2 | P3 | P4
    column: str                   # table.column (P2: a.k=b.k; P4: the ORDER BY keys)
    literal: str                  # the agent's literal ('' for P2; k for P4)
    text: str                     # the finding sentence of the notice
    rows: list = field(default_factory=list)   # the evidence rows

    def key(self) -> List[str]: return [self.probe, self.column, self.literal]


class _Deadline(Exception): pass


class _Skip(Exception): pass


def _q(v: Any) -> str:
    s = str(v)
    if len(s) > VALUE_CHARS: s = s[:VALUE_CHARS] + '...'
    return "'" + s.replace("'", "''") + "'" if isinstance(v, str) else s


def _row(r) -> str:
    return '(' + ', '.join(_q(v) for v in r) + ')'


def _plural(n: int, word: str) -> str: return f'{n} {word}' + ('' if n == 1 else 's')


class _Run:
    def __init__(self, dbs: TaskDatabases, deadline_s: float, log: Optional[list]):
        self.dbs, self.end, self.log = dbs, time.monotonic() + deadline_s, log if log is not None else []
        self.scans: Dict[Tuple[str, str, str], Optional[List[Tuple[Any, int]]]] = {}

    def query(self, alias: str, sql: str, limit: int = RESULT_ROWS) -> List[tuple]:
        left = self.end - time.monotonic()
        if left <= 0: raise _Deadline()
        try:
            return self.dbs.select(alias, sql, limit_rows=limit, timeout_s=min(QUERY_TIMEOUT_S, left))
        except QueryTimeout:
            if time.monotonic() >= self.end: raise _Deadline()
            raise _Skip('timeout')
        except NotSelect as e:
            raise _Skip(f'not_select: {e}')
        except Exception as e:
            raise _Skip(f'error: {type(e).__name__}: {str(e)[:200]}')

    def scan(self, alias: str, table: str, column: str) -> Optional[List[Tuple[Any, int]]]:
        """(value, row count) for up to SCAN_LIMIT distinct non-null values of a column; None if the column is not text."""
        k = (alias, table, column)
        if k not in self.scans:
            rows = self.query(alias, f'SELECT "{column}", COUNT(*) FROM "{table}" WHERE "{column}" IS NOT NULL '
                                     f'GROUP BY "{column}"', limit=SCAN_LIMIT)
            text = [r for r in rows if isinstance(r[0], str)]
            self.scans[k] = [(r[0], int(r[1])) for r in rows] if rows and len(text) == len(rows) else None
        return self.scans[k]


# ------------------------------------------------------------------------------------------- SQL helpers
def _atoms(node):
    from sqlglot import exp
    if isinstance(node, (exp.And, exp.Or)): return _atoms(node.left) + _atoms(node.right)
    if isinstance(node, exp.Paren): return _atoms(node.this)
    return [node]


def _tables_of(sel) -> Dict[str, str]:
    """alias (or name), lower case -> table name, for the base tables directly in this SELECT's FROM / JOINs."""
    from sqlglot import exp
    out = {}
    srcs = [sel.args.get('from_') or sel.args.get('from')] + list(sel.args.get('joins') or [])
    for s in srcs:
        t = getattr(s, 'this', None)
        if isinstance(t, exp.Table) and t.name:
            out[(t.alias_or_name or t.name).lower()] = t.name
    return out


def _resolve(col, sel, schema: Dict[str, List[str]]) -> Optional[Tuple[str, str]]:
    """(table, column) in the schema for a column of this SELECT, or None when it is ambiguous or not a base column."""
    tables = _tables_of(sel)
    lower = {t.lower(): (t, cols) for t, cols in schema.items()}

    def find(tname):
        hit = lower.get(tname.lower())
        if not hit: return None
        t, cols = hit
        c = next((c for c in cols if c.lower() == col.name.lower()), None)
        return (t, c) if c else None

    if col.table:
        tname = tables.get(col.table.lower())
        return find(tname) if tname else None
    hits = [h for h in (find(t) for t in dict.fromkeys(tables.values())) if h]
    return hits[0] if len(hits) == 1 else None


def _swap(node, new, tree, dialect: str) -> str:
    """SQL of `tree` with `node` replaced by `new` (a node or SQL text); the tree is restored afterwards."""
    from sqlglot import exp
    import uuid
    name = f'__dab_ph_{uuid.uuid4().hex}__'          # unique: cannot occur in the agent's own text
    ph = exp.column(name)
    node.replace(ph)
    try:
        sql = tree.sql(dialect=dialect)
    finally:
        ph.replace(node)
    repl = new if isinstance(new, str) else new.sql(dialect=dialect)
    return sql.replace(name, f'({repl})', 1)


def _norm_expr(sql: str, dialect: str) -> str:
    if dialect == 'sqlite': return f'dab_key_norm({sql})'
    return f"ltrim(lower(regexp_replace(CAST({sql} AS TEXT),'[^A-Za-z0-9]','','g')),'0')"


def _rows_key(rows) -> Counter:
    return Counter(tuple(repr(v) for v in r) for r in rows)


def _diff_text(a, b) -> str:
    ca, cb = _rows_key(a), _rows_key(b)
    gone, new = list((ca - cb).elements())[:EXAMPLES], list((cb - ca).elements())[:EXAMPLES]
    fmt = lambda rs: '; '.join('(' + ', '.join(rs_) + ')' for rs_ in rs) or 'none'
    return f'rows only in your result: {fmt(gone)}; rows only with them added: {fmt(new)}'


# ------------------------------------------------------------------------------------------- P1
def _p1_matches(scan, lits: List[str]):
    targets = {norm(l) for l in lits} - {''}
    return [(v, c) for v, c in scan if norm(v) in targets and v not in lits]


def _p1_sql(run, alias, dialect, sql, tree, sel, schema, out):
    from sqlglot import exp
    where = sel.args.get('where')
    for a in _atoms(where.this) if where else []:
        if isinstance(a, exp.EQ):
            col, lit = (a.left, a.right) if isinstance(a.left, exp.Column) else (a.right, a.left)
            if not (isinstance(col, exp.Column) and isinstance(lit, exp.Literal) and lit.is_string): continue
            lits = [lit.this]
        elif isinstance(a, exp.In) and isinstance(a.this, exp.Column) and a.expressions:
            if not all(isinstance(e, exp.Literal) and e.is_string for e in a.expressions): continue
            col, lits = a.this, [e.this for e in a.expressions]
        else: continue
        rc = _resolve(col, sel, schema)
        if rc is None: continue
        try:
            scan = run.scan(alias, *rc)
            if not scan: continue
            added = _p1_matches(scan, lits)
            if not added: continue
            variant = _swap(a, exp.In(this=col.copy(), expressions=[exp.Literal.string(v) for v in lits + [v for v, _ in added]]),
                            tree, dialect)
            before, after = run.query(alias, sql), run.query(alias, variant)
        except _Skip as e:
            run.log.append({'probe': 'P1', 'column': '.'.join(rc), 'skipped': str(e)}); continue
        if len(before) >= RESULT_ROWS or len(after) >= RESULT_ROWS:      # cut results without a total order: no verdict
            run.log.append({'probe': 'P1', 'column': '.'.join(rc), 'skipped': 'result_rows_cap'}); continue
        if _rows_key(before) == _rows_key(after): continue
        matched = [l for l in lits if norm(l) in {norm(v) for v, _ in added}]
        exact = sum(c for v, c in scan if v in lits)
        col_name = '.'.join(rc)
        cond = f"= {_q(lits[0])}" if len(lits) == 1 else f"IN ({', '.join(_q(l) for l in lits)})"
        text = (f"{col_name} {cond} matches {_plural(exact, 'row')}; the column also holds "
                f"{', '.join(f'{_q(v)} ({c})' for v, c in added[:EXAMPLES])} (same letters and digits, different case, "
                f"spacing or punctuation), and with them in the filter the query result changes: {_diff_text(before, after)}")
        out.append(Finding('P1', col_name, '|'.join(matched), text, [[v, c] for v, c in added[:20]]))


def _p1_pandas(run, ops, schemas, out):
    for op in ops:
        if op.kind != 'filter' or not op.context: continue          # SQL filters have no Python context
        lits = [l for l in op.literals if re.search(r'[A-Za-z]', l)]
        if not lits: continue
        for c in op.columns:
            if not re.fullmatch(r'\w+', c): continue
            cands = [(a, t, cc) for a, sc in schemas.items() for t, cols in sc.items() for cc in cols if cc.lower() == c.lower()]
            for alias, table, column in cands[:5]:
                try: scan = run.scan(alias, table, column)
                except _Skip as e:
                    run.log.append({'probe': 'P1', 'column': f'{table}.{column}', 'skipped': str(e)}); continue
                if not scan: continue
                added = _p1_matches(scan, lits)
                if not added: continue
                matched = [l for l in lits if norm(l) in {norm(v) for v, _ in added}]
                exact = sum(n for v, n in scan if v in matched)
                col_name = f'{table}.{column}'
                text = (f"the Python filter on {c} == {_q(matched[0])} matches {_plural(exact, 'row')} of {col_name}; "
                        f"the column also holds {', '.join(f'{_q(v)} ({n})' for v, n in added[:EXAMPLES])} "
                        f"(same letters and digits, different case, spacing or punctuation), which the filter leaves out")
                out.append(Finding('P1', col_name, '|'.join(matched), text, [[v, n] for v, n in added[:20]]))


# ------------------------------------------------------------------------------------------- P2
def _p2(run, alias, dialect, tree, sel, schema, out):
    from sqlglot import exp
    eqs = []
    for j in sel.args.get('joins') or []:
        on = j.args.get('on')
        if on is not None: eqs += [a for a in _atoms(on) if isinstance(a, exp.EQ)]
    where = sel.args.get('where')
    if where is not None: eqs += [a for a in _atoms(where.this) if isinstance(a, exp.EQ)]
    for a in eqs:
        l, r = a.left, a.right
        if not (isinstance(l, exp.Column) and isinstance(r, exp.Column)): continue
        rl, rr = _resolve(l, sel, schema), _resolve(r, sel, schema)
        if not rl or not rr or (rl == rr and (l.table or '') == (r.table or '')): continue
        ls, rs = l.sql(dialect=dialect), r.sql(dialect=dialect)
        nl, nr = _norm_expr(ls, dialect), _norm_expr(rs, dialect)
        base = sel.copy()
        target = next(n for n in base.find_all(exp.EQ) if n.sql() == a.sql())
        for k in ('group', 'having', 'order', 'limit', 'offset', 'distinct'): base.set(k, None)
        top = tree.args.get('with')
        if top is not None and base.args.get('with') is None: base.set('with', top.copy())
        base = base.where(f'{ls} IS NOT NULL AND {rs} IS NOT NULL', dialect=dialect, copy=False)
        count = base.copy()
        count.set('expressions', [exp.maybe_parse(f'COUNT(DISTINCT CAST({ls} AS TEXT))', dialect=dialect)])
        t_count = next(n for n in count.find_all(exp.EQ) if n.sql() == target.sql())
        ncond = f"{nl} = {nr} AND {nl} <> ''"
        ex = base.copy()
        ex.set('expressions', [exp.maybe_parse(f'CAST({ls} AS TEXT)', dialect=dialect), exp.maybe_parse(f'CAST({rs} AS TEXT)', dialect=dialect)])
        ex.set('distinct', exp.Distinct())
        ex = ex.where(f'CAST({ls} AS TEXT) <> CAST({rs} AS TEXT)', dialect=dialect, copy=False).limit(EXAMPLES, copy=False)
        t_ex = next(n for n in ex.find_all(exp.EQ) if n.sql() == target.sql())
        name = f"{'.'.join(rl)} = {'.'.join(rr)}"
        try:
            raw = run.query(alias, count.sql(dialect=dialect))[0][0] or 0
            normed = run.query(alias, _swap(t_count, ncond, count, dialect))[0][0] or 0
            if normed <= raw: continue
            pairs = run.query(alias, _swap(t_ex, ncond, ex, dialect), limit=EXAMPLES)
        except _Skip as e:
            run.log.append({'probe': 'P2', 'column': name, 'skipped': str(e)}); continue
        text = (f"in the join {name}, {raw} distinct {'.'.join(rl)} values match as written and {normed} distinct "
                f"match when both keys are compared without case, punctuation and leading zeros; examples: "
                + ', '.join(f'{_q(p[0])} ~ {_q(p[1])}' for p in pairs))
        out.append(Finding('P2', name, '', text, [list(p) for p in pairs]))


# ------------------------------------------------------------------------------------------- P3
_ISO = re.compile(r'^\s*\d{4}-\d{2}')
_DATEISH = re.compile(r'\d{1,4}[/.\-]\d{1,2}[/.\-]\d{1,4}|[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\.?\s+\d{4}')
_OPS = {'>=': lambda a, b: a >= b, '>': lambda a, b: a > b, '<=': lambda a, b: a <= b, '<': lambda a, b: a < b,
        '=': lambda a, b: a == b, '!=': lambda a, b: a != b}


def _lit_date(s: str):
    import datetime as dt
    m = re.match(r'^\s*(\d{4})-(\d{2})(?:-(\d{2}))?\s*$', s)
    if not m: return None
    try: return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3) or 1))
    except ValueError: return None


def _parse_date(v: str):
    if _ISO.match(v) or not _DATEISH.search(v): return None
    from dateutil import parser
    try: return parser.parse(v, dayfirst=False).date()
    except (ValueError, OverflowError, TypeError): return None


def _p3(run, alias, dialect, sel, schema, out):
    from sqlglot import exp
    CMP = {exp.GTE: '>=', exp.GT: '>', exp.LTE: '<=', exp.LT: '<', exp.EQ: '=', exp.NEQ: '!='}
    FLIP = {'>=': '<=', '<=': '>=', '>': '<', '<': '>', '=': '=', '!=': '!='}
    where = sel.args.get('where')
    for a in _atoms(where.this) if where else []:
        conds = []          # [(cmp, literal text)]
        if type(a) in CMP:
            if isinstance(a.left, exp.Column) and isinstance(a.right, exp.Literal) and a.right.is_string:
                col, conds = a.left, [(CMP[type(a)], a.right.this)]
            elif isinstance(a.right, exp.Column) and isinstance(a.left, exp.Literal) and a.left.is_string:
                col, conds = a.right, [(FLIP[CMP[type(a)]], a.left.this)]
            else: continue
        elif isinstance(a, exp.Between) and isinstance(a.this, exp.Column):
            lo, hi = a.args.get('low'), a.args.get('high')
            if not all(isinstance(x, exp.Literal) and x.is_string for x in (lo, hi)): continue
            col, conds = a.this, [('>=', lo.this), ('<=', hi.this)]
        else: continue
        dated = [(c, s, _lit_date(s)) for c, s in conds]
        if not all(d for _, _, d in dated): continue
        rc = _resolve(col, sel, schema)
        if rc is None: continue
        try: scan = run.scan(alias, *rc)
        except _Skip as e:
            run.log.append({'probe': 'P3', 'column': '.'.join(rc), 'skipped': str(e)}); continue
        if not scan: continue
        flipped = []
        for i, (v, n) in enumerate(scan):
            if i % P3_CHECK_EVERY == 0 and time.monotonic() >= run.end: raise _Deadline()
            d = _parse_date(v)
            if d is None: continue
            as_text = all(_OPS[c](v, s) for c, s, _ in dated)
            as_date = all(_OPS[c](d, ld) for c, _, ld in dated)
            if as_text != as_date: flipped.append((v, n, d, as_text))
        if not flipped: continue
        rows = sum(n for _, n, _, _ in flipped)
        col_name = '.'.join(rc)
        cond = ' AND '.join(f'{col_name} {c} {_q(s)}' for c, s, _ in dated)
        ex = ', '.join(f"{_q(v)} ({_plural(n, 'row')}, read as {d.isoformat()}: {'kept' if t else 'dropped'} as text, "
                       f"{'dropped' if t else 'kept'} as a date)" for v, n, d, t in flipped[:EXAMPLES])
        text = (f"{cond} compares text; {_plural(rows, 'row')} ({_plural(len(flipped), 'distinct value')}) not written as "
                f"YYYY-MM-DD fall on the other side when read as dates, e.g. {ex}")
        out.append(Finding('P3', col_name, ' '.join(s for _, s, _ in dated), text, [[v, n, d.isoformat()] for v, n, d, _ in flipped[:20]]))


# ------------------------------------------------------------------------------------------- P4
def _p4(run, alias, dialect, tree, out):
    from sqlglot import exp
    if not isinstance(tree, exp.Select): return
    order, limit = tree.args.get('order'), tree.args.get('limit')
    if order is None or limit is None: return
    n = limit.args.get('expression') or limit.this
    if not (isinstance(n, exp.Literal) and not n.is_string and str(n.this).isdigit()): return
    k = int(n.this)
    if not 1 <= k <= MAX_LIMIT_K: return
    var = tree.copy()
    exprs = list(var.expressions)
    has_star = any(isinstance(e, exp.Star) or (isinstance(e, exp.Column) and isinstance(e.this, exp.Star)) for e in exprs)
    width = len(exprs)
    idx, extra = [], []
    for o in order.expressions:
        e = o.this
        pos = None
        if isinstance(e, exp.Literal) and not e.is_string and str(e.this).isdigit() and not has_star:
            pos = int(e.this) - 1
        elif not has_star:
            for i, s in enumerate(exprs):
                if (isinstance(e, exp.Column) and not e.table and s.alias and s.alias.lower() == e.name.lower()) \
                        or s.sql() == e.sql() or (isinstance(s, exp.Alias) and s.this.sql() == e.sql()):
                    pos = i; break
        if pos is None:
            if tree.args.get('distinct') or (isinstance(e, exp.Literal)): return
            extra.append(exp.alias_(e.copy(), f'__dab_o{len(extra)}')); pos = ('extra', len(extra) - 1)
        idx.append(pos)
    if extra: var.set('expressions', exprs + extra)
    var = var.limit(k + 1, copy=False)
    keys = ', '.join(o.sql(dialect=dialect) for o in order.expressions)
    try:
        rows = run.query(alias, var.sql(dialect=dialect), limit=k + 1)
    except _Skip as e:
        run.log.append({'probe': 'P4', 'column': keys, 'skipped': str(e)}); return
    if len(rows) != k + 1: return

    def kv(r):
        return tuple(r[len(r) - len(extra) + p[1]] if isinstance(p, tuple) else r[p] for p in idx)
    if kv(rows[k - 1]) != kv(rows[k]): return
    shown = [r[:len(r) - len(extra)] if extra else r for r in rows[k - 1:k + 1]]
    text = (f"ORDER BY {keys} LIMIT {k}: row {k + 1} has the same ordering value{'s' if len(idx) > 1 else ''} "
            f"({', '.join(_q(v) for v in kv(rows[k]))}) as row {k}, so which rows make the top {k} is not decided by the "
            f"ordering; row {k}: {_row(shown[0])}, row {k + 1}: {_row(shown[1])}")
    out.append(Finding('P4', keys, str(k), text, [list(r) for r in shown]))


# ------------------------------------------------------------------------------------------- entry
def probe_step(step_text: str, ops: list, dbs: TaskDatabases, deadline_s: float = 60, log: Optional[list] = None) -> List[Finding]:
    """Findings of P1-P4 on one step's SQL statements and pandas filters. Never raises; skips go to `log`."""
    from ..methods import pick_database
    from ..midrun.steps import sql_statements
    run = _Run(dbs, deadline_s, log)
    out: List[Finding] = []
    try:
        if time.monotonic() >= run.end: raise _Deadline()
        stmts = sql_statements(step_text)[:MAX_STATEMENTS]
        has_pandas = any(o.kind == 'filter' and o.context for o in ops or [])
        if not stmts and not has_pandas: return []
        schemas = dbs.schemas()
        for a, err in dbs.errors.items(): run.log.append({'database': a, 'skipped': err})
        ns = {a: SimpleNamespace(tables=list(sc)) for a, sc in schemas.items()}
        import sqlglot
        from sqlglot import exp
        for sql in stmts:
            alias = pick_database(sql, ns)
            if alias is None: run.log.append({'statement': sql[:200], 'skipped': 'no_database'}); continue
            dialect = dbs.dialect(alias)
            try:
                tree = sqlglot.parse_one(sql, read=dialect)
                sql_d = tree.sql(dialect=dialect)
            except Exception as e:
                run.log.append({'statement': sql[:200], 'skipped': f'parse: {str(e)[:100]}'}); continue
            schema = schemas[alias]
            for sel in list(tree.find_all(exp.Select)):
                for fn in (lambda: _p1_sql(run, alias, dialect, sql_d, tree, sel, schema, out),
                           lambda: _p2(run, alias, dialect, tree, sel, schema, out),
                           lambda: _p3(run, alias, dialect, sel, schema, out)):
                    try: fn()
                    except (_Deadline, _Skip): raise
                    except Exception as e: run.log.append({'statement': sql[:200], 'error': f'{type(e).__name__}: {str(e)[:200]}'})
            try: _p4(run, alias, dialect, tree, out)
            except (_Deadline, _Skip): raise
            except Exception as e: run.log.append({'statement': sql[:200], 'error': f'{type(e).__name__}: {str(e)[:200]}'})
        _p1_pandas(run, ops or [], schemas, out)
    except _Deadline:
        run.log.append({'skipped': 'deadline'})
    except _Skip as e:
        run.log.append({'skipped': str(e)})
    except Exception as e:
        run.log.append({'error': f'{type(e).__name__}: {str(e)[:200]}'})
    seen, uniq = set(), []
    for f in out:
        k = tuple(f.key())
        if k not in seen: seen.add(k); uniq.append(f)
    return uniq
