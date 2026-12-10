"""Step text and deterministic operation extraction (spec Sec. 5.2, steps 1-2).

A step is one tool call. Its text is the Bash command plus the content of any `python X.py` it runs.
Operations are the parts of a step that touch a card field: date predicates, joins, aggregating group-bys,
top-k rankings and other filters, found in SQL (sqlglot), Python/pandas (ast) and pymongo filter documents.
Peeks (`SELECT * ... LIMIT n`, `.head()`, PRAGMA, information_schema) are not operations.
`extract_ops` never raises.
"""
from __future__ import annotations
import ast, datetime as dt, os, re, stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..final30.conditions import CODEX_SHELL_TOOLS   # Bash and the (provisional) Codex shell tool names

SNIPPET = 400
FIELD = {'date_filter': 'event_date_field', 'window': 'time_window', 'join': 'population', 'groupby': 'aggregate',
         'rank': 'ranking', 'filter': 'filters'}


@dataclass
class Op:
    kind: str                     # date_filter | window | join | groupby | rank | filter
    field: str                    # a CARD_KEYS field
    columns: List[str]
    literals: List[str]
    snippet: str                  # <= 400 chars
    bounds: List[List[str]] = field(default_factory=list)   # [[cmp, literal]], cmp in >= > <= < = prefix
    context: str = ''             # ~10 source lines around a Python op (what r[1] means), <= CONTEXT chars


CONTEXT = 1500


def _op(kind: str, columns: Iterable[str], literals: Iterable[str], snippet: str, bounds=None, context: str = '') -> Op:
    cols = list(dict.fromkeys(c for c in columns if c))
    lits = list(dict.fromkeys(str(x) for x in literals))
    return Op(kind, FIELD[kind], cols, lits, (snippet or '')[:SNIPPET], [list(b) for b in (bounds or [])], (context or '')[-CONTEXT:])


# ------------------------------------------------------------------------------------------- step text
_PY_RUN = re.compile(r'(?:^|[\s;&|(])(?:\S*/)?python(?:3(?:\.\d+)?)?\s+(?:-[uOB]+\s+)*([^\s;&|<>]+\.py)\b')
FILE_MARK = re.compile(r'\n# --- file (.+?) ---\n')


def _lookup(files: Dict[str, str], name: str) -> Optional[str]:
    if name in files: return files[name]
    base = name.lstrip('./')
    for k, v in files.items():
        if k == base or k.endswith('/' + base): return v
    return None


MAX_FILE_BYTES = 1_000_000


def safe_read(work: Path, name: str) -> Optional[str]:
    """Content of `name` only if it is a regular, non-symlink file of at most MAX_FILE_BYTES that resolves inside
    `work`. The hook runs outside the agent's sandbox, so an agent-chosen path must never reach other host files
    (absolute paths, `..`, symlinked files or directories). Opened with O_NOFOLLOW and checked by inode against the
    resolved path, so a swap between the checks is refused too."""
    try:
        root = Path(work).resolve(strict=True)
        cand = Path(work) / name                       # an absolute `name` replaces work; checked below
        if cand.is_symlink(): return None
        rp = cand.resolve(strict=True)
        if not rp.is_relative_to(root) or rp == root: return None
        st = os.stat(rp, follow_symlinks=False)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE_BYTES: return None
        fd = os.open(rp, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
        try:
            fst = os.fstat(fd)
            if (fst.st_ino, fst.st_dev) != (st.st_ino, st.st_dev) or not stat.S_ISREG(fst.st_mode) or fst.st_size > MAX_FILE_BYTES:
                return None
            data = os.read(fd, MAX_FILE_BYTES + 1)
        finally:
            os.close(fd)
        if len(data) > MAX_FILE_BYTES: return None
        return data.decode('utf-8', errors='replace')
    except (OSError, ValueError, RuntimeError):
        return None


def _command(tool_input: Any) -> Optional[str]:
    """The shell text of a step: Claude's `command` string, or Codex's `command` / `cmd` (a string, or an argv list
    such as ['bash', '-lc', text])."""
    if not isinstance(tool_input, dict): return None
    cmd = tool_input.get('command', tool_input.get('cmd'))
    if isinstance(cmd, list) and cmd and all(isinstance(x, str) for x in cmd):
        if len(cmd) >= 3 and cmd[-2] in ('-c', '-lc') and Path(cmd[0]).name in ('bash', 'sh', 'zsh'): return cmd[-1]
        return ' '.join(cmd)
    return cmd if isinstance(cmd, str) else None


def step_text(hook_input: dict, work: Path, files: Optional[Dict[str, str]] = None) -> Optional[str]:
    """Bash (or a Codex shell tool, CODEX_SHELL_TOOLS): the command plus the content of every `python X.py` target
    (from `files` when given, otherwise read from `work`). Any other tool (Write/Edit included): None."""
    if not isinstance(hook_input, dict) or hook_input.get('tool_name') not in CODEX_SHELL_TOOLS: return None
    cmd = _command(hook_input.get('tool_input'))
    if not isinstance(cmd, str): return None
    parts = [cmd]
    for name in dict.fromkeys(m.group(1) for m in _PY_RUN.finditer(cmd)):
        content = None
        if files is not None: content = _lookup(files, name)
        else: content = safe_read(work, name)
        if content is not None: parts.append(f'# --- file {name} ---\n{content}')
    return '\n\n'.join(parts)


# ------------------------------------------------------------------------------------------- dates
_DATE = re.compile(r'^\s*(\d{4}-\d{2}(?:-\d{2})?)')
_YEAR = re.compile(r'^\s*((?:19|20)\d{2})\s*$')
_DATEY = re.compile(r'(date|time|year|month|day|_at$|^at_|created|updated|modified|ts$|^ts|period|when)', re.I)


def _date_lit(s: Any, year_ok: bool) -> Optional[str]:
    """The date part of a date-like literal ('2023-04-01', '2023-04', or a year when `year_ok`)."""
    if isinstance(s, bool) or s is None: return None
    s = str(s)
    m = _DATE.match(s)
    if m: return m.group(1)
    m = _YEAR.match(s)
    return m.group(1) if (m and year_ok) else None


_FLIP = {'>=': '<=', '<=': '>=', '>': '<', '<': '>', '=': '=', '!=': '!='}


# ------------------------------------------------------------------------------------------- SQL
from ..harness import _SQL   # noqa: E402  (same statement regex as sql_from_events)
_PEEK = re.compile(r'\b(pragma|information_schema|sqlite_master|sqlite_schema|pg_catalog)\b', re.I)


_SQL_LOOSE = re.compile(r'(?is)\b((?:WITH\b.*?\bSELECT|SELECT)\b.*?)(?:;|"""|\'\'\'|\n\s*\n|\n(?:PY|EOF|SQL)\b|$)')


def _clean(s: str) -> str:
    s = re.sub(r'\s+', ' ', s).strip().rstrip(';').rstrip('\\')
    s = s.replace('\\"', '"').replace("\\'", "'")
    for q in ('"', "'"):
        if s.endswith(q) and s.count(q) % 2 == 1: s = s[:-1].rstrip()
    return s


def _sql_statements(text: str) -> List[Tuple[str, Any]]:
    """(statement, sqlglot tree) for each SELECT / WITH statement in the text. The end of a statement embedded in
    a shell or Python string is found by trying the `sql_from_events` cut first, then longer cuts at quote marks."""
    text = text.replace('\\n', '\n')
    out, seen, covered = [], set(), -1
    for m in _SQL.finditer(text):
        start = m.start(1)
        if start < covered: continue
        cands = [m.group(1)]
        lm = _SQL_LOOSE.match(text, start)
        if lm:
            loose = lm.group(1); cands.append(loose)
            cuts = [i for i, c in enumerate(loose) if c in '"\'' and i > len(m.group(1)) - 1]
            cands += [loose[:i] for i in reversed(cuts[-12:])]
        for raw in cands:
            s = _clean(raw)
            if ' from ' not in s.lower() or len(s) > 20000: continue
            if _PEEK.search(s): break
            tree = _parse_sql(s)
            if tree is None: continue
            covered = start + len(raw)
            if s.lower() not in seen: seen.add(s.lower()); out.append((s, tree))
            break
    return out


def _parse_sql(s: str):
    import sqlglot
    for dialect in (None, 'sqlite', 'postgres', 'duckdb'):
        try:
            tree = sqlglot.parse_one(s, read=dialect)
            if tree is not None: return tree
        except Exception: continue
    return None


def _sql_ops(s: str, tree) -> List[Op]:
    from sqlglot import exp
    ops: List[Op] = []
    CMP = {exp.GTE: '>=', exp.GT: '>', exp.LTE: '<=', exp.LT: '<', exp.EQ: '=', exp.NEQ: '!='}

    def local(node):            # nodes of this SELECT, not of nested subqueries
        stack = [node]
        while stack:
            n = stack.pop(); yield n
            for c in n.iter_expressions():
                if not isinstance(c, (exp.Select, exp.Subquery)): stack.append(c)

    def cols(node): return [c.name for c in local(node) if isinstance(c, exp.Column) and c.name]

    def lits(node): return [l.this for l in local(node) if isinstance(l, exp.Literal)]

    def has_func(node): return any(isinstance(n, exp.Func) for n in local(node))

    def atoms(node):
        if isinstance(node, (exp.And, exp.Or)): return atoms(node.left) + atoms(node.right)
        if isinstance(node, (exp.Paren, exp.Not)): return atoms(node.this)
        return [node]

    for sel in tree.find_all(exp.Select):
        where, having = sel.args.get('where'), sel.args.get('having')
        joins, group, order, limit = sel.args.get('joins') or [], sel.args.get('group'), sel.args.get('order'), sel.args.get('limit')
        dates: Dict[Tuple[str, ...], List] = {}
        other_cols, other_lits, implicit = [], [], []
        for a in atoms(where.this) if where else []:
            cmp, col_side, lit_side, bnds = None, None, None, []
            if type(a) in CMP:
                l, r = a.left, a.right
                lc, rc = cols(l), cols(r)
                if lc and rc:
                    if isinstance(a, exp.EQ): implicit.append(a)
                    continue
                if lc: col_side, lit_side, cmp = l, r, CMP[type(a)]
                elif rc: col_side, lit_side, cmp = r, l, _FLIP[CMP[type(a)]]
                else: continue
                year_ok = has_func(col_side) or any(_DATEY.search(c) for c in cols(col_side))
                ds = [d for d in (_date_lit(x, year_ok) for x in lits(lit_side)) if d]
                bnds = [[cmp, d] for d in ds]
            elif isinstance(a, exp.Between):
                col_side = a.this
                year_ok = has_func(col_side) or any(_DATEY.search(c) for c in cols(col_side))
                lo = [d for d in (_date_lit(x, year_ok) for x in lits(a.args.get('low'))) if d]
                hi = [d for d in (_date_lit(x, year_ok) for x in lits(a.args.get('high'))) if d]
                ds = lo + hi; bnds = [['>=', d] for d in lo] + [['<=', d] for d in hi]
            elif isinstance(a, (exp.Like, exp.ILike)):
                col_side = a.this
                pat = ''.join(lits(a.expression))
                d = _date_lit(pat.strip('%_'), any(_DATEY.search(c) for c in cols(col_side)))
                ds = [d] if d and not pat.startswith('%') else []
                bnds = [['prefix', d] for d in ds]
            elif isinstance(a, exp.In):
                col_side = a.this
                year_ok = has_func(col_side) or any(_DATEY.search(c) for c in cols(col_side))
                ds = [d for d in (_date_lit(x, year_ok) for x in lits(a)) if d]
                bnds = [['=', d] for d in ds]
            else:
                other_cols += cols(a); other_lits += lits(a); continue
            if ds:
                dates.setdefault(tuple(cols(col_side)), []).append((ds, bnds))
            else:
                other_cols += cols(a); other_lits += lits(a)
        for c, items in dates.items():
            ops.append(_op('date_filter', c, [d for ds, _ in items for d in ds], s, [b for _, bs in items for b in bs]))
        if other_cols: ops.append(_op('filter', other_cols, other_lits, s))
        for j in joins:
            on = j.args.get('on'); using = j.args.get('using') or []
            jc = (cols(on) if on is not None else []) + [u.name for u in using if hasattr(u, 'name')]
            ops.append(_op('join', jc, [], s))
        for a in implicit: ops.append(_op('join', cols(a), [], s))
        if group is not None and any(isinstance(n, exp.AggFunc) for e in sel.expressions + ([having] if having else []) for n in local(e)):
            keys = [k.name if isinstance(k, exp.Column) else k.sql() for k in group.expressions]
            ops.append(_op('groupby', keys, [], s))
        if order is not None and limit is not None:
            n = limit.args.get('expression') or limit.this
            lim = n.this if isinstance(n, exp.Literal) else (n.sql() if n is not None else '')
            keys = [c for o in order.expressions for c in cols(o)]
            ops.append(_op('rank', keys, [lim] if lim else [], s))
    return ops


# ------------------------------------------------------------------------------------------- Python / pandas / pymongo
_SKIP_ATTR = {'str', 'dt', 'loc', 'iloc', 'values', 'astype', 'fillna', 'dropna', 'copy', 'lower', 'upper', 'strip',
              'to_numpy', 'abs'}
_DT_PARTS = {'year', 'month', 'day', 'date', 'hour', 'quarter', 'dayofweek', 'week', 'normalize'}   # only after .dt
_AGG = {'sum', 'mean', 'count', 'size', 'nunique', 'max', 'min', 'median', 'agg', 'aggregate', 'apply', 'std', 'var',
        'first', 'last', 'prod', 'value_counts'}
_MASK_CALLS = {'startswith', 'between', 'isin', 'contains', 'endswith', 'match'}
_DATE_CALLS = {'to_datetime', 'Timestamp', 'datetime', 'date', 'datetime64', 'ISODate', 'strptime'}
_CMP = {ast.GtE: '>=', ast.Gt: '>', ast.LtE: '<=', ast.Lt: '<', ast.Eq: '=', ast.NotEq: '!='}
_MONGO = {'$gte': '>=', '$gt': '>', '$lte': '<=', '$lt': '<', '$eq': '=', '$ne': '!='}


def _attr_chain(node) -> List[str]:
    out = []
    while True:
        if isinstance(node, ast.Attribute): out.append(node.attr); node = node.value
        elif isinstance(node, ast.Call): node = node.func
        elif isinstance(node, ast.Subscript): node = node.value
        else: return out


def _pcols(node) -> List[str]:
    """Column names referenced by a pandas column expression (df['c'], df.c, df.c.str..., pd.to_datetime(df.c))."""
    if isinstance(node, ast.Subscript):
        sl = node.slice
        if isinstance(sl, ast.Constant) and isinstance(sl.value, str): return [sl.value]
        if isinstance(sl, (ast.List, ast.Tuple)) and isinstance(node.value, ast.Attribute) and node.value.attr == 'loc' and len(sl.elts) == 2:
            e = sl.elts[1]
            if isinstance(e, ast.Constant) and isinstance(e.value, str): return [e.value]
        return _pcols(node.value) if isinstance(node.value, (ast.Attribute, ast.Subscript, ast.Call)) else []
    if isinstance(node, ast.Attribute):
        if node.attr in _SKIP_ATTR or (node.attr in _DT_PARTS and isinstance(node.value, ast.Attribute) and node.value.attr == 'dt'):
            return _pcols(node.value)
        if isinstance(node.value, (ast.Name, ast.Subscript, ast.Attribute)) and not (isinstance(node.value, ast.Name) and node.value.id in ('pd', 'np', 'datetime', 'dt', 'os', 'sys', 'self', 'args')):
            return [node.attr]
        return []
    if isinstance(node, ast.Call):
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr in _SKIP_ATTR | {'to_datetime', 'astype', 'fillna'}:
            if f.attr == 'to_datetime' and node.args: return _pcols(node.args[0])
            return _pcols(f.value)
        if isinstance(f, ast.Name) and f.id in ('str', 'int', 'float') and node.args: return _pcols(node.args[0])
    return []


def _pconst(node) -> List[str]:
    """Literal values of an expression: constants, pd.to_datetime('...'), datetime(2021, 1, 1), lists of these."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, int, float)) and not isinstance(node.value, bool):
        return [str(node.value)]
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)): return [v for e in node.elts for v in _pconst(e)]
    if isinstance(node, ast.Call):
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', '')
        if name in _DATE_CALLS:
            if node.args and all(isinstance(a, ast.Constant) and isinstance(a.value, int) for a in node.args[:3]) and len(node.args) >= 3:
                try: return [dt.date(*(a.value for a in node.args[:3])).isoformat()]
                except (ValueError, TypeError): return []
            if node.args: return _pconst(node.args[0])
    return []


def _seg(src: str, node) -> str:
    try: return (ast.get_source_segment(src, node) or '')[:SNIPPET]
    except Exception: return ''


class _PyScan:
    def __init__(self, src: str, tree: ast.AST):
        self.src, self.tree = src, tree
        self.ops: List[Op] = []
        for n in ast.walk(tree):
            for c in ast.iter_child_nodes(n): c._mr_parent = n   # type: ignore[attr-defined]
        # statement -> predicates
        self.preds: Dict[int, Dict[str, Any]] = {}
        self.handled: set = set()          # ids of Compare nodes already turned into predicates
        self.lines = src.splitlines()

    def stmt_of(self, node):
        while node is not None and not isinstance(node, ast.stmt): node = getattr(node, '_mr_parent', None)
        return node

    def in_mask(self, node) -> bool:
        p = getattr(node, '_mr_parent', None)
        while p is not None and not isinstance(p, ast.stmt):
            if isinstance(p, ast.Subscript): return True
            p = getattr(p, '_mr_parent', None)
        return False

    def add_pred(self, node, columns, values, bounds_cmp: Optional[str], year_ok: bool, strong: bool) -> bool:
        if not columns: return False
        ds = [d for d in (_date_lit(v, year_ok) for v in values) if d]
        st = self.stmt_of(node)
        slot = self.preds.setdefault(id(st), {'stmt': st, 'dates': {}, 'cols': [], 'lits': []})
        if ds:
            key = tuple(columns)
            b = [[bounds_cmp, d] for d in ds] if bounds_cmp else []
            cur = slot['dates'].setdefault(key, ([], []))
            cur[0].extend(ds); cur[1].extend(b)
            return True
        if strong:
            slot['cols'].extend(columns); slot['lits'].extend(values)
            return True
        return False

    def year_ok(self, node, columns) -> bool:
        return 'dt' in _attr_chain(node) or 'year' in _attr_chain(node) or any(_DATEY.search(c) for c in columns)

    def run(self) -> List[Op]:
        for n in ast.walk(self.tree):
            try: self.visit(n)
            except Exception: continue
        for n in ast.walk(self.tree):       # second pass: needs `handled` from the first
            try: self.plain_filter(n)
            except Exception: continue
        for slot in self.preds.values():
            snip = _seg(self.src, slot['stmt'])
            for c, (ds, bs) in slot['dates'].items(): self.ops.append(_op('date_filter', c, ds, snip, bs))
            if slot['cols']: self.ops.append(_op('filter', slot['cols'], slot['lits'], snip))
        for o in self.ops:
            if not o.context: o.context = self.context_for(o.snippet)
        return self.ops

    def context_for(self, snippet: str) -> str:
        """About 10 source lines before the op's first line, through 3 lines after its last."""
        if not snippet: return ''
        i = self.src.find(snippet[:120])
        if i < 0: return ''
        first = self.src.count('\n', 0, i)
        last = first + snippet.count('\n')
        return '\n'.join(self.lines[max(0, first - 10):last + 4])[-CONTEXT:]

    # ---- plain Python: filters in comprehensions and loop bodies, rankings with sort/sorted/max/min/most_common
    def in_loop(self, node) -> bool:
        p = getattr(node, '_mr_parent', None)
        while p is not None and not isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.Module)):
            if isinstance(p, (ast.For, ast.AsyncFor, ast.While)): return True
            p = getattr(p, '_mr_parent', None)
        return False

    def plain_filter(self, n):
        conds = []
        if isinstance(n, ast.comprehension): conds = list(n.ifs)
        elif isinstance(n, ast.If) and self.in_loop(n): conds = [n.test]
        for cond in conds:
            cmps = [c for c in ast.walk(cond) if isinstance(c, ast.Compare) and id(c) not in self.handled]
            if not cmps: continue
            text = _seg(self.src, cond) or ast.unparse(cond)
            other = False
            for c in cmps:
                self.handled.add(id(c))
                if len(c.ops) == 1 and type(c.ops[0]) in _CMP:
                    l, r = c.left, c.comparators[0]; cmp = _CMP[type(c.ops[0])]
                    if _pconst(r) and not _pconst(l): side, vals = l, _pconst(r)
                    elif _pconst(l) and not _pconst(r): side, vals, cmp = r, _pconst(l), _FLIP[cmp]
                    else: side, vals = None, []
                    if side is not None:
                        col = ast.unparse(side)
                        ds = [d for d in (_date_lit(v, bool(_DATEY.search(col))) for v in vals) if d]
                        if ds:
                            self.ops.append(_op('date_filter', [col], ds, text, [[cmp, d] for d in ds])); continue
                other = True
            if other:
                cols = [ast.unparse(x) for x in ast.walk(cond) if isinstance(x, (ast.Subscript, ast.Attribute))][:6]
                if not cols: cols = [x.id for x in ast.walk(cond) if isinstance(x, ast.Name)][:6]
                lits = [v for x in ast.walk(cond) if isinstance(x, ast.Constant) for v in _pconst(x)]
                self.ops.append(_op('filter', cols, lits, text))

    @staticmethod
    def _limit(sl) -> Optional[str]:
        if isinstance(sl, ast.Slice) and sl.lower is None and isinstance(sl.upper, ast.Constant) and isinstance(sl.upper.value, int):
            return str(sl.upper.value)
        if isinstance(sl, ast.Constant) and isinstance(sl.value, int) and sl.value >= 0: return str(sl.value + 1)
        return None

    def _following(self, stmt, k: int = 3) -> List[ast.stmt]:
        parent = getattr(stmt, '_mr_parent', None)
        for fld in ('body', 'orelse', 'finalbody', 'handlers'):
            body = getattr(parent, fld, None)
            if isinstance(body, list) and stmt in body:
                i = body.index(stmt); return body[i + 1:i + 1 + k]
        return []

    def plain_rank(self, n: ast.Call):
        f = n.func
        name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else '')
        kws = {k.arg for k in n.keywords}
        st = self.stmt_of(n)
        snip = _seg(self.src, st)
        if name in ('max', 'min') and isinstance(f, ast.Name) and 'key' in kws:
            self.ops.append(_op('rank', [], ['1'], snip)); return
        if name == 'most_common':
            self.ops.append(_op('rank', [], _pconst(n.args[0])[:1] if n.args else [], snip)); return
        if not ((name == 'sorted' and isinstance(f, ast.Name)) or (name == 'sort' and isinstance(f, ast.Attribute))) or not (kws & {'key', 'reverse'}):
            return
        lim = None
        parent = getattr(n, '_mr_parent', None)
        if isinstance(parent, ast.Subscript) and parent.value is n: lim = self._limit(parent.slice)
        target = None
        if name == 'sort' and isinstance(f.value, ast.Name): target = f.value.id
        elif isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name): target = st.targets[0].id
        if lim is None and target:
            for nxt in [st] + self._following(st):
                for x in ast.walk(nxt):
                    if isinstance(x, ast.Subscript) and isinstance(x.value, ast.Name) and x.value.id == target and x is not parent:
                        lim = self._limit(x.slice)
                        if lim is not None:
                            if nxt is not st: snip = (snip + '\n' + _seg(self.src, nxt))[:SNIPPET]
                            break
                if lim is not None: break
        self.ops.append(_op('rank', [], [lim] if lim else [], snip))

    def visit(self, n):
        if isinstance(n, ast.Call) and (isinstance(n.func, ast.Name) or (isinstance(n.func, ast.Attribute) and n.func.attr in ('sort', 'most_common'))):
            if isinstance(n.func, ast.Name) and n.func.id in ('nlargest', 'nsmallest'):
                lim = _pconst(n.args[0])[:1] if n.args else []
                self.ops.append(_op('rank', [], lim, _seg(self.src, self.stmt_of(n)))); return
            self.plain_rank(n); return
        if isinstance(n, ast.Compare) and len(n.ops) == 1 and type(n.ops[0]) in _CMP:
            l, r = n.left, n.comparators[0]
            cmp = _CMP[type(n.ops[0])]
            lc, rc = _pcols(l), _pcols(r)
            if lc and not rc and _pconst(r): cols, side, vals = lc, l, _pconst(r)
            elif rc and not lc and _pconst(l): cols, side, vals, cmp = rc, r, _pconst(l), _FLIP[cmp]
            else: return
            strong = self.in_mask(n) or isinstance(side, ast.Subscript)
            if self.add_pred(n, cols, vals, cmp, self.year_ok(side, cols), strong): self.handled.add(id(n))
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            a = n.func.attr
            if a in _MASK_CALLS:
                cols = _pcols(n.func.value)
                if not cols: return
                vals = [v for x in n.args for v in _pconst(x)]
                cmp = {'startswith': 'prefix', 'isin': '=', 'match': 'prefix'}.get(a)
                if a == 'between' and len(vals) >= 2:
                    yo = self.year_ok(n.func.value, cols)
                    lo, hi = _date_lit(vals[0], yo), _date_lit(vals[1], yo)
                    if lo or hi:
                        st = self.stmt_of(n)
                        slot = self.preds.setdefault(id(st), {'stmt': st, 'dates': {}, 'cols': [], 'lits': []})
                        cur = slot['dates'].setdefault(tuple(cols), ([], []))
                        for c2, d in (('>=', lo), ('<=', hi)):
                            if d: cur[0].append(d); cur[1].append([c2, d])
                        return
                self.add_pred(n, cols, vals, cmp, self.year_ok(n.func.value, cols), True)
            elif a == 'query' and n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):
                for m in re.finditer(r'`?([A-Za-z_][\w.]*)`?\s*(>=|<=|==|!=|>|<)\s*(?:([\'"])(.*?)\3|(\d+))', n.args[0].value):
                    col, cmp, val = m.group(1), m.group(2).replace('==', '='), m.group(4) if m.group(4) is not None else m.group(5)
                    self.add_pred(n, [col], [val], cmp, bool(_DATEY.search(col)), True)
            elif a in ('merge', 'merge_asof') or (a == 'join' and any(k.arg in ('on', 'how') for k in n.keywords)
                                                 and not isinstance(n.func.value, ast.Constant)):
                cols = []
                for k in n.keywords:
                    if k.arg in ('on', 'left_on', 'right_on'): cols += [v for v in _pconst(k.value)]
                how = [v for k in n.keywords if k.arg == 'how' for v in _pconst(k.value)]
                self.ops.append(_op('join', cols, how + (['asof'] if a == 'merge_asof' else []), _seg(self.src, self.stmt_of(n))))
            elif a == 'groupby':
                up, p = [], getattr(n, '_mr_parent', None)
                while isinstance(p, (ast.Attribute, ast.Call, ast.Subscript)):
                    if isinstance(p, ast.Attribute): up.append(p.attr)
                    p = getattr(p, '_mr_parent', None)
                if _AGG & set(up):
                    keys = [v for x in n.args[:1] for v in _pconst(x)] + [v for k in n.keywords if k.arg == 'by' for v in _pconst(k.value)]
                    self.ops.append(_op('groupby', keys, [], _seg(self.src, self.stmt_of(n))))
            elif a in ('nlargest', 'nsmallest'):
                lim = _pconst(n.args[0]) if n.args else [v for k in n.keywords if k.arg == 'n' for v in _pconst(k.value)]
                cols = [] if isinstance(n.func.value, ast.Name) and n.func.value.id == 'heapq' else \
                    (_pconst(n.args[1]) if len(n.args) > 1 else []) + [v for k in n.keywords if k.arg == 'columns' for v in _pconst(k.value)]
                self.ops.append(_op('rank', cols, lim[:1], _seg(self.src, self.stmt_of(n))))
            elif a in ('head', 'tail', 'idxmax', 'idxmin'):
                sort = self._sort_call(n.func.value)
                if a in ('head', 'tail') and sort is None: return
                lim = ['1'] if a in ('idxmax', 'idxmin') else (_pconst(n.args[0])[:1] if n.args else
                                                                 [v for k in n.keywords if k.arg == 'n' for v in _pconst(k.value)][:1] or ['5'])
                self.ops.append(_op('rank', self._sort_cols(sort), lim, _seg(self.src, self.stmt_of(n))))
        elif isinstance(n, ast.Subscript) and isinstance(n.value, ast.Attribute) and n.value.attr == 'iloc':
            sort = self._sort_call(n.value.value)
            if sort is None: return
            sl = n.slice
            if isinstance(sl, ast.Constant) and isinstance(sl.value, int): lim = [str(sl.value + 1)] if sl.value >= 0 else []
            elif isinstance(sl, ast.Slice) and sl.lower is None and isinstance(sl.upper, ast.Constant): lim = [str(sl.upper.value)]
            else: return
            self.ops.append(_op('rank', self._sort_cols(sort), lim, _seg(self.src, self.stmt_of(n))))
        elif isinstance(n, ast.Dict):
            self._mongo(n)

    @staticmethod
    def _sort_call(node):
        while isinstance(node, (ast.Call, ast.Attribute, ast.Subscript)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'sort_values': return node
            node = node.func if isinstance(node, ast.Call) else node.value
        return None

    @staticmethod
    def _sort_cols(sort) -> List[str]:
        if sort is None: return []
        return [v for x in sort.args[:1] for v in _pconst(x)] + [v for k in sort.keywords if k.arg == 'by' for v in _pconst(k.value)]

    def _mongo(self, d: ast.Dict):
        parent = getattr(d, '_mr_parent', None)
        is_filter = (isinstance(parent, ast.Call) and isinstance(parent.func, ast.Attribute)
                     and parent.func.attr in ('find', 'find_one', 'count_documents', 'delete_many', 'update_many') and parent.args and parent.args[0] is d)
        if isinstance(parent, ast.Dict):
            for k, v in zip(parent.keys, parent.values):
                if v is d and isinstance(k, ast.Constant) and k.value == '$match': is_filter = True
        for k, v in zip(d.keys, d.values):
            if not (isinstance(k, ast.Constant) and isinstance(k.value, str)) or k.value.startswith('$'): continue
            col = k.value
            if isinstance(v, ast.Dict):
                for kk, vv in zip(v.keys, v.values):
                    if isinstance(kk, ast.Constant) and kk.value in _MONGO:
                        self.add_pred(d, [col], _pconst(vv), _MONGO[kk.value], bool(_DATEY.search(col)), True)
                    elif isinstance(kk, ast.Constant) and kk.value == '$in':
                        self.add_pred(d, [col], _pconst(vv), '=', bool(_DATEY.search(col)), True)
            elif is_filter and _pconst(v):
                self.add_pred(d, [col], _pconst(v), '=', bool(_DATEY.search(col)), True)


# ------------------------------------------------------------------------------------------- driver
_HEREDOC = re.compile(r'<<-?\s*([\'"]?)(\w+)\1[^\n]*\n(.*?)\n\s*\2[ \t]*(?:\n|$)', re.S)
_PY_C = re.compile(r'(?:^|[\s;&|(])(?:\S*/)?python(?:3(?:\.\d+)?)?((?:\s+-[a-zA-BD-Z]+)*)\s+-c\s*')
_DQ_ESC = {'"', '\\', '$', '`', '\n'}


def _shell_word(text: str, i: int) -> Tuple[str, int]:
    r"""One shell word starting at text[i], unquoted as bash would: '...' literal, "..." with \\ \" \$ \` escapes,
    $'...' with C escapes, backslash outside quotes. Returns (word, end index). Unterminated quotes run to the end."""
    out, n = [], len(text)
    while i < n and not (text[i].isspace() or text[i] in ';&|<>()'):
        c = text[i]
        if c == "'":
            j = text.find("'", i + 1); j = n if j < 0 else j
            out.append(text[i + 1:j]); i = j + 1
        elif c == '$' and i + 1 < n and text[i + 1] == "'":
            i += 2
            while i < n and text[i] != "'":
                if text[i] == '\\' and i + 1 < n:
                    e = text[i + 1]; out.append({'n': '\n', 't': '\t', "'": "'", '\\': '\\', '"': '"'}.get(e, '\\' + e)); i += 2
                else: out.append(text[i]); i += 1
            i += 1
        elif c == '"':
            i += 1
            while i < n and text[i] != '"':
                if text[i] == '\\' and i + 1 < n and text[i + 1] in _DQ_ESC:
                    if text[i + 1] != '\n': out.append(text[i + 1])
                    i += 2
                else: out.append(text[i]); i += 1
            i += 1
        elif c == '\\' and i + 1 < n:
            out.append(text[i + 1]); i += 2
        else:
            out.append(c); i += 1
    return ''.join(out), i


def split_shell_chain(text: str) -> List[str]:
    """The commands of a shell line chained with `&&`, `||`, `;`, `|` or a newline, split outside quotes ('...',
    "..." with backslash escapes, $'...'); the separators are dropped. Unterminated quotes run to the end."""
    out, buf, i, n = [], [], 0, len(text)
    while i < n:
        c = text[i]
        if c == "'" or (c == '$' and i + 1 < n and text[i + 1] == "'"):
            j = i + (2 if c == '$' else 1)
            while j < n and text[j] != "'":
                j += 2 if (c == '$' and text[j] == '\\') else 1
            buf.append(text[i:j + 1]); i = j + 1
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == '\\' else 1
            buf.append(text[i:j + 1]); i = j + 1
        elif c == '\\' and i + 1 < n:
            buf.append(text[i:i + 2]); i += 2
        elif text.startswith(('&&', '||'), i) or c in ';|\n':
            out.append(''.join(buf)); buf = []
            i += 2 if text.startswith(('&&', '||'), i) else 1
        else:
            buf.append(c); i += 1
    out.append(''.join(buf))
    return [x for x in out if x.strip()]


def _c_spans(segment: str) -> List[Tuple[str, int, int]]:
    out = []
    for m in _PY_C.finditer(segment):
        code, end = _shell_word(segment, m.end())
        if code.strip(): out.append((code, m.end(), end))
    return out


def shell_c_sources(segment: str) -> List[str]:
    """The code strings of every `python -c <code>` in a shell command, unquoted as bash would."""
    return [c for c, _, _ in _c_spans(segment)]


def _python_sources(segment: str, is_file: bool) -> Tuple[List[str], str]:
    """(Python sources in the segment, the segment with embedded sources blanked out for the SQL pass)."""
    try:
        ast.parse(segment); return [segment], ''
    except Exception:
        if is_file: return [], segment
    spans = [(m.group(3), m.start(3), m.end(3)) for m in _HEREDOC.finditer(segment)] + _c_spans(segment)
    rest = segment
    for _, a, b in sorted(spans, key=lambda t: -t[1]):
        rest = rest[:a] + ' ' + rest[b:]
    return [c for c, _, _ in spans], rest


def _py_ops(src: str) -> List[Op]:
    try: tree = ast.parse(src)
    except Exception: return []
    return _PyScan(src, tree).run()


def _segments(text: str):
    """(SQL chunks, Python sources) of each segment of a step's text, in the order extract_ops reads them."""
    text = text.replace('\x00', '')
    pieces = FILE_MARK.split(text)
    segments = [(pieces[0], False)] + [(pieces[i + 1], True) for i in range(1, len(pieces) - 1, 2)]
    for seg, is_file in segments:
        sources, rest = _python_sources(seg, is_file)
        # SQL in the shell text, in each command of a chained shell line, and inside each (unescaped) source
        pieces_ = split_shell_chain(rest) if (rest and not is_file) else []
        yield [c for c in [rest] + (pieces_ if len(pieces_) > 1 else []) + sources if c], sources


def sql_statements(text: str) -> List[str]:
    """Every SELECT / WITH statement of a step's text (the statements extract_ops reads), once each. Never raises."""
    try:
        if not isinstance(text, str) or not text.strip(): return []
        out: List[str] = []
        for chunks, _ in _segments(text):
            for chunk in chunks:
                for s, _tree in _sql_statements(chunk):
                    if s not in out: out.append(s)
        return out
    except Exception:
        return []


def extract_ops(text: str) -> List[Op]:
    """Operations in a step's text, each mapped to one card field. Never raises."""
    try:
        if not isinstance(text, str) or not text.strip(): return []
        ops: List[Op] = []
        for chunks, sources in _segments(text):
            for chunk in chunks:
                for s, tree in _sql_statements(chunk):
                    try: ops += _sql_ops(s, tree)
                    except Exception: pass
            for src in sources:
                try: ops += _py_ops(src)
                except Exception: pass
        seen, out = set(), []
        for o in ops:
            k = (o.kind, tuple(o.columns), tuple(o.literals), o.snippet)
            if k not in seen: seen.add(k); out.append(o)
        return out
    except Exception:
        return []
