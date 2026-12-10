"""Operations a data-agent step performs, recovered from its code without running it.

A step is one tool call: a SQL statement, a MongoDB query document, or Python (pandas or plain loops over
records). Each is reduced to a list of `Op`:

  date_filter  a filter on a date column, with the calendar window it implies (first / last day kept)
  filter       any other filter (column, operator, value)
  join         a join or merge, with its kind (inner / left / ...) and keys
  aggregate    an aggregate function, with its grouping keys
  rank         an ordering that picks winners (ORDER BY .. LIMIT, nlargest, idxmin, max(key=...))
  asof         evidence of a dated selection ("latest record per key", window function, date-vs-date comparison)
  dedup        evidence of de-duplication (DISTINCT, nunique, drop_duplicates, set())

The step checker (`check.py`) compares these with the intent card. Nothing here calls an LLM, and nothing is
executed: unparseable code yields fewer ops, never an error.
"""
from __future__ import annotations
import ast, calendar, datetime as dt, json, re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class Op:
    kind: str
    column: str = ''
    detail: Dict[str, Any] = field(default_factory=dict)
    text: str = ''
    lang: str = ''

    def as_dict(self) -> Dict[str, Any]:
        return {'kind': self.kind, 'column': self.column, 'detail': self.detail, 'text': self.text, 'lang': self.lang}


# ------------------------------------------------------------------ date literals and windows

@dataclass
class Lit:
    kind: str                       # day | month | year | int | other
    date: Optional[dt.date] = None  # first day the literal denotes
    num: Optional[int] = None
    has_time: bool = False
    raw: str = ''


_ISO = re.compile(r'^\s*(\d{4})(?:[-/](\d{1,2})(?:[-/](\d{1,2}))?)?(?P<time>[T ]\d{1,2}:\d{2}[^%]*)?\s*$')
_DATEY = {'date', 'time', 'datetime', 'timestamp', 'day', 'month', 'year', 'created', 'updated', 'modified', 'signed', 'closed',
          'opened', 'dt', 'ts', 'period', 'quarter', 'effective', 'expiry', 'expires', 'issued', 'granted', 'filed',
          'published', 'posted', 'due', 'birth', 'dob', 'start', 'end', 'when'}


def tokens(name: str) -> set:
    s = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', str(name))
    return {t for t in re.split(r'[^a-zA-Z0-9]+', s.lower()) if t}


def datey(name: str) -> bool:
    """Does a column name look like a date or time column?"""
    t = tokens(name)
    return bool(t & _DATEY) or any(x.endswith(('date', 'time')) for x in t)


def bare(name: str) -> str:
    """'o.CreatedDate' / 'Opportunity.CreatedDate' -> 'CreatedDate'."""
    return str(name).strip().strip('"`[]').split('.')[-1].strip('"`[]')


def lit_from_str(s: str) -> Lit:
    m = _ISO.match(s)
    if not m: return Lit('other', raw=s)
    y, mo, d = int(m.group(1)), m.group(2), m.group(3)
    if not 1900 <= y <= 2100: return Lit('other', raw=s)
    try:
        if d: return Lit('day', dt.date(y, int(mo), int(d)), has_time=bool(m.group('time')), raw=s)
        if mo: return Lit('month', dt.date(y, int(mo), 1), raw=s)
    except ValueError: return Lit('other', raw=s)
    return Lit('year', dt.date(y, 1, 1), num=y, raw=s)


def lit_from_value(v: Any) -> Lit:
    if isinstance(v, bool): return Lit('other', raw=repr(v))
    if isinstance(v, int): return Lit('int', num=v, raw=str(v))
    if isinstance(v, str): return lit_from_str(v)
    return Lit('other', raw=repr(v)[:60])


def _month_end(d: dt.date) -> dt.date:
    return dt.date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


class Bounds:
    """The window a set of predicates on one column implies. `lo` / `hi` are the first / last day kept."""

    def __init__(self):
        self.lo: Optional[dt.date] = None; self.hi: Optional[dt.date] = None
        self.month: Optional[int] = None    # month-of-year equality without a year
        self.lo_open = False                # lower bound came from "> day": the day itself is kept only for timestamps
        self.hi_date_literal = False        # upper bound came from "<= 'YYYY-MM-DD'": cuts the last day for timestamps
        self.dynamic = False                # a bound computed at run time (today - 5 months): the window is unknown
        self.disjunct = False               # a predicate sat under OR: the predicates do not form one window
        self.texts: List[str] = []; self.table = ''; self.touched = False
        self.preds: List[Dict[str, Any]] = []     # Python predicates as written: op, part, literal, how the value is read
        self.sources: set = set()                  # where the filtered records come from (stored results, tables of the SQL that loaded them)

    def _lo(self, d, open_=False):
        if self.lo is None or d > self.lo: self.lo, self.lo_open = d, open_
        self.touched = True

    def _hi(self, d, date_literal=False):
        if self.hi is None or d < self.hi: self.hi, self.hi_date_literal = d, date_literal
        self.touched = True

    def apply(self, part: Optional[str], op: str, lit: Lit) -> bool:
        """Fold one predicate in. `part` is the piece of the column compared (year, month, ym, y, trunc_month, ...);
        `op` is one of == >= > < <= prefix. Returns False when the predicate is not a date predicate."""
        if lit.kind == 'int':
            if part == 'month' and 1 <= (lit.num or 0) <= 12:
                if op == '==': self.month = lit.num; self.touched = True
                return True
            if part in ('year', 'y') and 1900 <= (lit.num or 0) <= 2100:
                lit = Lit('year', dt.date(lit.num, 1, 1), num=lit.num, raw=lit.raw)
            else: return False
        if lit.kind == 'year':
            y = lit.num; first, last = dt.date(y, 1, 1), dt.date(y, 12, 31); whole = part in ('year', 'y')
            if op in ('==', 'prefix'): self._lo(first); self._hi(last)
            elif op == '>=': self._lo(first)
            elif op == '>': self._lo(dt.date(y + 1, 1, 1) if whole else first)
            elif op == '<': self._hi(dt.date(y - 1, 12, 31))
            elif op == '<=': self._hi(last if whole else dt.date(y - 1, 12, 31))   # '2023-04-01' <= '2023' is false
            return True
        if lit.kind == 'month':
            first, last = lit.date, _month_end(lit.date); whole = part == 'ym'
            if op in ('==', 'prefix'): self._lo(first); self._hi(last)
            elif op == '>=': self._lo(first)
            elif op == '>': self._lo(last + dt.timedelta(days=1) if whole else first)
            elif op == '<': self._hi(first - dt.timedelta(days=1))
            elif op == '<=': self._hi(last if whole else first - dt.timedelta(days=1))
            return True
        if lit.kind == 'day':
            d = lit.date
            if op in ('==', 'prefix'):
                if part == 'trunc_month' and d.day == 1: self._lo(d); self._hi(_month_end(d))
                elif part == 'trunc_year' and (d.month, d.day) == (1, 1): self._lo(d); self._hi(dt.date(d.year, 12, 31))
                else: self._lo(d); self._hi(d)
            elif op == '>=': self._lo(d)
            elif op == '>': self._lo(d, open_=not lit.has_time)
            elif op == '<': self._hi(d - dt.timedelta(days=1) if not lit.has_time else d)
            elif op == '<=': self._hi(d, date_literal=not lit.has_time and part != 'date')   # a column cut to its date is safe
            return True
        return False

    def op(self, column: str, lang: str) -> Op:
        lo, hi = self.lo, self.hi
        if self.disjunct or (lo and hi and lo > hi): lo = hi = None; self.dynamic = True     # an OR, or several windows in one step
        if self.month and lo and hi and lo.year == hi.year and (lo.month, lo.day, hi.month, hi.day) == (1, 1, 12, 31):
            lo = dt.date(lo.year, self.month, 1); hi = _month_end(lo)     # year == Y and month == M
        d = {'lo': lo.isoformat() if lo else None, 'hi': hi.isoformat() if hi else None}
        if self.month and not (lo and hi and lo.month == hi.month == self.month): d['month_of_year'] = self.month
        if self.lo_open and lo: d['lo_open'] = True
        if self.hi_date_literal and hi: d['hi_date_literal'] = True
        if self.dynamic and not (lo or hi): d['dynamic'] = True
        if self.preds and not self.dynamic and not self.disjunct: d['preds'] = self.preds
        if self.sources: d['sources'] = sorted(self.sources)
        if self.table: d['table'] = self.table
        return Op('date_filter', column, d, '; '.join(dict.fromkeys(self.texts))[:240], lang)


def _flip(op: str) -> str: return {'>': '<', '<': '>', '>=': '<=', '<=': '>='}.get(op, op)


def _is_date_predicate(column: str, part: Optional[str], lit: Lit) -> bool:
    if lit.kind in ('day', 'month'): return True
    if lit.kind == 'year': return part in ('year', 'y') or datey(column)
    if lit.kind == 'int': return (part in ('year', 'y') and 1900 <= (lit.num or 0) <= 2100) or (part == 'month' and 1 <= (lit.num or 0) <= 12) \
        or ('year' in tokens(column) and 1900 <= (lit.num or 0) <= 2100)
    return False


class _Collector:
    """Shared by the SQL, Python and Mongo extractors: turns predicates into date_filter / filter ops."""

    def __init__(self, lang: str):
        self.lang = lang; self.bounds: Dict[str, Bounds] = {}; self.ops: List[Op] = []

    def predicate(self, column: str, part: Optional[str], op: str, lit: Lit, text: str, table: str = '', disjunct: bool = False,
                  via: Optional[str] = None, mode: Optional[str] = None, src=()):
        col = bare(column)
        if not col: return
        if lit.kind == 'int' and part is None and 'year' in tokens(col): part = 'year'
        if lit.kind == 'other' and op in ('>=', '>', '<', '<=') and (datey(col) or part):     # date('now', '-5 months')
            return self.dynamic(col, text, table)
        if op in ('==', '>=', '>', '<', '<=', 'prefix') and _is_date_predicate(col, part, lit):
            b = self.bounds.setdefault(col, Bounds())
            if b.apply(part, op, lit):
                b.texts.append(text[:160]); b.table = b.table or table; b.disjunct = b.disjunct or disjunct; b.sources.update(src)
                if via is not None:
                    b.preds.append({'op': mode or op, 'part': part, 'lit': lit.raw, 'kind': lit.kind, 'num': lit.num, 'via': via, 'has_time': lit.has_time})
                return
        self.ops.append(Op('filter', col, {'op': op, 'value': lit.raw[:80], **({'table': table} if table else {}), **({'sources': sorted(src)} if src else {})},
                           text[:160], self.lang))

    def dynamic(self, column: str, text: str, table: str = '', src=()):
        """A date column compared with a value computed at run time: a date filter whose window is unknown."""
        b = self.bounds.setdefault(bare(column) or '?', Bounds())
        b.touched = b.dynamic = True; b.texts.append(text[:160]); b.table = b.table or table; b.sources.update(src)

    def between(self, column: str, part: Optional[str], lo: Lit, hi: Lit, text: str, table: str = '', disjunct: bool = False,
                via: Optional[str] = None, src=()):
        self.predicate(column, part, '>=', lo, text, table, disjunct, via, src=src); self.predicate(column, part, '<=', hi, text, table, disjunct, via, src=src)

    def finish(self) -> List[Op]:
        return [b.op(c, self.lang) for c, b in self.bounds.items() if b.touched] + self.ops


# ------------------------------------------------------------------ SQL

_SQL_PART = [(re.compile(r"%Y-%m(?!-)"), 'ym'), (re.compile(r"'%Y'"), 'y'), (re.compile(r"'%m'"), 'month'),
             (re.compile(r'(?i)\b(?:YEAR\s*\(|EXTRACT\s*\(\s*YEAR\b|DATE_PART\s*\(\s*\'year\')'), 'year'),
             (re.compile(r'(?i)\b(?:MONTH\s*\(|EXTRACT\s*\(\s*MONTH\b|DATE_PART\s*\(\s*\'month\')'), 'month'),
             (re.compile(r"(?i)\bDATE_TRUNC\s*\(\s*'month'"), 'trunc_month'), (re.compile(r"(?i)\bDATE_TRUNC\s*\(\s*'year'"), 'trunc_year'),
             (re.compile(r"(?i)(?:\bDATE\s*\(|\bAS\s+DATE\b|::\s*DATE\b|%Y-%m-%d'|\bDATE_TRUNC\s*\(\s*'day')"), 'date')]
_SQL_SUBSTR = re.compile(r'(?i)\b(?:SUBSTR(?:ING)?\s*\([^,]+,\s*1\s*,\s*(\d+)\s*\)|LEFT\s*\([^,]+,\s*(\d+)\s*\))')
_AGG = {'avg': 'mean', 'sum': 'sum', 'count': 'count', 'min': 'min', 'max': 'max', 'median': 'median', 'stddev': 'std',
        'approxdistinct': 'count_distinct', 'countif': 'count', 'quantile': 'quantile', 'percentilecont': 'quantile'}


def _sql_part(text: str) -> Optional[str]:
    for rx, part in _SQL_PART:
        if rx.search(text): return part
    m = _SQL_SUBSTR.search(text)
    if m: return {4: 'y', 7: 'ym', 10: 'date'}.get(int(m.group(1) or m.group(2)))
    return None


def ops_from_sql(sql: str, dialect: Optional[str] = None) -> List[Op]:
    try:
        import sqlglot
        from sqlglot import exp
        stmts = sqlglot.parse(sql, read=dialect, error_level=sqlglot.ErrorLevel.IGNORE)
    except Exception: return []
    out: List[Op] = []
    for stmt in stmts:
        if stmt is None: continue
        try: out += _sql_statement(stmt, exp)
        except Exception: continue      # an unusual tree is skipped, never fatal
    return out


def _sql_statement(stmt, exp) -> List[Op]:
    aliases = {t.alias_or_name: t.name for t in stmt.find_all(exp.Table) if t.name}
    c = _Collector('sql'); ops: List[Op] = []

    def side(node):
        """('col', name, part, table) | ('lit', Lit) | None"""
        if node is None or node.find(exp.Subquery) is not None or isinstance(node, exp.Subquery): return None
        cols = [x for x in node.find_all(exp.Column)]
        names = {x.name for x in cols}
        if len(names) == 1:
            col = cols[0]
            return ('col', col.name, _sql_part(node.sql()) if not isinstance(node, exp.Column) else None, aliases.get(col.table, col.table or ''))
        if names: return None
        if isinstance(node, (exp.Sub, exp.Add)) or node.find(exp.Interval, exp.CurrentDate, exp.CurrentTimestamp, exp.Anonymous) is not None:
            return ('dyn',)                      # DATE '2023-01-16' - INTERVAL '5 months', date('now', ...)
        lit = node if isinstance(node, exp.Literal) else node.find(exp.Literal)
        if lit is None: return None
        if lit.is_string: return ('lit', lit_from_str(lit.this))
        try: return ('lit', lit_from_value(int(lit.this)))
        except ValueError: return ('lit', Lit('other', raw=str(lit.this)))

    binary = {exp.EQ: '==', exp.GT: '>', exp.GTE: '>=', exp.LT: '<', exp.LTE: '<='}
    def under_or(node):
        """True when the predicate sits under an OR that involves other columns; an OR over one column (two spellings
        of the same month) still describes that column, and contradictory bounds are dropped later."""
        p, top = node.parent, None
        while p is not None and isinstance(p, (exp.And, exp.Or, exp.Paren, exp.Not)):
            if isinstance(p, exp.Or): top = p
            p = p.parent
        return top is not None and len({x.name for x in top.find_all(exp.Column)}) > 1

    def negated(node):
        if node.args.get('negate'): return True               # name NOT LIKE '..' is Like(negate=True) in recent sqlglot
        p = node.parent
        while isinstance(p, exp.Paren): p = p.parent
        return isinstance(p, exp.Not)

    # rows dropped by a text test: name NOT LIKE '%>%', status <> 'cancelled', kind NOT IN ('a', 'b')
    for node in stmt.find_all(exp.NEQ, exp.Like, exp.ILike, exp.In, exp.EQ):
        if not isinstance(node, exp.NEQ) and not negated(node): continue
        if node.find_ancestor(exp.Where) is None: continue
        a = side(node.this)
        if not a or a[0] != 'col' or (isinstance(node, exp.In) and node.args.get('query')): continue
        lits = list(node.expressions) if isinstance(node, exp.In) else [node.expression]
        vals = [str(l.this) for l in lits if isinstance(l, exp.Literal) and l.is_string]
        if not vals or len(vals) != len(lits): continue
        how = 'not like' if isinstance(node, (exp.Like, exp.ILike)) else 'not in' if isinstance(node, exp.In) else '!='
        ops.append(Op('exclude', bare(a[1]), {'op': how, 'values': vals[:12], **({'table': a[3]} if a[3] else {})}, node.sql()[:160], 'sql'))

    for node in stmt.find_all(exp.EQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Like, exp.ILike, exp.Between, exp.In):
        if negated(node): continue
        text = node.sql(); alt = under_or(node)
        if isinstance(node, exp.Between):
            a, lo, hi = side(node.this), side(node.args.get('low')), side(node.args.get('high'))
            if a and lo and hi and a[0] == 'col' and lo[0] == 'lit' and hi[0] == 'lit': c.between(a[1], a[2], lo[1], hi[1], text, a[3], alt)
            elif a and a[0] == 'col' and (datey(a[1]) or a[2]) and 'dyn' in ((lo or ('',))[0], (hi or ('',))[0]): c.dynamic(a[1], text, a[3])
            continue
        if isinstance(node, exp.In):
            a = side(node.this)
            if a and a[0] == 'col' and not node.args.get('query'):
                vals = [side(e) for e in node.expressions]
                lits = [v[1] for v in vals if v and v[0] == 'lit']
                _in_list(c, a[1], a[2], lits, text, a[3])
            continue
        a, b = side(node.this), side(node.expression)
        if not a or not b: continue
        if isinstance(node, (exp.Like, exp.ILike)):
            if a[0] == 'col' and b[0] == 'lit': _like(c, a[1], a[2], b[1].raw, text, a[3], alt)
            continue
        op = binary[type(node)]
        if a[0] == 'col' and b[0] == 'col':
            if op != '==' and (datey(a[1]) or datey(b[1])):
                ops.append(Op('asof', a[1], {'how': 'date-vs-date comparison', 'other': b[1]}, text[:160], 'sql'))
            continue
        if a[0] in ('lit', 'dyn') and b[0] == 'col': a, b, op = b, a, _flip(op)
        if a[0] == 'col' and b[0] == 'lit': c.predicate(a[1], a[2], op, b[1], text, a[3], alt)
        elif a[0] == 'col' and b[0] == 'dyn' and op != '==' and (datey(a[1]) or a[2]): c.dynamic(a[1], text, a[3])
    ops = c.finish() + ops

    for j in stmt.find_all(exp.Join):
        side_, kind = (j.side or '').lower(), (j.kind or '').lower()
        how = side_ or ('cross' if kind == 'cross' else kind if kind in ('semi', 'anti') else 'inner')
        on = j.args.get('on')
        keys = list(dict.fromkeys(x.name for x in on.find_all(exp.Column))) if on is not None else []
        right = j.this.alias_or_name if hasattr(j.this, 'alias_or_name') else ''
        right = aliases.get(right, right)
        if 'asof' in str(j.args.get('method') or '').lower():
            ops.append(Op('asof', keys[0] if keys else '', {'how': 'ASOF JOIN'}, j.sql()[:160], 'sql'))
        ops.append(Op('join', keys[0] if keys else '', {'how': how, 'right': right, 'keys': keys}, j.sql()[:160], 'sql'))

    for a in stmt.find_all(exp.AggFunc):
        name = _AGG.get(type(a).__name__.lower())
        if not name: continue
        if name == 'count' and a.find(exp.Distinct) is not None: name = 'count_distinct'
        col = a.find(exp.Column)
        sel = a.find_ancestor(exp.Select)
        grp = sel.args.get('group') if sel is not None else None
        by = [g.name or g.sql()[:40] for g in grp.expressions] if grp is not None else []
        ops.append(Op('aggregate', col.name if col is not None else '', {'func': name, 'by': by}, a.sql()[:120], 'sql'))
    if stmt.find(exp.Distinct) is not None: ops.append(Op('dedup', '', {'how': 'DISTINCT'}, '', 'sql'))

    for sel in stmt.find_all(exp.Select):
        order, limit = sel.args.get('order'), sel.args.get('limit')
        if order is None or limit is None or not order.expressions: continue
        first = order.expressions[0]
        try: n = int(limit.expression.this)
        except (AttributeError, ValueError, TypeError): n = None
        col = first.find(exp.Column)
        ops.append(Op('rank', col.name if col is not None else '',
                      {'direction': 'desc' if first.args.get('desc') else 'asc', 'limit': n, 'by': first.this.sql()[:80], 'via': 'ORDER BY .. LIMIT'},
                      (order.sql() + ' ' + limit.sql())[:160], 'sql'))
    for w in stmt.find_all(exp.Window):
        if w.args.get('order') is not None:
            col = w.args['order'].find(exp.Column)
            ops.append(Op('asof', col.name if col is not None else '', {'how': 'window function'}, w.sql()[:160], 'sql'))
    d = stmt.find(exp.Distinct)
    if d is not None and d.args.get('on') is not None: ops.append(Op('asof', '', {'how': 'DISTINCT ON'}, d.sql()[:120], 'sql'))
    return ops


_LIKE_DATE = re.compile(r'^%?(\d{4}(?:-\d{2}(?:-\d{2})?)?)[-/]?%$')


def _like(c: _Collector, column, part, pattern: str, text, table='', disjunct=False):
    m = _LIKE_DATE.match(pattern)
    if m: c.predicate(column, part, 'prefix', lit_from_str(m.group(1)), text, table, disjunct)
    else: c.ops.append(Op('filter', bare(column), {'op': 'like', 'value': pattern[:80]}, text[:160], c.lang))


def _in_list(c: _Collector, column, part, lits: List[Lit], text, table=''):
    """IN (...): consecutive years become a window; anything else is a plain filter."""
    col = bare(column)
    if part is None and 'year' in tokens(col): part = 'year'
    years = sorted({l.num for l in lits if l.kind in ('int', 'year') and l.num and 1900 <= l.num <= 2100})
    if lits and len(years) == len(lits) and part in ('year', 'y') and years == list(range(years[0], years[-1] + 1)):
        c.predicate(col, part, '>=', Lit('int', num=years[0], raw=str(years[0])), text, table)
        c.predicate(col, part, '<=', Lit('int', num=years[-1], raw=str(years[-1])), text, table)
    else:
        c.ops.append(Op('filter', col, {'op': 'in', 'value': ', '.join(l.raw for l in lits)[:80]}, text[:160], c.lang))


# ------------------------------------------------------------------ MongoDB query documents

_MONGO_OP = {'$gte': '>=', '$gt': '>', '$lt': '<', '$lte': '<=', '$eq': '=='}
_MONGO_PREFIX = re.compile(r'^\^(\d{4}(?:-\d{2}(?:-\d{2})?)?)')


def _mongo_lit(v: Any) -> Lit:
    if isinstance(v, dict) and '$date' in v: v = v['$date']
    return lit_from_value(v)


def _mongo_match(c: _Collector, d: Any):
    if not isinstance(d, dict): return
    for k, v in d.items():
        if k in ('$and', '$or', '$nor') and isinstance(v, list):
            for sub in v: _mongo_match(c, sub)
        elif k.startswith('$'): continue
        elif isinstance(v, dict) and any(str(o).startswith('$') for o in v) and '$date' not in v:
            text = json.dumps({k: v}, default=str)[:160]
            for o, val in v.items():
                if o in _MONGO_OP: c.predicate(k, None, _MONGO_OP[o], _mongo_lit(val), text)
                elif o == '$regex' and isinstance(val, str):
                    m = _MONGO_PREFIX.match(val)
                    if m: c.predicate(k, None, 'prefix', lit_from_str(m.group(1)), text)
                    else: c.ops.append(Op('filter', bare(k), {'op': 'regex', 'value': val[:80]}, text, 'mongo'))
                elif o == '$in' and isinstance(val, list): _in_list(c, k, None, [_mongo_lit(x) for x in val], text)
        else: c.predicate(k, None, '==', _mongo_lit(v), json.dumps({k: v}, default=str)[:160])


def ops_from_mongo(query: Any) -> List[Op]:
    """A query document as DAB's query_db takes it: {"collection": .., "filter": {..}} or {"collection": .., "pipeline": [..]}."""
    if isinstance(query, str):
        try: query = json.loads(query)
        except ValueError: return []
    if not isinstance(query, dict): return []
    c = _Collector('mongo'); ops: List[Op] = []
    for key in ('filter', 'query', 'find'): _mongo_match(c, query.get(key))
    stages = query.get('pipeline') or query.get('aggregate') or []
    lookups: Dict[str, Op] = {}
    for i, st in enumerate(stages if isinstance(stages, list) else []):
        if not isinstance(st, dict): continue
        if '$match' in st: _mongo_match(c, st['$match'])
        if isinstance(st.get('$lookup'), dict):
            lk = st['$lookup']
            op = Op('join', str(lk.get('localField', '')), {'how': 'left', 'right': str(lk.get('from', '')),
                                                          'keys': [str(lk.get('localField', '')), str(lk.get('foreignField', ''))]}, json.dumps(st)[:160], 'mongo')
            lookups[str(lk.get('as', ''))] = op; ops.append(op)
        if '$unwind' in st:
            u = st['$unwind']; path = (u.get('path') if isinstance(u, dict) else u) or ''
            keep = isinstance(u, dict) and u.get('preserveNullAndEmptyArrays')
            if str(path).lstrip('$') in lookups and not keep: lookups[str(path).lstrip('$')].detail['how'] = 'inner'   # unmatched documents vanish
        if isinstance(st.get('$group'), dict):
            g = st['$group']; by = [json.dumps(g.get('_id'), default=str)[:60]] if g.get('_id') is not None else []
            for name, spec in g.items():
                if name == '_id' or not isinstance(spec, dict): continue
                for f, arg in spec.items():
                    func = {'$avg': 'mean', '$sum': 'sum', '$min': 'min', '$max': 'max', '$addToSet': 'count_distinct'}.get(f)
                    if func: ops.append(Op('aggregate', str(arg).lstrip('$') if isinstance(arg, str) else '', {'func': func, 'by': by}, json.dumps({name: spec})[:120], 'mongo'))
        if isinstance(st.get('$sort'), dict) and st['$sort']:
            nxt = next((s['$limit'] for s in stages[i + 1:i + 3] if isinstance(s, dict) and '$limit' in s), None)
            if nxt is not None:
                col, direction = next(iter(st['$sort'].items()))
                ops.append(Op('rank', str(col), {'direction': 'desc' if direction in (-1, '-1') else 'asc', 'limit': nxt, 'by': str(col), 'via': '$sort + $limit'},
                              json.dumps(st)[:120], 'mongo'))
    return c.finish() + ops


# ------------------------------------------------------------------ Python (pandas or plain loops)

_MODULES = {'pd', 'np', 'datetime', 'dt', 'json', 're', 'math', 'os', 'sys', 'collections', 'date', 'time', 'timedelta', 'self',
            'pandas', 'numpy', 'duckdb', 'sqlite3', 'statistics', 'itertools', 'csv', 'Path'}
_FRAME_ATTRS = {'values', 'index', 'columns', 'shape', 'T', 'loc', 'iloc', 'at', 'iat', 'size', 'empty', 'dtypes', 'dtype', 'name', 'str', 'dt'}
_PASS_METHODS = {'astype', 'strip', 'lower', 'upper', 'fillna', 'copy', 'lstrip', 'rstrip', 'normalize', 'tz_localize', 'tz_convert',
                 'to_pydatetime', 'replace', 'isoformat', 'date', 'dropna', 'squeeze', 'item', 'map', 'apply'}
_HELPER = re.compile(r'(?i)year|month|date|time|parse|dt|day')        # year(r['date']), to_dt(...): the agent's own date helpers
_PARSERS = {'to_datetime', 'Timestamp', 'strptime', 'fromisoformat', 'parse', 'datetime64', 'str', 'int', 'float', 'date', 'datetime'}
_CMP = {ast.Eq: '==', ast.Gt: '>', ast.GtE: '>=', ast.Lt: '<', ast.LtE: '<='}
_AGG_METHODS = {'mean': 'mean', 'median': 'median', 'sum': 'sum', 'count': 'count', 'size': 'count', 'nunique': 'count_distinct',
                'min': 'min', 'max': 'max', 'std': 'std', 'value_counts': 'count'}
_SQL_START = re.compile(r'(?is)^\s*(?:WITH\b.+?\bSELECT|SELECT)\b.+?\bFROM\b')


class Ref(tuple):
    """(column, part) plus `via`: how the code reads the value before comparing it.
    string: the raw text (slices, startswith, comparisons) | strptime: datetime.strptime with the formats in the code
    | iso: fromisoformat | robust: pandas / dateutil parsing or a datetime column | helper: a function of the code
    that does not parse | unknown: a function defined elsewhere."""
    via = 'string'
    base = ''          # the variable the column is read from: r in r['date'], df in df.date
    srcs = None        # where that variable's rows come from, when the enclosing loop says so


def _ref(col: str, part: Optional[str], via: str = 'string', base: str = '', srcs=None) -> 'Ref':
    r = Ref((col, part)); r.via = via; r.base = base; r.srcs = srcs
    return r


def _target_index(target, name: str):
    """None when a loop target is the name itself, its position when the target unpacks a tuple, False otherwise."""
    if isinstance(target, ast.Name): return None if target.id == name else False
    if isinstance(target, (ast.Tuple, ast.List)):
        for i, t in enumerate(target.elts):
            if isinstance(t, ast.Name) and t.id == name: return i
    return False


def _root_name(n) -> str:
    """The variable an access chain starts from: rows in rows[0]['x'], df in df.loc[m].x."""
    for _ in range(12):
        if isinstance(n, ast.Name): return n.id
        if isinstance(n, (ast.Subscript, ast.Attribute, ast.Starred)): n = n.value
        elif isinstance(n, ast.Call): n = n.func.value if isinstance(n.func, ast.Attribute) else (n.args[0] if n.args else None)
        else: return ''
    return ''


_SQL_TABLE = re.compile(r'(?i)\b(?:FROM|JOIN)\s+["`\[]?([A-Za-z_][\w$]*)')


def select_columns(sql: str) -> List[Optional[str]]:
    """Column name at each position of a SELECT's output (None for an expression); [] when the list is not explicit
    (SELECT *) or the statement does not parse. Rows fetched with a cursor are tuples: r[0] is the first of these."""
    try:
        import sqlglot
        from sqlglot import exp
        stmt = sqlglot.parse_one(sql, error_level=sqlglot.ErrorLevel.IGNORE)
    except Exception: return []
    while stmt is not None and not isinstance(stmt, exp.Select): stmt = getattr(stmt, 'this', None) if isinstance(stmt, (exp.Subquery, exp.With, exp.Union)) else None
    if stmt is None: return []
    out: List[Optional[str]] = []
    for e in stmt.expressions:
        inner = e.this if isinstance(e, exp.Alias) else e
        if isinstance(inner, exp.Star) or (isinstance(inner, exp.Column) and isinstance(inner.this, exp.Star)): return []
        out.append(inner.name if isinstance(inner, exp.Column) else None)
    return out


import builtins as _builtins
_BUILTIN_NAMES = set(dir(_builtins))


_PARSE_VIA = {'strptime': 'strptime', 'fromisoformat': 'iso', 'to_datetime': 'robust', 'Timestamp': 'robust', 'parse': 'robust',
              'datetime64': 'robust'}
_FMT = re.compile(r'%[YymdHMSBbIpfzj]')
PLACEHOLDER = '__v__'


def _strftime_part(fmt: str) -> Optional[str]:
    return {'%Y-%m': 'ym', '%Y': 'y', '%m': 'month', '%Y%m': 'ym'}.get(fmt)


def _const_str(n) -> Optional[str]:
    return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None


class _Py(ast.NodeVisitor):
    def __init__(self, names_are_columns: bool = False):
        self.c = _Collector('python'); self.ops: List[Op] = []
        self.col_alias: Dict[str, Tuple[str, Optional[str]]] = {}; self.lit_alias: Dict[str, Lit] = {}
        self.key_alias: Dict[str, Tuple[str, Optional[str]]] = {}     # keys of records the code builds: {'created': parse(r['createddate'])}
        self.parent: Dict[ast.AST, ast.AST] = {}; self.names_are_columns = names_are_columns; self.sql: List[str] = []
        self.helpers: Dict[str, ast.FunctionDef] = {}; self.fmts: List[str] = []
        self.alias_expr: Dict[str, ast.AST] = {}                      # name = <expression over one column>, kept for key expressions
        self.col_transform: Dict[str, str] = {}                       # df['Id'] = df['Id'].map(clean): the key as the code rewrites it
        self.containers: Dict[str, Tuple[str, str]] = {}              # a set / dict keyed by one column: name -> (column, key expression)
        self.container_src: Dict[str, List[str]] = {}
        self.roots: Dict[str, set] = {}; self.bound: set = set()        # variable -> the stored results / tables its values come from
        self.sql_text: Dict[str, str] = {}                              # name = "SELECT ..."
        self.seq_sql: Dict[str, str] = {}                               # rows = con.execute("SELECT ...").fetchall()
        self.row_cols: Dict[str, List[Optional[str]]] = {}              # for r in rows: the column names of r[0], r[1], ...
        self.patterns: Dict[str, Tuple[str, bool]] = {}                 # pat = re.compile(r'...'): (pattern, ignore case)

    # ---- helpers
    def text(self, n) -> str:
        try: return ast.unparse(n)[:160]
        except Exception: return ''

    def _key(self, name: str, part: Optional[str], via: str = 'string', base: str = '', node=None, srcs=None) -> Ref:
        if srcs is None and node is not None and base: srcs = self._scoped(node, base)
        if name in self.key_alias:
            r = self.key_alias[name]
            return _ref(r[0], part or r[1], r.via if via == 'string' else via, base, srcs)
        return _ref(name, part, via, base, srcs)

    def _helper_via(self, name: str) -> str:
        """How a function of the code reads a date: by the parser it calls, if any."""
        fn = self.helpers.get(name)
        if fn is None: return 'unknown'
        src = ast.unparse(fn)
        if 'strptime' in src: return 'strptime'
        if 'fromisoformat' in src: return 'iso'
        if re.search(r'to_datetime|dateutil|parser\.parse|Timestamp', src): return 'robust'
        return 'helper'

    def colref(self, n) -> Optional[Ref]:
        """(column, part) when the expression reads one column of a record or frame, possibly through accessors;
        `.via` says how the value is read on the way (see Ref)."""
        part, via = None, 'string'

        def parsed(v):
            nonlocal via
            if via == 'string': via = v
        for _ in range(12):
            if isinstance(n, ast.Subscript):
                s = n.slice
                if _const_str(s) is not None: return self._key(s.value, part, via, _root_name(n.value), n)  # X['col']
                pos = self._positional(n)
                if pos is not None: return self._key(pos[0], part, via, pos[1], n, pos[2])    # r[0] of a fetched row
                if isinstance(s, ast.Slice):                                      # E[:7]
                    up = s.upper
                    if s.lower is None and isinstance(up, ast.Constant) and isinstance(up.value, int):
                        part = part or {4: 'y', 7: 'ym', 10: 'date'}.get(up.value)
                    n = n.value; continue
                return None
            if isinstance(n, ast.Attribute):
                if n.attr in ('year', 'month'): part = part or n.attr; n = n.value; continue
                if n.attr == 'date': part = part or 'date'; n = n.value; continue
                if n.attr == 'dt': parsed('robust'); n = n.value; continue         # a datetime column
                if n.attr in ('str', 'values'): n = n.value; continue
                if isinstance(n.value, ast.Name) and n.value.id not in _MODULES and n.attr not in _FRAME_ATTRS and not n.attr.startswith('_'):
                    return self._key(n.attr, part, via, n.value.id)               # df.CreatedDate
                return None
            if isinstance(n, ast.Call):
                f = n.func
                if isinstance(f, ast.Attribute):
                    if f.attr == 'get' and n.args and _const_str(n.args[0]) is not None: return self._key(n.args[0].value, part, via, _root_name(f.value), n)   # r.get('col')
                    if f.attr == 'strftime' and n.args and _const_str(n.args[0]) is not None:
                        part = part or _strftime_part(n.args[0].value); parsed('robust'); n = f.value; continue
                    if f.attr == 'to_period' and n.args and _const_str(n.args[0]) is not None:
                        part = part or {'M': 'ym', 'Y': 'y', 'A': 'y'}.get(n.args[0].value); parsed('robust'); n = f.value; continue
                    if f.attr == 'slice' and len(n.args) >= 2 and isinstance(n.args[1], ast.Constant):
                        part = part or {4: 'y', 7: 'ym', 10: 'date'}.get(n.args[1].value); n = f.value; continue
                    if f.attr in _PARSERS and n.args:                             # pd.to_datetime(df['d']), datetime.strptime(r['d'], fmt)
                        if f.attr in _PARSE_VIA: parsed(_PARSE_VIA[f.attr])
                        n = n.args[0]; continue
                    if f.attr in ('map', 'apply') and n.args and isinstance(n.args[0], ast.Name) and _HELPER.search(n.args[0].id):
                        parsed(self._helper_via(n.args[0].id)); n = f.value; continue
                    if f.attr in ('date', 'normalize'): part = part or 'date'; n = f.value; continue
                    if f.attr in _PASS_METHODS: n = f.value; continue
                    return None
                if isinstance(f, ast.Name) and f.id in self.helpers and len(n.args) == 1 and _HELPER.search(f.id):      # the code's own parse(), year()
                    low = f.id.lower(); part = part or ('year' if 'year' in low else 'month' if 'month' in low else None)
                    parsed(self._helper_via(f.id)); n = n.args[0]; continue
                if isinstance(f, ast.Name) and f.id in _PARSERS and n.args:
                    if f.id in _PARSE_VIA: parsed(_PARSE_VIA[f.id])
                    n = n.args[0]; continue
                if isinstance(f, ast.Name) and len(n.args) == 1 and _HELPER.search(f.id):
                    low = f.id.lower(); part = part or ('year' if 'year' in low else 'month' if 'month' in low else None)
                    parsed(self._helper_via(f.id)); n = n.args[0]; continue
                return None
            if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.Or) and n.values: n = n.values[0]; continue    # (r['d'] or '')
            if isinstance(n, ast.Name):
                un = self._unpacked(n)
                if un is not None: return self._key(un[0], part, via, un[1], n, un[2])            # for name, info in rows
                if n.id in self.col_alias:
                    r = self.col_alias[n.id]
                    return _ref(r[0], part or r[1], r.via if via == 'string' else via, r.base, r.srcs)
                if self.names_are_columns and n.id not in _MODULES: return _ref(n.id, part, via)
                return None
            return None
        return None

    def lit(self, n) -> Optional[Lit]:
        if isinstance(n, ast.Constant) and isinstance(n.value, (str, int)) and not isinstance(n.value, bool): return lit_from_value(n.value)
        if isinstance(n, ast.Name): return self.lit_alias.get(n.id)
        if isinstance(n, ast.Call):
            name = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, 'id', '')
            if name not in _PARSERS or not n.args: return None
            if _const_str(n.args[0]) is not None:
                l = lit_from_str(n.args[0].value); return l if l.kind != 'other' else None
            nums = [a.value for a in n.args[:3] if isinstance(a, ast.Constant) and isinstance(a.value, int)]
            if len(nums) == 3 and len(n.args) >= 3:
                try: return Lit('day', dt.date(*nums), has_time=len(n.args) > 3, raw='-'.join(f'{x:02d}' for x in nums))
                except ValueError: return None
        return None

    # ---- first pass: aliases
    def collect_aliases(self, tree):
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node): self.parent[child] = node
            if isinstance(node, ast.FunctionDef): self.helpers.setdefault(node.name, node)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and len(_FMT.findall(node.value)) >= 2 and node.value not in self.fmts:
                self.fmts.append(node.value)
        assigns = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                t, v = node.targets[0], node.value
                if isinstance(t, (ast.Tuple, ast.List)) and isinstance(v, (ast.Tuple, ast.List)) and len(t.elts) == len(v.elts):
                    assigns += list(zip(t.elts, v.elts))                    # start, end = '2022-08-16', '2023-01-16'
                else: assigns.append((t, v))
            elif isinstance(node, ast.NamedExpr): assigns.append((node.target, node.value))
            elif isinstance(node, ast.Dict):
                assigns += [(k, v) for k, v in zip(node.keys, node.values) if k is not None and _const_str(k) is not None]
        for _ in range(3):                                                  # ast.walk is not in source order: resolve chains
            for t, v in assigns:
                if isinstance(t, ast.Name):
                    l = self.lit(v)
                    if l is not None and l.kind in ('day', 'month', 'year'): self.lit_alias[t.id] = l; continue
                    cr = self.colref(v) if not isinstance(v, ast.Name) else self.col_alias.get(v.id)
                    if cr is not None: self.col_alias[t.id] = cr; self.alias_expr.setdefault(t.id, v)
                else:                                                       # a record key or a new frame column
                    key = _const_str(t) if isinstance(t, ast.Constant) else (_const_str(t.slice) if isinstance(t, ast.Subscript) else None)
                    cr = self.colref(v) if key is not None else None
                    if cr is not None and bare(cr[0]) != key and key not in self.key_alias: self.key_alias[key] = cr
                    elif cr is not None and bare(cr[0]) == key and isinstance(t, ast.Subscript):       # the column rewritten in place
                        src = self.key_src(v)
                        if src and src[1] != PLACEHOLDER: self.col_transform[key] = src[1]
        self.collect_containers(tree)

    # ---- data flow: which stored result or table a variable's records come from (flow-insensitive, by name)
    def collect_flow(self, tree):
        def names(t): return [x.id for x in ast.walk(t) if isinstance(x, ast.Name)]
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node): self.parent[child] = node
        binds: List[Tuple[List[str], List[ast.AST]]] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name): binds.append(([t.value.id], [t.slice, node.value]))    # d[k] = v
                    else: binds.append((names(t), [node.value]))
            elif isinstance(node, (ast.AugAssign, ast.AnnAssign)) and node.value is not None: binds.append((names(node.target), [node.value]))
            elif isinstance(node, (ast.For, ast.comprehension)): binds.append((names(node.target), [node.iter]))
            elif isinstance(node, ast.With):
                binds += [(names(i.optional_vars), [i.context_expr]) for i in node.items if i.optional_vars is not None]
            elif isinstance(node, ast.NamedExpr): binds.append((names(node.target), [node.value]))
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) \
                    and node.func.attr in ('append', 'extend', 'add', 'update', 'insert'): binds.append(([node.func.value.id], list(node.args)))
            elif isinstance(node, (ast.FunctionDef, ast.Lambda)):
                self.bound.update(a.arg for a in node.args.args); self.bound.add(getattr(node, 'name', ''))
            elif isinstance(node, (ast.Import, ast.ImportFrom)): self.bound.update((a.asname or a.name).split('.')[0] for a in node.names)
        for ts, _ in binds: self.bound.update(ts)
        self.collect_rows(tree)
        for _ in range(6):
            changed = False
            for ts, exprs in binds:
                r = set()
                for e in exprs: r |= self.expr_roots(e)
                for t in ts:
                    have = self.roots.setdefault(t, set())
                    if not r <= have: have |= r; changed = True
            if not changed: break

    def _sql_in(self, e) -> List[str]:
        """SQL statements an expression contains: constants, f-strings, and names bound to one."""
        out = []
        for n in ast.walk(e) if e is not None else []:
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) > 14 and _SQL_START.match(n.value): out.append(n.value)
            elif isinstance(n, ast.JoinedStr):
                txt = ''.join(v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else '?' for v in n.values)
                if _SQL_START.match(txt): out.append(txt)
            elif isinstance(n, ast.Name) and n.id in self.sql_text: out.append(self.sql_text[n.id])
        return list(dict.fromkeys(out))

    def collect_rows(self, tree):
        """Rows fetched as tuples: which column each position holds, for loop variables and unpacked names."""
        for node in ast.walk(tree):                                   # sql = "SELECT ..." and pat = re.compile(...)
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                name, v = node.targets[0].id, node.value
                if isinstance(v, (ast.Constant, ast.JoinedStr)):
                    q = self._sql_in(v)
                    if q: self.sql_text[name] = q[0]
                    elif _const_str(v) is not None and ('\\d' in v.value or '[0-9' in v.value): self.patterns[name] = (v.value, False)
                elif isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute) and v.func.attr == 'compile' and v.args and _const_str(v.args[0]) is not None:
                    self.patterns[name] = (v.args[0].value, any('I' in ast.unparse(a) for a in v.args[1:] + [k.value for k in v.keywords]))
        loops = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name): loops.append(('seq', node.targets[0], node.value))
            elif isinstance(node, (ast.For, ast.comprehension)): loops.append(('row', node.target, node.iter))
        for _ in range(2):
            for kind, target, src in loops:
                q = self._sql_in(src)
                root = _root_name(src)
                sql = q[0] if len(q) == 1 else self.seq_sql.get(root) if not q else None
                if not sql: continue
                if any(isinstance(x, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.Dict, ast.Lambda)) for x in ast.walk(src)): 
                    if kind == 'seq': continue                     # users = {u: parse(y) for u, y in con.execute(...)} holds parsed values, not rows
                if kind == 'seq':
                    if isinstance(src, ast.Subscript) and isinstance(src.slice, ast.Constant) and isinstance(src.slice.value, int) and root in self.seq_sql:
                        self.row_cols[target.id] = select_columns(sql)                 # first = rows[0]
                    else: self.seq_sql[target.id] = sql
                    continue

    def _binding(self, node, name: str):
        """(iterable, position) of the innermost loop or comprehension around `node` that binds `name`. Loop variables
        are reused all the time (r, row, x), so a name is resolved where it is used, not once for the whole code."""
        p = self.parent.get(node)
        while p is not None:
            for g in getattr(p, 'generators', None) or ():
                i = _target_index(g.target, name)
                if i is not False: return g.iter, i
            if isinstance(p, ast.For):
                i = _target_index(p.target, name)
                if i is not False: return p.iter, i
            p = self.parent.get(p)
        return None

    def _iter_sql(self, it) -> Optional[str]:
        q = self._sql_in(it)
        if len(q) == 1: return q[0]
        if q: return None
        while isinstance(it, ast.Subscript) or (isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id in ('sorted', 'list', 'tuple', 'reversed')
                                               and it.args):
            it = it.value if isinstance(it, ast.Subscript) else it.args[0]              # rows[:10], sorted(rows)
        return self.seq_sql.get(it.id) if isinstance(it, ast.Name) else None            # not users.items(): that is no longer a row

    def _scoped(self, node, name: str):
        """Sources of a loop variable, from the loop it belongs to; None when no enclosing loop binds it."""
        b = self._binding(node, name)
        if b is None: return None
        r = self.expr_roots(b[0])
        return sorted(r) if r else None

    def _positional(self, n) -> Optional[Tuple[str, str, Any]]:
        """(column, row variable, sources) for r[2] where r is a row of a SELECT with an explicit column list."""
        if not (isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and isinstance(n.slice, ast.Constant)
                and isinstance(n.slice.value, int) and not isinstance(n.slice.value, bool)): return None
        name, i = n.value.id, n.slice.value
        b = self._binding(n, name)
        if b is not None and b[1] is None:
            sql = self._iter_sql(b[0]); cols = select_columns(sql) if sql else []
            if 0 <= i < len(cols) and cols[i]: return cols[i], name, sorted('table:' + t for t in _SQL_TABLE.findall(sql))
            return None
        cols = self.row_cols.get(name) or []
        return (cols[i], name, None) if 0 <= i < len(cols) and cols[i] else None

    def _unpacked(self, n) -> Optional[Tuple[str, str, Any]]:
        """(column, name, sources) for a name bound by unpacking a fetched row: for name, info in rows."""
        if not isinstance(n, ast.Name): return None
        b = self._binding(n, n.id)
        if b is None or b[1] is None: return None
        sql = self._iter_sql(b[0]); cols = select_columns(sql) if sql else []
        if b[1] < len(cols) and cols[b[1]]: return cols[b[1]], n.id, sorted('table:' + t for t in _SQL_TABLE.findall(sql))
        return None

    def expr_roots(self, e) -> set:
        """Stored results (names the code never assigns) and tables (of SQL strings) an expression draws on."""
        out = set()
        for n in ast.walk(e) if e is not None else []:
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                if n.id in self.roots: out |= self.roots[n.id]
                elif n.id not in self.bound and n.id not in _MODULES and n.id not in _BUILTIN_NAMES: out.add(n.id)
            if isinstance(n, ast.Name) and n.id in self.sql_text: out |= {'table:' + t for t in _SQL_TABLE.findall(self.sql_text[n.id])}
            elif isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) > 14 and _SQL_START.match(n.value):
                out |= {'table:' + t for t in _SQL_TABLE.findall(n.value)}
            elif isinstance(n, ast.JoinedStr):
                txt = ''.join(v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else '?' for v in n.values)
                if _SQL_START.match(txt): out |= {'table:' + t for t in _SQL_TABLE.findall(txt)}
        return out

    def src(self, ref_or_name) -> List[str]:
        if getattr(ref_or_name, 'srcs', None): return list(ref_or_name.srcs)
        base = getattr(ref_or_name, 'base', ref_or_name) or ''
        if not base: return []
        if base in self.roots: return sorted(self.roots[base])
        return [base] if base not in self.bound and base not in _MODULES and base not in _BUILTIN_NAMES else []

    def expr_src(self, expr) -> List[str]:
        """Sources of the records a key expression reads its column from."""
        for sub in ast.walk(expr):
            if self._direct(sub) is not None:
                cr = self.colref(sub)
                if cr is not None: return self.src(cr)
            if isinstance(sub, ast.Name) and sub.id in self.col_alias: return self.src(self.col_alias[sub.id])
        return sorted(self.expr_roots(expr))

    # ---- key expressions: joins written as a set / dict lookup
    def _direct(self, n) -> Optional[str]:
        """The column a node reads directly: r['col'], r.get('col'), df.col."""
        if isinstance(n, ast.Subscript) and _const_str(n.slice) is not None: return n.slice.value
        if self._positional(n) is not None: return self._positional(n)[0]
        if self._unpacked(n) is not None: return self._unpacked(n)[0]
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'get' and n.args and _const_str(n.args[0]) is not None:
            return n.args[0].value
        return None

    def key_src(self, expr, depth: int = 0) -> Optional[Tuple[str, str]]:
        """(column, source with the column access replaced by __v__) for an expression over exactly one column."""
        import copy
        if isinstance(expr, ast.Name) and expr.id in self.alias_expr and self._unpacked(expr) is None and depth < 2:
            return self.key_src(self.alias_expr[expr.id], depth + 1)
        for node in ast.walk(expr):                          # mark on the original tree: a copy has lost its enclosing loop
            c = self._direct(node)
            if c is not None: node._col = c
            elif isinstance(node, ast.Name) and node.id in self.alias_expr and depth < 2:
                inner = self.key_src(self.alias_expr[node.id], depth + 1)
                if inner: node._inner = inner
        cols = []

        class Swap(ast.NodeTransformer):
            def visit(me, node):
                if getattr(node, '_col', None) is not None: cols.append(node._col); return ast.copy_location(ast.Name(PLACEHOLDER, ast.Load()), node)
                if getattr(node, '_inner', None) is not None: cols.append(node._inner[0]); return ast.parse(node._inner[1], mode='eval').body
                return me.generic_visit(node)
        try: out = Swap().visit(copy.deepcopy(expr)); src = ast.unparse(ast.fix_missing_locations(out))
        except Exception: return None
        finally:
            for node in ast.walk(expr):
                for attr in ('_col', '_inner'):
                    if hasattr(node, attr): delattr(node, attr)
        if len(set(cols)) != 1 or len(src) > 400: return None
        return self.key_alias[cols[0]][0] if cols[0] in self.key_alias else cols[0], src

    def collect_containers(self, tree):
        def note(name, key_expr):
            ks = self.key_src(key_expr)
            if ks and name not in self.containers: self.containers[name] = ks; self.container_src[name] = self.expr_src(key_expr)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                t, v = node.targets[0], node.value
                if isinstance(t, ast.Name):
                    if isinstance(v, (ast.SetComp, ast.ListComp)): note(t.id, v.elt)
                    elif isinstance(v, ast.DictComp): note(t.id, v.key)
                    elif isinstance(v, ast.Call) and getattr(v.func, 'id', '') in ('set', 'list', 'frozenset') and v.args:
                        a = v.args[0]; note(t.id, a.elt if isinstance(a, (ast.GeneratorExp, ast.ListComp, ast.SetComp)) else a)
                elif isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and self._direct(t) is None: note(t.value.id, t.slice)   # d[key] = ...
            elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Subscript) and isinstance(node.target.value, ast.Name):
                note(node.target.value.id, node.target.slice)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                f = node.func
                if f.attr in ('add', 'setdefault') and isinstance(f.value, ast.Name) and node.args: note(f.value.id, node.args[0])
                elif f.attr in ('append', 'add', 'extend') and isinstance(f.value, ast.Subscript) and isinstance(f.value.value, ast.Name) \
                        and self._direct(f.value) is None: note(f.value.value.id, f.value.slice)                                    # d[key].append(...)

    def _lookup(self, container: str, key_expr, node):
        """A membership test or lookup of one column's key in a container keyed by another column: a join."""
        if container not in self.containers: return
        ks = self.key_src(key_expr)
        if not ks: return
        (a_col, a_src), (b_col, b_src) = self.containers[container], ks
        helpers = {name: ast.unparse(fn) for name, fn in self.helpers.items() if name in a_src or name in b_src}
        self.ops.append(Op('join', bare(b_col), {'how': 'lookup', 'keys': [bare(a_col), bare(b_col)], 'a_src': a_src, 'b_src': b_src,
                                                 'helpers': helpers, 'a_sources': self.container_src.get(container, []),
                                                 'b_sources': self.expr_src(key_expr)}, self.text(node), 'python'))

    # ---- predicates
    def visit_Compare(self, node: ast.Compare):
        left = node.left
        for op_node, right in zip(node.ops, node.comparators):
            self._pair(left, op_node, right, node); left = right
        self.generic_visit(node)

    def _under_or(self, node) -> bool:
        """True when the predicate sits under an OR that involves other columns (see the SQL counterpart)."""
        p, top = self.parent.get(node), None
        while isinstance(p, (ast.BoolOp, ast.BinOp, ast.UnaryOp)):
            if (isinstance(p, ast.BoolOp) and isinstance(p.op, ast.Or)) or (isinstance(p, ast.BinOp) and isinstance(p.op, ast.BitOr)): top = p
            p = self.parent.get(p)
        if top is None: return False
        cols = {cr[0] for sub in ast.walk(top) if isinstance(sub, (ast.Subscript, ast.Attribute, ast.Call, ast.Name)) for cr in [self.colref(sub)] if cr}
        return len(cols) > 1

    def _exclude(self, cr, how: str, values: List[str], text: str):
        self.c.ops.append(Op('exclude', bare(cr[0]), {'op': how, 'values': [str(v)[:80] for v in values[:12]], 'sources': self.src(cr)}, text, 'python'))

    def _negated(self, node) -> bool:
        p = self.parent.get(node)
        return isinstance(p, ast.UnaryOp) and isinstance(p.op, (ast.Not, ast.Invert))

    def _pair(self, a, op_node, b, node):
        text = self.text(node); alt = self._under_or(node)
        if isinstance(op_node, ast.NotIn):                       # '>' not in r['name'], r['kind'] not in ('a', 'b'): rows dropped by a text test
            s, cr = _const_str(a), self.colref(b)
            if s is not None and cr is not None: self._exclude(cr, 'not contains', [s], text)
            elif s is not None and isinstance(b, (ast.Subscript, ast.Attribute, ast.Name, ast.Call)) and not (isinstance(b, ast.Name) and b.id in self.containers):
                self.c.ops.append(Op('exclude', '?', {'op': 'not contains', 'values': [s[:80]], 'sources': []}, text, 'python'))     # a value we cannot trace to a column
            elif isinstance(b, (ast.List, ast.Tuple, ast.Set)) and b.elts and all(_const_str(e) is not None for e in b.elts) and self.colref(a) is not None:
                self._exclude(self.colref(a), 'not in', [e.value for e in b.elts], text)
            elif isinstance(b, ast.Name) and b.id in self.containers: self._lookup(b.id, a, node)
            return
        if isinstance(op_node, ast.NotEq):
            for col, other in ((self.colref(a), b), (self.colref(b), a)):
                if col is not None and _const_str(other) is not None: self._exclude(col, '!=', [other.value], text); return
            return
        if isinstance(op_node, (ast.In, ast.NotIn)):
            s, cr = _const_str(a), self.colref(b)
            if isinstance(op_node, ast.In) and s is not None and cr is not None:      # '2023-04' in r['date']
                l = lit_from_str(s)
                if l.kind in ('day', 'month') or (l.kind == 'year' and datey(cr[0])): self.c.predicate(cr[0], cr[1], 'prefix', l, text, via=cr.via, mode='contains', src=self.src(cr))
                else: self.c.ops.append(Op('filter', bare(cr[0]), {'op': 'contains', 'value': s[:80], 'sources': self.src(cr)}, text, 'python'))
                return
            if isinstance(b, ast.Name) and b.id in self.containers: self._lookup(b.id, a, node); return      # x['ref'] in ids
            cr = self.colref(a)
            if isinstance(op_node, ast.In) and cr is not None and isinstance(b, (ast.List, ast.Tuple, ast.Set)):
                lits = [self.lit(e) for e in b.elts]
                if all(l is not None for l in lits): _in_list(self.c, cr[0], cr[1], lits, text)
            return
        op = _CMP.get(type(op_node))
        if op is None: return
        ca, cb = self.colref(a), self.colref(b)
        if ca is not None and cb is not None:
            if op != '==' and (datey(ca[0]) or datey(cb[0])):
                self.ops.append(Op('asof', bare(ca[0]), {'how': 'date-vs-date comparison', 'other': bare(cb[0])}, text, 'python'))
            return
        for (col, other, o) in ((ca, b, op), (cb, a, _flip(op))):
            if col is None: continue
            l = self.lit(other)
            if l is not None: self.c.predicate(col[0], col[1], o, l, text, disjunct=alt, via=col.via, src=self.src(col))
            elif not isinstance(other, ast.Constant) and o != '==' and (datey(col[0]) or col[1]): self.c.dynamic(col[0], text, src=self.src(col))
            return
        for (other, lit_node, o) in ((a, b, op), (b, a, _flip(op))):       # a date literal against a value we cannot trace to a column
            l = self.lit(lit_node)
            if l is not None and l.kind in ('day', 'month') and isinstance(other, (ast.Name, ast.Attribute, ast.Call, ast.Subscript)):
                self.c.predicate('?', None, o, l, text); return

    # ---- calls: predicates, merges, aggregates, rankings
    def _chain(self, n):
        """The receiver chain of a method call, outermost first: yields (kind, node) for calls / attributes / subscripts."""
        while True:
            if isinstance(n, ast.Call): yield 'call', n; n = n.func
            elif isinstance(n, ast.Attribute): yield 'attr', n; n = n.value
            elif isinstance(n, ast.Subscript): yield 'sub', n; n = n.value
            else: return

    def _groupby(self, call) -> Optional[List[str]]:
        for kind, n in self._chain(call.func.value if isinstance(call.func, ast.Attribute) else call):
            if kind == 'call' and isinstance(n.func, ast.Attribute) and n.func.attr == 'groupby': return self._names(n.args[0] if n.args else self._kw(n, 'by'))
        return None

    def _names(self, n) -> List[str]:
        if n is None: return []
        if _const_str(n) is not None: return [n.value]
        if isinstance(n, (ast.List, ast.Tuple)): return [e.value for e in n.elts if _const_str(e) is not None]
        cr = self.colref(n)
        return [cr[0]] if cr else []

    @staticmethod
    def _kw(call, name):
        return next((k.value for k in call.keywords if k.arg == name), None)

    def _limit_after(self, node) -> Optional[int]:
        """sort_values(...).head(3) / .iloc[0] / [:3] / sorted(...)[0]: how many rows the surrounding code keeps (negative = from the end)."""
        p = self.parent.get(node)
        if isinstance(p, ast.Attribute) and p.attr in ('head', 'tail'):
            call = self.parent.get(p)
            if isinstance(call, ast.Call):
                n = call.args[0].value if call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, int) else 5
                return n if p.attr == 'head' else -n
        if isinstance(p, ast.Attribute) and p.attr == 'iloc': p, node = self.parent.get(p), p
        if isinstance(p, ast.Subscript) and p.value is node:
            s = p.slice
            if isinstance(s, ast.Constant) and isinstance(s.value, int): return 1 if s.value >= 0 else -1
            if isinstance(s, ast.UnaryOp) and isinstance(s.op, ast.USub): return -1
            if isinstance(s, ast.Slice) and s.lower is None and isinstance(s.upper, ast.Constant) and isinstance(s.upper.value, int): return s.upper.value
        return None

    def _rank(self, node, column, direction, limit, via):
        if limit is not None and limit < 0: direction, limit = ('asc' if direction == 'desc' else 'desc'), -limit
        self.ops.append(Op('rank', bare(column or ''), {'direction': direction, 'limit': limit, 'by': column or '', 'via': via}, self.text(node), 'python'))

    def _key_negated(self, call) -> bool:
        """key=lambda r: -r['forks'] (or a tuple starting with a negated value): the order is reversed."""
        key = self._kw(call, 'key')
        body = key.body if isinstance(key, ast.Lambda) else None
        if isinstance(body, ast.Tuple) and body.elts: body = body.elts[0]
        return isinstance(body, ast.UnaryOp) and isinstance(body.op, ast.USub)

    def _key_column(self, call) -> str:
        key = self._kw(call, 'key')
        if isinstance(key, ast.Lambda):
            for sub in ast.walk(key.body):
                cr = self.colref(sub) if isinstance(sub, (ast.Subscript, ast.Call, ast.Attribute)) else None
                if cr: return cr[0]
        return ''

    def _extraction(self, node: ast.Call):
        """re.search(r'(\\d+) forks', row[2]) or pat.findall(text): a pattern with digits applied to one column."""
        f = node.func
        if not isinstance(f, ast.Attribute) or f.attr not in ('search', 'match', 'fullmatch', 'findall', 'finditer') or not isinstance(f.value, ast.Name): return
        if f.value.id == 're' and len(node.args) >= 2:
            a = node.args[0]
            pat = (a.value, False) if _const_str(a) is not None else self.patterns.get(a.id) if isinstance(a, ast.Name) else None
            target = node.args[1]
            if pat and any('I' in ast.unparse(x) for x in node.args[2:] + [k.value for k in node.keywords]): pat = (pat[0], True)
        elif f.value.id in self.patterns and node.args: pat, target = self.patterns[f.value.id], node.args[0]
        else: return
        if not pat or ('\\d' not in pat[0] and '[0-9' not in pat[0]): return
        cr = self.colref(target)
        if cr is None: return
        self.ops.append(Op('extract', bare(cr[0]), {'pattern': pat[0], 'ignore_case': pat[1], 'fn': f.attr, 'sources': self.src(cr)}, self.text(node), 'python'))

    def visit_Call(self, node: ast.Call):
        f = node.func; name = f.attr if isinstance(f, ast.Attribute) else getattr(f, 'id', '')
        text = self.text(node)
        self._extraction(node)
        recv = f.value if isinstance(f, ast.Attribute) else None
        if name in ('startswith', 'endswith', 'contains', 'match') and recv is not None and node.args and _const_str(node.args[0]) is not None:
            cr = self.colref(recv); s = node.args[0].value
            if cr is not None:
                l = lit_from_str(s.lstrip('^').rstrip('-/'))
                if l.kind in ('day', 'month') or (l.kind == 'year' and datey(cr[0])):
                    self.c.predicate(cr[0], cr[1], 'prefix', l, text, disjunct=self._under_or(node), via=cr.via, mode='contains' if name == 'contains' else None,
                                     src=self.src(cr))
                elif self._negated(node): self._exclude(cr, 'not ' + name, [s], text)
                else: self.c.ops.append(Op('filter', bare(cr[0]), {'op': name, 'value': s[:80], 'sources': self.src(cr)}, text, 'python'))
        elif name == 'between' and recv is not None and len(node.args) >= 2:
            cr, lo, hi = self.colref(recv), self.lit(node.args[0]), self.lit(node.args[1])
            if cr is not None and lo is not None and hi is not None: self.c.between(cr[0], cr[1], lo, hi, text, via=cr.via, src=self.src(cr))
        elif name == 'isin' and recv is not None and node.args and isinstance(node.args[0], ast.Name) and node.args[0].id in self.containers:
            self._lookup(node.args[0].id, recv, node)
        elif name == 'get' and isinstance(recv, ast.Name) and recv.id in self.containers and node.args and _const_str(node.args[0]) is None:
            self._lookup(recv.id, node.args[0], node)
        elif name == 'isin' and recv is not None and node.args and isinstance(node.args[0], (ast.List, ast.Tuple, ast.Set)):
            cr = self.colref(recv); lits = [self.lit(e) for e in node.args[0].elts]
            if cr is not None and all(l is not None for l in lits): _in_list(self.c, cr[0], cr[1], lits, text)
        elif name == 'query' and recv is not None and node.args and _const_str(node.args[0]) is not None:
            sub = _Py(names_are_columns=True)
            try: tree = ast.parse(node.args[0].value.replace('@', '').replace('`', ''), mode='eval')
            except SyntaxError: tree = None
            if tree is not None:
                sub.lit_alias = dict(self.lit_alias); sub.visit(tree)
                for col, b in sub.c.bounds.items(): self.c.bounds.setdefault(col, b)
                self.c.ops += sub.c.ops; self.ops += sub.ops
        elif name == 'merge_asof':
            self.ops.append(Op('asof', ''.join(self._names(self._kw(node, 'on'))[:1]), {'how': 'merge_asof'}, text, 'python'))
        elif name == 'merge' and (recv is not None):
            how = _const_str(self._kw(node, 'how')) or 'inner'
            keys = self._names(self._kw(node, 'on')) + self._names(self._kw(node, 'left_on')) + self._names(self._kw(node, 'right_on'))
            d = {'how': how, 'keys': list(dict.fromkeys(keys)), 'default_how': self._kw(node, 'how') is None}
            lk = self._names(self._kw(node, 'on')) or self._names(self._kw(node, 'left_on')); rk = self._names(self._kw(node, 'on')) or self._names(self._kw(node, 'right_on'))
            if len(lk) == 1 and len(rk) == 1:                    # one key on each side: the join can be probed
                frames = (list(node.args[:2]) if isinstance(recv, ast.Name) and recv.id in ('pd', 'pandas') else [recv] + list(node.args[:1])) + [None, None]
                d.update(a_src=self.col_transform.get(lk[0], PLACEHOLDER), b_src=self.col_transform.get(rk[0], PLACEHOLDER), pair=[lk[0], rk[0]],
                         helpers={n: ast.unparse(fn) for n, fn in self.helpers.items()},
                         a_sources=sorted(self.expr_roots(frames[0])), b_sources=sorted(self.expr_roots(frames[1])))
            self.ops.append(Op('join', keys[0] if keys else '', d, text, 'python'))
        elif name == 'join' and recv is not None and any(k.arg in ('how', 'on', 'lsuffix', 'rsuffix') for k in node.keywords):
            keys = self._names(self._kw(node, 'on'))
            self.ops.append(Op('join', keys[0] if keys else '', {'how': _const_str(self._kw(node, 'how')) or 'left', 'keys': keys}, text, 'python'))
        elif name in _AGG_METHODS and recv is not None and not (isinstance(recv, ast.Name) and recv.id in _MODULES and name not in ('mean', 'median')):
            by = self._groupby(node)
            cr = self.colref(recv)
            column = cr[0] if cr else ''
            if by is not None or name in ('mean', 'median', 'nunique') or cr is not None:
                self.ops.append(Op('aggregate', bare(column), {'func': _AGG_METHODS[name], 'by': by or []}, text, 'python'))
            if name == 'nunique': self.ops.append(Op('dedup', bare(column), {'how': 'nunique'}, text, 'python'))
            if by is not None and name in ('max', 'min') and datey(column):
                self.ops.append(Op('asof', bare(column), {'how': f'groupby {name} of a date'}, text, 'python'))
        elif name in ('agg', 'aggregate') and recv is not None:
            by = self._groupby(node); funcs = []
            for a in list(node.args) + [k.value for k in node.keywords]:
                for sub in ast.walk(a):
                    s = _const_str(sub)
                    if s in _AGG_METHODS: funcs.append(_AGG_METHODS[s])
            for fn in dict.fromkeys(funcs): self.ops.append(Op('aggregate', '', {'func': fn, 'by': by or []}, text, 'python'))
        elif name in ('mean', 'median') and recv is None:                       # statistics.mean imported as a name
            self.ops.append(Op('aggregate', '', {'func': name, 'by': []}, text, 'python'))
        elif name in ('first', 'last', 'nth') and recv is not None and self._groupby(node) is not None:
            self.ops.append(Op('asof', '', {'how': f'groupby {name}'}, text, 'python'))
        elif name in ('head', 'tail') and recv is not None and self._groupby(node) is not None:
            self.ops.append(Op('asof', '', {'how': f'groupby {name}'}, text, 'python'))
        elif name in ('idxmax', 'idxmin') and recv is not None:
            cr = self.colref(recv); column = cr[0] if cr else ''
            if self._groupby(node) is not None: self.ops.append(Op('asof', bare(column), {'how': f'groupby {name}'}, text, 'python'))
            else: self._rank(node, column, 'desc' if name == 'idxmax' else 'asc', 1, name)
        elif name in ('nlargest', 'nsmallest') and recv is not None:
            n = node.args[0].value if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, int) else None
            heap = isinstance(recv, ast.Name) and recv.id == 'heapq'                 # heapq.nlargest(n, rows, key=...)
            cols = [] if heap else self._names(node.args[1] if len(node.args) > 1 else self._kw(node, 'columns'))
            self._rank(node, cols[0] if cols else self._key_column(node), 'desc' if name == 'nlargest' else 'asc', n, name)
        elif name == 'sort_values' and recv is not None:
            by = self._names(node.args[0] if node.args else self._kw(node, 'by'))
            asc = self._kw(node, 'ascending')
            if isinstance(asc, (ast.List, ast.Tuple)) and asc.elts: asc = asc.elts[0]
            direction = 'desc' if isinstance(asc, ast.Constant) and asc.value is False else 'asc'
            limit = self._limit_after(node)
            if limit is not None: self._rank(node, by[0] if by else '', direction, limit, 'sort_values')
        elif name == 'drop_duplicates':
            self.ops.append(Op('dedup', '', {'how': 'drop_duplicates'}, text, 'python'))
            if self._kw(node, 'keep') is not None or self._kw(node, 'subset') is not None or node.args:
                self.ops.append(Op('asof', '', {'how': 'drop_duplicates keeping one row per key'}, text, 'python'))
        elif name == 'unique' and recv is not None: self.ops.append(Op('dedup', '', {'how': 'unique'}, text, 'python'))
        elif name == 'set' and recv is None and node.args: self.ops.append(Op('dedup', '', {'how': 'set()'}, text, 'python'))
        elif name in ('max', 'min') and recv is None and self._kw(node, 'key') is not None:
            col = self._key_column(node)
            if datey(col): self.ops.append(Op('asof', bare(col), {'how': f'{name}() by a date key'}, text, 'python'))
            self._rank(node, col, 'desc' if (name == 'max') != self._key_negated(node) else 'asc', 1, f'{name}(key=...)')
        elif name == 'sorted' and recv is None or name == 'sort' and recv is not None and not node.args:
            rev = self._kw(node, 'reverse')
            direction = 'desc' if (isinstance(rev, ast.Constant) and rev.value is True) != self._key_negated(node) else 'asc'
            limit = self._limit_after(node)
            if limit is not None: self._rank(node, self._key_column(node), direction, limit, 'sorted')
        elif name == 'most_common' and recv is not None:
            n = node.args[0].value if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, int) else None
            self._rank(node, '', 'desc', n, 'most_common')
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript):
        if isinstance(node.ctx, ast.Load) and isinstance(node.value, ast.Name) and node.value.id in self.containers \
                and not isinstance(node.slice, (ast.Slice, ast.Constant)): self._lookup(node.value.id, node.slice, node)      # d[x['ref']]
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant):
        if isinstance(node.value, str) and len(node.value) > 25 and _SQL_START.match(node.value): self.sql.append(node.value)

    def visit_JoinedStr(self, node: ast.JoinedStr):
        s = ''.join(v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else '?' for v in node.values)
        if len(s) > 25 and _SQL_START.match(s): self.sql.append(s)
        for v in node.values:
            if isinstance(v, ast.FormattedValue): self.visit(v.value)


def _parse_python(code: str):
    """ast of the code; a snippet that fails to parse is retried without its unparseable lines (notebook magics, prompts)."""
    for attempt in (code, '\n'.join(l for l in code.splitlines() if not l.lstrip().startswith(('%', '!', '$ ', '>>> ')))):
        try: return ast.parse(attempt)
        except (SyntaxError, ValueError, RecursionError): continue
    return None


def ops_from_python(code: str) -> List[Op]:
    tree = _parse_python(code)
    if tree is None:
        return [op for m in re.finditer(r'(?is)(?:"""|\'\'\'|")(\s*(?:WITH|SELECT)\b.+?)(?:"""|\'\'\'|")', code) for op in ops_from_sql(m.group(1))]
    v = _Py(); v.collect_flow(tree); v.collect_aliases(tree)
    try: v.visit(tree)
    except RecursionError: return []
    ops = v.c.finish() + v.ops
    for o in ops:
        if o.kind == 'date_filter' and o.detail.get('preds'): o.detail['fmts'] = list(v.fmts)
    for s in dict.fromkeys(v.sql): ops += ops_from_sql(s)
    return ops


def sql_in_python(code: str) -> List[str]:
    """Complete SQL statements written as string constants in Python code (f-strings with placeholders are left out)."""
    tree = _parse_python(code)
    if tree is None: return []
    v = _Py(); v.collect_aliases(tree)
    try: v.visit(tree)
    except RecursionError: return []
    return [s for s in dict.fromkeys(v.sql) if '?' not in s and '{' not in s and '%s' not in s]


# ------------------------------------------------------------------ dispatch

def ops_from_code(lang: str, code: str) -> List[Op]:
    if lang == 'sql': return ops_from_sql(code)
    if lang == 'mongo': return ops_from_mongo(code)
    if lang == 'python': return ops_from_python(code)
    return []


def summarize(ops: List[Op]) -> List[str]:
    """One short line per op, for prompts and reports."""
    out = []
    for o in ops:
        d = o.detail
        if o.kind == 'date_filter': out.append(f"date filter on {o.column}: {d.get('lo') or '...'} to {d.get('hi') or '...'}")
        elif o.kind == 'filter': out.append(f"filter {o.column} {d.get('op')} {d.get('value')}")
        elif o.kind == 'exclude': out.append(f"exclude {o.column} {d.get('op')} {', '.join(d.get('values') or [])}")
        elif o.kind == 'join': out.append(f"{d.get('how')} join on {', '.join(d.get('keys') or []) or '?'}")
        elif o.kind == 'aggregate': out.append(f"{d.get('func')}({o.column})" + (f" by {', '.join(d['by'])}" if d.get('by') else ''))
        elif o.kind == 'rank': out.append(f"rank by {d.get('by') or '?'} {d.get('direction')}" + (f", keep {d['limit']}" if d.get('limit') else ''))
        elif o.kind == 'asof': out.append(f"dated selection ({d.get('how')})" + (f" on {o.column}" if o.column else ''))
        elif o.kind == 'dedup': out.append(f"de-duplication ({d.get('how')})")
        elif o.kind == 'extract': out.append(f"pattern {d.get('pattern')} on {o.column}")
    return list(dict.fromkeys(out))
