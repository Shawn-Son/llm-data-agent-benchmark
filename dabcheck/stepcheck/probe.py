"""Counterfactual probes: re-run the step the agent just executed under a small rewrite and compare the results.

A silent failure is a choice whose alternative would have changed the result. A probe makes that visible without
knowing the right answer: it rewrites the agent's own statement, runs both versions on the same database (read-only,
harness-side), and reports only a material difference, with the numbers.

  defect probes   rewrites that must not change the result of a sound step (an invariance was expected)
    limit         the statement without its LIMIT: does the limit cut the rows a later step computes on?
    date_parse    the rows the date predicate keeps vs the rows whose parsed date lies in the window that predicate
                  denotes (mixed formats in one column, a date literal compared with times of day)
    join_keys     the join as written vs the same join on canonical keys ('#', whitespace, case, embedded integer ids):
                  how many keys find a partner
    join_match    a join or lookup where most keys of the smaller side find no partner and no canonical rule helps:
                  the two columns encode their keys differently
    extract       a regular expression that reads numbers out of a text column: values that mention the pattern's
                  keyword and do not match, and captures that are part of a longer number ('30,522' read as 522)
    filter_values a text literal in a filter, grounded in the data: it matches nothing in its column while another column
                  holds it, or rows hold the same text written differently ('GetMe Bodied') or as an item of a list
  The date and join probes also cover Python steps, without running the agent's code: a date predicate is emulated
  from how the code reads the value (raw text, strptime with the formats in the code, an ISO parser), and a join
  written as a merge or as a set / dict lookup is evaluated from the key expressions on both sides (`safeeval`).
  fork probes     rewrites to another reading of the question that the card lists
    date_column   the same statement with the period on another candidate date column
    group_column  at answer time: the answer's group labels are values of one column, and a sibling column of the same
                  table (its name shares a word stem) refines it, splitting the same rows into other groups
                  (histological_type 'Astrocytoma' -> icd_o_3_histology '9400/3', '9401/3')

Only one step may call an LLM, and only when the session switches it on: for a join_match finding, a model proposes
how to rewrite the keys of both sides and `dabcheck.propose` keeps a proposal only if the data verifies it. Probes need the statement to parse and the tables to be readable; anything else is skipped
(`ProbeEngine.skipped` counts why), never an error.
"""
from __future__ import annotations
import datetime as dt
import re, sqlite3, threading, time
from collections import Counter, defaultdict
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from ..fdj.canonical import canonical_key
from .ops import Op, bare
from .safeeval import Unsupported, compile_key
from .resolve import _Catalog, contrasts, parse_dates, reading_for

def _suffix(v):
    """The part after the last separator: businessref_9 -> 9, project:abc -> abc."""
    k = canonical_key(v)
    return re.split(r'[_:/|-]', k)[-1] or None if k else None


def _alnum(v):
    k = canonical_key(v)
    return re.sub(r'[^0-9a-z]', '', k) or None if k else None


# repairs tried in order; each must keep distinct keys distinct (see _key_ladder). The name is what the warning says.
KEY_RULES = {'trimmed, without "#", case-folded': lambda v: canonical_key(v),
             'letters and digits only, lower case': _alnum,
             'the part after the last separator (_ : / | -)': _suffix,
             'embedded integer id': lambda v: canonical_key(v, numeric=True)}
KEY_CODE = {'trimmed, without "#", case-folded': "str(x).strip().lstrip('#').strip().lower()",
            'letters and digits only, lower case': "re.sub(r'[^0-9a-z]', '', str(x).strip().lstrip('#').lower())",
            'the part after the last separator (_ : / | -)': "re.split(r'[_:/|-]', str(x).strip().lstrip('#').lower())[-1]",
            'embedded integer id': "int(re.sub(r'\\D', '', str(x)) or -1)"}


_TABLE_REF = re.compile(r'(?i)\b(?:FROM|JOIN)\s+["`\[]?([A-Za-z_][\w$]*)')


class ProbeSkip(Exception):
    """A probe that cannot run here (unparseable statement, table too large, time-out)."""


def _regexp_replace(s, pattern, rep, flags=''):
    if s is None or pattern is None: return None
    try: return re.sub(pattern, re.sub(r'\\(\d)', r'\\g<\1>', rep or ''), str(s), count=0 if 'g' in (flags or '') else 1, flags=re.I if 'i' in (flags or '') else 0)
    except re.error: return None


def _regexp(pattern, s):
    if s is None or pattern is None: return None
    try: return re.search(pattern, str(s)) is not None
    except re.error: return None


def _split_part(s, sep, n):
    if s is None or not sep or not isinstance(n, int) or n < 1: return None
    parts = str(s).split(sep)
    return parts[n - 1] if n <= len(parts) else ''


# functions PostgreSQL and DuckDB statements use and sqlite lacks: with them a key expression such as
# regexp_replace(k.id, '[^0-9]', '', 'g') runs on the sqlite copy of a PostgreSQL dump as the agent wrote it
_SQLITE_FUNCTIONS = [('REGEXP_REPLACE', 3, _regexp_replace), ('REGEXP_REPLACE', 4, _regexp_replace), ('REGEXP', 2, _regexp),
                     ('SPLIT_PART', 3, _split_part),
                     ('LEFT', 2, lambda s, n: None if s is None else str(s)[:n] if n >= 0 else str(s)[:n]),
                     ('RIGHT', 2, lambda s, n: None if s is None else (str(s)[-n:] if n > 0 else '')),
                     ('REVERSE', 1, lambda s: None if s is None else str(s)[::-1]),
                     ('STRPOS', 2, lambda s, sub: None if s is None or sub is None else str(s).find(str(sub)) + 1),
                     ('STARTS_WITH', 2, lambda s, pre: None if s is None or pre is None else str(s).startswith(str(pre))),
                     ('LPAD', 3, lambda s, n, fill: None if s is None else str(s).rjust(n, (fill or ' ')[0])[:n]),
                     ('INITCAP', 1, lambda s: None if s is None else str(s).title())]


def _sqlite_functions(con, case_sensitive_like: bool) -> None:
    for name, n, fn in _SQLITE_FUNCTIONS:
        try: con.create_function(name, n, fn, deterministic=True)
        except (sqlite3.Error, TypeError): pass
    try: con.execute(f"PRAGMA case_sensitive_like = {'ON' if case_sensitive_like else 'OFF'}")
    except sqlite3.Error: pass


class Executor:
    """Read-only execution of SELECT statements against one DAB dataset, with a time limit per statement."""

    def __init__(self, ds, timeout: float = 8.0, max_dump_mb: float = 80.0, max_values: int = 400_000):
        self.ds = ds; self.timeout = timeout; self.max_dump_mb = max_dump_mb; self.max_values = max_values
        self.catalog = _Catalog(ds); self._values: Dict[tuple, Any] = {}
        self.slow: Counter = Counter()        # tables whose scans ran out of time: after two, full scans of them are skipped

    def engine(self, alias: str) -> str:
        return 'duckdb' if self.ds.kind(alias) == 'duckdb' else 'sqlite'        # postgres dumps are queried through sqlite

    def dialect(self, alias: str) -> str:
        return self.ds.kind(alias)

    def like_case_sensitive(self, alias: str) -> bool:
        """Whether LIKE tells 'An' from 'an' where the agent's statement ran. PostgreSQL and DuckDB do, sqlite does not; a
        harness that hands the agent sqlite copies of the PostgreSQL databases says so with DABCHECK_PG_ENGINE=sqlite."""
        import os
        kind = self.ds.kind(alias)
        if kind == 'postgres' and os.environ.get('DABCHECK_PG_ENGINE', '').strip().lower() == 'sqlite': kind = 'sqlite'
        return kind != 'sqlite'

    def alias_for(self, tables: List[str], hint: str = '') -> Optional[str]:
        if hint in self.ds.clients and self.ds.kind(hint) != 'mongo': return hint
        hits = Counter(self.catalog.tables[t.lower()][0] for t in tables if t.lower() in self.catalog.tables
                       and self.ds.kind(self.catalog.tables[t.lower()][0]) != 'mongo')
        return hits.most_common(1)[0][0] if hits else None

    def run(self, alias: str, sql: str, max_rows: int = 20000, sampled: bool = False) -> List[tuple]:
        if not re.match(r'(?is)^\s*(?:with|select)\b', sql): raise ProbeSkip('not a SELECT')
        tables = {t.lower() for t in _TABLE_REF.findall(sql)}
        if not sampled and any(self.slow[t] >= 2 for t in tables): raise ProbeSkip('slow table')
        try: return self._execute(alias, sql, max_rows, self.timeout * (2 if sampled else 1))
        except ProbeSkip as e:
            if 'nterrupt' in str(e):                              # sqlite: 'interrupted'; duckdb: InterruptException
                for t in tables: self.slow[t] += 3 if sampled else 1
                raise ProbeSkip('timed out')
            raise

    def _execute(self, alias: str, sql: str, max_rows: int, timeout: float) -> List[tuple]:
        kind = self.ds.kind(alias)
        try:
            if kind == 'duckdb':
                import duckdb
                con = duckdb.connect(str(self.ds.path(alias)), read_only=True)
                timer = threading.Timer(timeout, con.interrupt); timer.start()
                try: return con.execute(sql).fetchmany(max_rows)
                finally: timer.cancel(); con.close()
            if kind == 'sqlite': con, own = sqlite3.connect(f'file:{self.ds.path(alias)}?mode=ro', uri=True), True
            elif kind == 'postgres':
                if self.ds.path(alias).stat().st_size > self.max_dump_mb * 1e6: con, own = sqlite3.connect(f'file:{self._dump_file(alias)}?mode=ro', uri=True), True
                else: con, own = self.ds._pg_con(alias), False
            else: raise ProbeSkip(f'{kind} database')
            _sqlite_functions(con, self.like_case_sensitive(alias))
            deadline = time.time() + timeout
            con.set_progress_handler(lambda: time.time() > deadline, 20000)
            try: return con.execute(sql).fetchmany(max_rows)
            finally:
                con.set_progress_handler(None, 0)
                if own: con.close()
        except ProbeSkip: raise
        except Exception as e: raise ProbeSkip(f'{type(e).__name__}: {e}'[:160])

    def _dump_file(self, alias: str):
        """A large PostgreSQL dump as a sqlite file, built on first use under DABCHECK_PG_CACHE (default ~/.cache/dabcheck/pg)."""
        import os
        from pathlib import Path
        from ..util.pgdump import load_pgdump
        src = self.ds.path(alias)
        cache = Path(os.environ.get('DABCHECK_PG_CACHE', '~/.cache/dabcheck/pg')).expanduser()
        out = cache / f'{self.ds.name}_{alias}_{src.stat().st_size}.sqlite'
        if not out.exists():
            if os.environ.get('DABCHECK_PG_BUILD', '1') == '0': raise ProbeSkip('dump too large to load')
            cache.mkdir(parents=True, exist_ok=True); lock = out.with_suffix('.lock')
            try: fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:                       # another task is building it: wait for the file
                deadline = time.time() + 1800
                while not out.exists() and lock.exists() and time.time() < deadline: time.sleep(5)
                if out.exists(): return out
                raise ProbeSkip('dump too large to load')
            try:
                os.close(fd); tmp = out.with_suffix(f'.{os.getpid()}.part')
                load_pgdump(str(src), sqlite_path=str(tmp)).close(); tmp.rename(out)
            finally:
                if lock.exists(): lock.unlink()
        return out

    def prebuild(self) -> List[str]:
        """Convert every PostgreSQL dump too large for memory now, so that later probes (and hooks) find it ready."""
        done = []
        for alias in self.ds.clients:
            if self.ds.kind(alias) == 'postgres' and self.ds.path(alias).exists() and self.ds.path(alias).stat().st_size > self.max_dump_mb * 1e6:
                done.append(str(self._dump_file(alias)))
        return done

    def scalar(self, alias: str, sql: str) -> Any:
        rows = self.run(alias, sql, 1)
        return rows[0][0] if rows else None

    def tail_cond(self, alias: str, expr: str, tails: Tuple[str, ...]) -> str:
        """SQL condition keeping the values whose canonical form ends with one of `tails` (see ProbeEngine.sample)."""
        canon = f"LOWER(TRIM(REPLACE(CAST({expr} AS TEXT), '#', '')))"
        last = f'RIGHT({canon}, 2)' if self.engine(alias) == 'duckdb' else f'SUBSTR({canon}, -2)'
        return last + ' IN (' + ', '.join("'" + t.replace("'", "''") + "'" for t in tails) + ')'

    def values(self, alias: str, table: str, expr: str, where: str = '', tails: Tuple[str, ...] = (), on: str = '') -> Dict[Any, int]:
        """{value: rows} of an expression over one table (cached); refuses columns with too many distinct values.
        With `tails`, only rows whose key `on` (default: the expression itself) has a canonical form ending in one of them."""
        key = (alias, table, expr, where, tails, on)
        if tails and self.ds.kind(alias) != 'mongo':
            where = ' AND '.join(f'({c})' for c in (where, self.tail_cond(alias, on or expr, tails)) if c)
        if key not in self._values and self.ds.kind(alias) == 'mongo':
            # a collection: only a plain field can be read (no expression, no predicate)
            m = re.fullmatch(r'"([^"]+)"', expr)
            try:
                if not m or where: raise ProbeSkip('mongo: only plain fields')
                counts: Counter = Counter()
                for doc in self.ds.documents(alias, table):
                    v = doc.get(m.group(1))
                    if tails and (canonical_key(v) or '')[-2:] not in tails: continue
                    counts[v if v is None or isinstance(v, (str, int, float, bool)) else str(v)] += 1
                    if len(counts) > self.max_values: raise ProbeSkip('too many distinct values')
                self._values[key] = dict(counts)
            except ProbeSkip as e: self._values[key] = e
            except Exception as e: self._values[key] = ProbeSkip(f'{type(e).__name__}: {e}'[:160])
        if key not in self._values:
            try:
                rows = self.run(alias, f'SELECT {expr} AS v, COUNT(*) AS n FROM "{table}"' + (f' WHERE {where}' if where else '') + ' GROUP BY 1',
                                self.max_values + 1, sampled=bool(tails))
                if len(rows) > self.max_values: raise ProbeSkip('too many distinct values')
                self._values[key] = {r[0]: r[1] for r in rows}
            except ProbeSkip as e: self._values[key] = e          # a table too large or too slow is not tried again
        if isinstance(self._values[key], ProbeSkip): raise self._values[key]
        return self._values[key]


def _digest(obj: Any) -> str:
    """A short stable name for a resolution (or nothing), so cached probe results can be reused across processes."""
    import hashlib, json as _json
    return hashlib.sha1(_json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:12] if obj else ''


def _conjuncts(node, exp) -> Iterator[Any]:
    if isinstance(node, exp.And): yield from _conjuncts(node.this, exp); yield from _conjuncts(node.expression, exp)
    elif isinstance(node, exp.Paren): yield from _conjuncts(node.this, exp)
    elif node is not None: yield node


def _formats(values) -> int:
    """How many date spellings a column mixes (ISO, 'January 14, 2021 ...', '29 Oct 2020 ...', other)."""
    kinds = set()
    for v in list(values)[:2000]:
        s = str(v).strip()
        kinds.add('iso' if re.match(r'\d{4}-\d{2}-\d{2}', s) else 'month-first' if re.match(r'[A-Za-z]{3,9}\s+\d{1,2},', s)
                  else 'day-first' if re.match(r'\d{1,2}\s+[A-Za-z]{3}', s) else 'slash' if re.match(r'\d{1,2}/\d{1,2}/\d{2,4}', s) else 'other')
    return len(kinds)


_ISO_DAY = re.compile(r'^\s*\d{4}-\d{2}-\d{2}(?:$|[T\s])')
_CLOCK = re.compile(r'\b(\d{1,2}):(\d{2})(?::(\d{2}))?')


def _key_ladder(a_can: Dict[str, Dict[Any, Any]], b_can: Dict[str, Dict[Any, Any]], a_agent: set, b_agent: set, n_left: int) -> Optional[Dict[str, Any]]:
    """Distinct keys that find a partner as the agent wrote the join, and under each canonical rule; None when nothing is
    lost. `a_can[rule]` maps canonical key -> one raw value, for each rule of KEY_RULES."""
    agent = len(a_agent & b_agent)
    best, best_rule = agent, None
    base = next(iter(KEY_RULES))
    for name in KEY_RULES:
        n = len(a_can[name].keys() & b_can[name].keys())
        if name != base:
            # A rule that merges ids the plain canonical form keeps apart ('A12' and 'B12' -> 12) is not a key rule here.
            # One side may merge when it only spells the other side's ids in several ways ('KW0000010212', 'kw_10212'):
            # then the other side stays distinct and nearly all merged keys land on one of its ids.
            a_merges, b_merges = len(a_can[name]) < len(a_can[base]), len(b_can[name]) < len(b_can[base])
            if a_merges and b_merges: continue
            if a_merges and n < 0.9 * len(a_can[name]): continue
            if b_merges and n < 0.9 * len(b_can[name]): continue
        if n > best: best, best_rule = n, name
    if best_rule is None or best - agent < max(1, 0.02 * best): return None
    lost = []
    for k, v in a_can[best_rule].items():
        w = b_can[best_rule].get(k)
        if w is not None and str(v) != str(w) and str(v) not in b_agent: lost.append((str(v), str(w)))
        if len(lost) >= 2: break
    return {'agent': agent, 'canonical': best, 'rule': best_rule, 'left_keys': n_left, 'examples': lost}


def _anchor(pattern: str) -> str:
    """The longest literal word of a pattern: 'forks' in r'(\\d+) forks', 'CVE' in r'CVE-(\\d{4})-(\\d+)'. Rows that carry the
    word and do not match are the ones the pattern was meant for and missed."""
    p = re.sub(r'\\[A-Za-z]', ' ', pattern)                       # \d \b \s ...
    p = re.sub(r'\[[^\]]*\]', ' ', p)                           # character classes
    p = re.sub(r'\(\?[:=!<P][^)]{0,0}', ' ', p)                  # group syntax
    words = [w for w in re.findall(r'[A-Za-z]{3,}', p)]
    return max(words, key=len) if words else ''


def _truncated(m, text: str) -> Optional[Tuple[str, str]]:
    """(number as written, digits captured) when a captured run of digits is a piece of a longer number."""
    groups = range(1, (m.re.groups or 0) + 1) if m.re.groups else [0]
    for g in groups:
        got = m.group(g)
        if not got or not re.fullmatch(r'\d+', got): continue
        a, b = m.span(g)
        if re.search(r'\d[,.]$', text[max(0, a - 2):a]) or re.match(r'[,.]\d', text[b:b + 2]):
            lo, hi = a, b
            while lo > 0 and re.match(r'[\d,.]', text[lo - 1]): lo -= 1
            while hi < len(text) and re.match(r'[\d,.]', text[hi]): hi += 1
            token = text[lo:hi].strip(',.')
            if re.fullmatch(r'\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+', token): return token, got      # 30,522 or 4.5, not an id like 2366.2026.1
    return None


def _key_shape(keys: set) -> Tuple[float, float, float, frozenset]:
    """How the keys of one side are written: median length, share of digits, share of upper-case letters, and the
    punctuation most keys carry. Two columns that write their keys the same way give the same shape."""
    some = [str(v) for v in sorted(keys, key=str)[:400]]
    lens = sorted(len(v) for v in some); chars = max(sum(lens), 1)
    marks = Counter(ch for v in some for ch in set(v) if not ch.isalnum() and not ch.isspace())
    return (lens[len(lens) // 2], sum(ch.isdigit() for v in some for ch in v) / chars, sum(ch.isupper() for v in some for ch in v) / chars,
            frozenset(ch for ch, n in marks.items() if n >= 0.5 * len(some)))


def same_shape(a: set, b: set) -> bool:
    (la, da, ua, ma), (lb, db, ub, mb) = _key_shape(a), _key_shape(b)
    return abs(la - lb) <= max(1, 0.15 * max(la, lb)) and abs(da - db) <= 0.15 and abs(ua - ub) <= 0.15 and ma == mb


def _low_match(a_agent: set, b_agent: set, floor: float = 0.8, least: int = 20) -> Optional[Dict[str, Any]]:
    """Most keys of the smaller side find no partner although no canonical rule matches more. A foreign key into a
    larger table matches in full, whatever filters the query adds, so a low rate is not by design. Two causes are told
    apart by how the keys are written: the same way on both sides ('coverage': the tables hold different entities, and
    an inner join keeps only the overlap) or differently ('encoding': the keys have to be decoded first)."""
    small = min(len(a_agent), len(b_agent)); both = len(a_agent & b_agent)
    if small < least or both / small >= floor: return None
    for side in (a_agent, b_agent):
        some = sorted(side)[:200]
        if sum(len(str(v)) for v in some) / len(some) > 60: return None
    return {'matched': both, 'smaller_side': small, 'left_keys': len(a_agent), 'right_keys': len(b_agent),
            'cause': 'coverage' if same_shape(a_agent, b_agent) else 'encoding',
            'examples': [next(iter(sorted(a_agent - b_agent)), ''), next(iter(sorted(b_agent - a_agent)), '')]}


# numbers, dates, month names, bare wildcards: nothing to ground (date columns have their own probe)
_NOT_A_NAME = re.compile(r'(?i)^[^A-Za-z]*$|^\s*\d{4}-\d{2}|^[%\s]*(?:january|february|march|april|may|june|july|august|september|october|november|december|'
                         r'jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec|mon|tue|wed|thu|fri|sat|sun|am|pm)\.?[%\s\d,]*$')
_LISTY = re.compile(r'[,;|]')
# values that stand for "no value": excluding them is cleaning, not a reading of the question
_PLACEHOLDER = re.compile(r'(?i)^\s*(?:|null|none|nan|n/?a|na|unknown|unspecified|not available|not applicable|-+|\?+|\[.*\])\s*$')
GENERIC_WORDS = {'value', 'values', 'other', 'number', 'count', 'total', 'status', 'result', 'description', 'level', 'code'}


def _stem_shared(a: str, b: str, n: int = 6) -> bool:
    """Two column names that share a word stem of n+ letters ('histological_type', 'icd_o_3_histology')."""
    split = lambda s: [w for w in re.split(r'[^a-z]+', re.sub(r'([a-z])([A-Z])', r'\1_\2', s).lower()) if len(w) >= n and w not in GENERIC_WORDS]
    return any(x[:n] == y[:n] and (x.startswith(y[:max(n, len(y) - 3)]) or y.startswith(x[:max(n, len(x) - 3)])) for x in split(a) for y in split(b))


def _word(w: str) -> str:
    return w[:-3] + 'y' if w.endswith('ies') else w[:-1] if w.endswith('s') and not w.endswith('ss') else w


def _named(question: str, column: str) -> float:
    """Share of a column name's words (3+ letters) that the question uses, singular and plural alike."""
    words = [_word(w) for w in re.split(r'[^a-z]+', re.sub(r'([a-z])([A-Z])', r'\1_\2', column).lower()) if len(w) >= 3]
    said = {_word(w) for w in re.findall(r'[a-z]+', question.lower())}
    return sum(1 for w in words if w in said) / len(words) if words else 0.0


def _sample_rows(rows, k: int = 20) -> List[List[str]]:
    """The first rows of a result as text, kept with a probe result so that the answer can later be compared with them."""
    return [[str(v)[:80] for v in r] for r in list(rows)[:k]]


KEYWORD_SHARE = 0.3          # keyword_scope: share of an entity's linked rows that must mention the keyword
_KEYISH = re.compile(r'(?i)(?:^|_)(?:id|key|ref|code)$|[a-z]Id$|^id$')


def _fold(s: Any) -> str:
    """Letters and digits only, case-folded: 'GetMe Bodied' and 'get me bodied' are the same text."""
    return re.sub(r'[^0-9a-z]+', '', str(s).casefold())


def _spelled(core: str) -> Optional[Any]:
    """A pattern for the same text whatever the spacing, punctuation and case, bounded by non-alphanumerics at both ends:
    'get me bodied' finds 'GetMe Bodied' and 'Get-Me Bodied', not 'Target Me Bodied'. None for a text too short to
    ground, or one that begins or ends with a delimiter (':tomcat:', '/README.md'): there the delimiter is the point."""
    f = _fold(core); c = core.strip()
    if len(f) < 4 or not c[:1].isalnum() or not c[-1:].isalnum(): return None
    return re.compile(r'(?<![0-9a-z])' + r'[^0-9a-z]*'.join(re.escape(ch) for ch in f) + r'(?![0-9a-z])')


def _same_text(rx, core: str, value: str, whole: bool = False) -> bool:
    """The value spells the literal: the pattern matches, with at most one separator more than the literal itself has
    ('super-hero' for 'superhero'; not '_r_e_a_d_m_e' for 'readme')."""
    low = value.casefold()
    m = rx.fullmatch(low.strip()) if whole else rx.search(low)
    if m is None: return False
    seps = lambda t: len(re.findall(r'[^0-9a-z]+', t.casefold().strip()))
    return seps(m.group(0)) <= seps(core) + 1


def ground_literal(everything: Dict[Any, int], kept: set, op: str, lit: str, also_kept: frozenset = frozenset()) -> Optional[Dict[str, Any]]:
    """What a text test `column <op> lit` leaves out although the data holds the same text: values written differently
    ('near': other spacing, punctuation or case) and, for an equality, longer values that contain it as an item
    ('inside'). `kept`: the values the test keeps as the agent wrote it; `also_kept`: the values other tests of the same
    statement keep on this column (an agent that filters two spellings has both). None when there is nothing to report."""
    core = lit.strip('%') if op == 'like' else lit
    if op == 'like' and '%' in core: return None                       # a pattern with inner wildcards is not one text
    rows = sum(everything.get(v, 0) for v in kept)
    rx = _spelled(core)
    if rx is None: return {'literal': lit, 'op': op, 'rows': rows} if not rows else None
    f = _fold(core)
    whole = op in ('eq', '==') or (op == 'like' and not lit.startswith('%') and not lit.endswith('%'))
    near, inside = [], []
    for v, n in everything.items():
        if not isinstance(v, str) or v in kept or v in also_kept or len(v) > 4000: continue
        fv = _fold(v)
        if f not in fv: continue
        if whole:
            if fv == f and _same_text(rx, core, v, whole=True): near.append((v, n))
            elif fv != f and _same_text(rx, core, v): inside.append((v, n))
        elif op in ('startswith',) or (op == 'like' and not lit.startswith('%')):
            if fv.startswith(f) and rx.match(v.casefold().lstrip()) and _same_text(rx, core, v): near.append((v, n))
        elif _same_text(rx, core, v): near.append((v, n))
    if inside and rows and sum(1 for v, _ in inside if _LISTY.search(v)) < 0.5 * len(inside): inside = []     # longer names, not lists of items
    if len(near) > 200 or len(inside) > 5000: return None             # too loose a text to call these the same thing
    if not near and not inside: return {'literal': lit, 'op': op, 'rows': rows} if not rows else None
    top = lambda xs: [v[:80] for v, _ in sorted(xs, key=lambda t: -t[1])[:2]]
    case_only = bool(near) and all(core.casefold() in v.casefold() for v, _ in near)
    return {'literal': lit, 'op': op, 'rows': rows, 'near_rows': sum(n for _, n in near), 'near_values': [v for v, _ in near], 'near_examples': top(near),
            'case_only': case_only, 'inside_rows': sum(n for _, n in inside), 'inside_values': len(inside), 'inside_examples': top(inside)}


def _wordy(text: str) -> bool:
    """A word or a phrase ('head writer', 'massage'), not an id or a fragment of one: such a text can belong to a column."""
    return len(_fold(text)) >= 5 and re.fullmatch(r"[A-Za-z][A-Za-z '&.\-]*", text.strip()) is not None


def _widen(pattern: str, anchor: str, texts: List[Tuple[str, int]], flags: int) -> Optional[Dict[str, Any]]:
    """A pattern that reads the anchor's quantity in every phrasing seen in the data, and its coverage there.

    Candidates: the agent's pattern with thousands separators allowed in its digit groups, and a phrasing-agnostic
    pattern (a number right before the anchor word, or the anchor word followed by a few words and a number). The one
    that reads the most values that mention the anchor, without truncated captures, is returned."""
    if not anchor: return None
    a = re.escape(anchor.rstrip('s')) + r's?'
    cands = [re.sub(r'\\d\+(?![^\[]*\])', r'\\d[\\d,]*', pattern),
             rf'(\d[\d,]*(?:\.\d+)?)\s+{a}\b|\b{a}\b(?:\s+(?:count|number|total))?(?:\s+(?:of|is|was|:))?\s*(\d[\d,]*(?:\.\d+)?)',
             rf'(\d[\d,]*(?:\.\d+)?)\s+{a}\b|\b{a}\b[^.\d]{{0,25}}?(\d[\d,]*(?:\.\d+)?)']
    low = anchor.lower(); best = None
    for c in dict.fromkeys(cands):
        try: rx = re.compile(c, flags | re.I)
        except re.error: continue
        hit = cut = total = 0
        for v, n in texts:
            if low not in v.lower(): continue
            total += n; m = rx.search(v[:6000])
            if m:
                hit += n
                if _truncated(m, v[:6000]): cut += n
        if total and (best is None or (hit - cut) > (best['matched'] - best['truncated'])):
            best = {'pattern': c, 'matched': hit, 'truncated': cut, 'of': total}
    return best


_DATE_FORMATS = ['%Y-%m-%d', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%dT%H:%M:%S.%f%z', '%Y-%m-%d %H:%M',
                 '%B %d, %Y at %I:%M %p', '%B %d, %Y', '%d %b %Y, %H:%M', '%d %b %Y', '%d %B %Y', '%b %d, %Y',
                 '%m/%d/%Y', '%m/%d/%Y %H:%M', '%d/%m/%Y', '%Y/%m/%d', '%Y%m%d']


def date_formats(values: List[Any]) -> Tuple[List[str], int]:
    """The strptime formats that read a column's values (greedy cover), and how many values none of them reads."""
    left = {str(v).strip() for v in values if v is not None and str(v).strip()}
    chosen = []
    while left:
        best, got = None, set()
        for f in _DATE_FORMATS:
            if f in chosen: continue
            ok = set()
            for s_ in left:
                try: dt.datetime.strptime(s_, f); ok.add(s_)
                except ValueError: pass
            if len(ok) > len(got): best, got = f, ok
        if not best: break
        chosen.append(best); left -= got
    return chosen, len(left)


def _strptime_any(s: str, fmts: List[str]) -> bool:
    for f in fmts:
        for cand in (s, s.strip(), s[:19], s[:10]):          # lenient about slices the code may apply first
            try: dt.datetime.strptime(cand, f); return True
            except ValueError: continue
    return False


def _cmp(op: str, a, b) -> bool:
    return {'==': a == b, '>=': a >= b, '>': a > b, '<': a < b, '<=': a <= b}[op]


def _py_keeps(value: Any, day: Optional[dt.date], preds: List[Dict[str, Any]], fmts: List[str]) -> Optional[bool]:
    """Would the code's own predicates keep this raw value? None when a predicate cannot be emulated."""
    s = str(value)
    for p in preds:
        via, part, op, lit, kind = p['via'], p['part'], p['op'], p['lit'], p['kind']
        if via == 'string':
            if part == 'month': return None
            x = s[:4] if part in ('y', 'year') else s[:7] if part == 'ym' else s[:10] if part == 'date' else s
            if op == 'contains': ok = lit in s
            elif op == 'prefix': ok = x.startswith(lit)
            elif kind == 'int':
                if not x.strip().lstrip('-').isdigit(): return False          # int() fails: the row never passes
                ok = _cmp(op, int(x), p['num'])
            else: ok = _cmp(op, x, lit)
        elif via in ('strptime', 'iso', 'robust'):
            if via == 'strptime' and not fmts: return None
            parses = day is not None if via == 'robust' else bool(_ISO_DAY.match(s)) if via == 'iso' else _strptime_any(s, fmts)
            if not parses or day is None: return False                         # the parser gives nothing: the row drops out
            if part in ('y', 'year'): a, b = day.year, (p['num'] if p['num'] is not None else int(lit[:4]))
            elif part == 'month': a, b = day.month, p['num']
            elif part == 'ym': a, b = day.strftime('%Y-%m'), lit[:7]
            else:
                try: b = dt.date.fromisoformat(lit[:10]) if kind == 'day' else dt.date(int(lit[:4]), int(lit[5:7]) if kind == 'month' else 1, 1)
                except ValueError: return None
                a = day
                m = _CLOCK.search(s)
                timed = bool(m) and any(int(g or 0) for g in m.groups()) and part != 'date'
                if kind == 'day' and not p.get('has_time') and timed and a == b:   # a datetime after midnight against a date literal
                    ok = op in ('>', '>='); a = None
            if b is None: return None
            if a is not None: ok = _cmp('==' if op in ('prefix', 'contains') else op, a, b)
        else: return None
        if not ok: return False
    return True


class ProbeEngine:
    def __init__(self, ds, *, timeout: float = 5.0, measure_impact: bool = True):
        self.ex = Executor(ds, timeout); self.skipped: Counter = Counter(); self.ran: Counter = Counter()
        self._seen: Dict[tuple, List[Dict[str, Any]]] = {}                    # a statement repeated across runs is probed once
        self.clean: set = set()                                               # columns whose Python date filter was probed and found sound
        self.sound: set = set()                                               # columns whose SQL date filter in the last statement was sound
        self._keys: Dict[tuple, Any] = {}                                     # key columns: raw values, canonical maps, the agent's key sets
        self.skip_examples: Dict[str, str] = {}
        self.measure_impact = measure_impact; self.immaterial: Counter = Counter(); self.immaterial_log: List[Dict[str, Any]] = []
        # optional: JoinProblem -> propose_join result. Set by the session when proposals are switched on (the only
        # place a probe calls an LLM); what it returns is used only after the data has verified it (dabcheck.propose)
        self.proposer: Optional[Any] = None
        self.question: str = ''            # the question and the filters it states (set by the monitor from the card)

    def _propose(self, low: Dict[str, Any], la: tuple, lb: tuple, tails: tuple) -> Dict[str, Any]:
        """A low-match join with a verified rewrite of its keys attached as 'fix', when the proposer finds one."""
        if self.proposer is None: return low
        from ..propose import JoinProblem
        base = KEY_RULES[next(iter(KEY_RULES))]
        p = JoinProblem(f'{la[1]}.{la[2]}', f'{lb[1]}.{lb[2]}', self._raw(*la, tails), self._raw(*lb, tails), baseline=lambda v: base(v))
        self.ran['propose'] += 1
        try: got = self.proposer(p)
        except Exception as e:
            self.skipped[f'propose: {type(e).__name__}'] += 1; return low
        low = dict(low, proposals=len(got.get('tried') or []))
        if got.get('accepted'): low['fix'] = got['accepted']; self.ran['propose_accepted'] += 1
        return low

    # ------------------------------------------------------------ results kept between processes
    def load(self, path) -> None:
        """Probe results of earlier hook calls in the same session (a missing or unreadable file is an empty cache)."""
        import pickle
        try:
            with open(path, 'rb') as f: self._seen.update(pickle.load(f))
        except (OSError, EOFError, pickle.UnpicklingError, AttributeError, ValueError): pass

    def save(self, path) -> None:
        import os, pickle
        tmp = f'{path}.{os.getpid()}.tmp'
        with open(tmp, 'wb') as f: pickle.dump(self._seen, f)
        os.replace(tmp, path)

    # ------------------------------------------------------------ helpers
    def _parse(self, sql: str, alias: str):
        import sqlglot
        try: stmt = sqlglot.parse_one(sql, read=self.ex.dialect(alias))
        except Exception as e: raise ProbeSkip(f'parse: {type(e).__name__}')
        if stmt is None: raise ProbeSkip('empty statement')
        return stmt

    def _sql(self, node, alias: str) -> str:
        return node.sql(dialect=self.ex.engine(alias))

    def _table_of(self, col, aliases: Dict[str, str], alias: str) -> Optional[str]:
        """The table a column reference belongs to: by its qualifier, or the only table of the statement that has it."""
        if col.table: return aliases.get(col.table, col.table)
        owners = [t for t in dict.fromkeys(aliases.values())
                  if t.lower() in self.ex.catalog.tables and any(c.lower() == col.name.lower() for c in self.ex.catalog.tables[t.lower()][1])]
        return owners[0] if len(owners) == 1 else None

    def _real(self, table: str, column: str = '') -> Tuple[Optional[str], Optional[str]]:
        t = self.ex.catalog.tables.get(table.lower())
        if t is None: return None, None
        return self.ex.catalog.real[table.lower()], next((c for c in t[1] if c.lower() == column.lower()), None)

    def _raw(self, alias: str, table: str, column: str, tails: Tuple[str, ...] = ()) -> tuple:
        k = ('raw', alias, table, column, tails)
        if k not in self._keys: self._keys[k] = tuple(v for v in self.ex.values(alias, table, f'"{column}"', tails=tails) if v is not None)
        return self._keys[k]

    def sample(self, *sides: Tuple[str, str, str]) -> Tuple[str, ...]:
        """() when every key column can be read in full; otherwise the tails that define a sample of keys.

        A key is in the sample when its canonical form ends with one of a few two-character tails. The rule depends on
        the key alone, so both sides of a join keep the same keys and match rates on the sample estimate the full
        ones. The tails are the commonest endings in the first rows of the first column, enough to cover about 3%."""
        try:
            for s in sides: self._raw(*s)
            return ()
        except ProbeSkip: pass
        k = ('tails',) + sides
        if k not in self._keys:
            alias, table, column = sides[0]
            head = [r[0] for r in self.ex.run(alias, f'SELECT "{column}" FROM "{table}" LIMIT 4000', 4000, sampled=True) if r[0] is not None] \
                if self.ex.ds.kind(alias) != 'mongo' else []
            ends = Counter((canonical_key(v) or '')[-2:] for v in head)
            chosen, share = [], 0.0
            for t, n in ends.most_common():
                if len(t) < 2: continue
                chosen.append(t); share += n / len(head)
                if share >= 0.03 or len(chosen) >= 6: break
            self._keys[k] = tuple(sorted(chosen))
        if not self._keys[k]: raise ProbeSkip('no sample of keys')
        return self._keys[k]

    def _canon(self, alias: str, table: str, column: str, tails: Tuple[str, ...] = ()) -> Dict[str, Dict[Any, Any]]:
        k = ('canon', alias, table, column, tails)
        if k not in self._keys:
            raw = self._raw(alias, table, column, tails); out = {}
            for name, fn in KEY_RULES.items():
                m = {fn(v): v for v in raw}; m.pop(None, None); out[name] = m
            self._keys[k] = out
        return self._keys[k]

    def _agent_keys(self, alias: str, table: str, column: str, src: str, helpers: Optional[Dict[str, str]], tails: Tuple[str, ...] = ()) -> set:
        """The key set the agent's own expression produces over a column (as strings), without running its code."""
        k = ('agent', alias, table, column, src, tuple(sorted((helpers or {}).items())), tails)
        if k not in self._keys:
            fn = compile_key(src, helpers)
            self._keys[k] = {str(x) for x in (fn(v) for v in self._raw(alias, table, column, tails)) if x is not None}
        return self._keys[k]

    # ------------------------------------------------------------ probes
    def limit(self, alias: str, stmt, exp) -> Optional[Dict[str, Any]]:
        lim = stmt.args.get('limit')
        if lim is None or stmt.args.get('order') is not None: return None           # ORDER BY .. LIMIT is a ranking, not a cut
        try: n = int(lim.expression.this)
        except (AttributeError, TypeError, ValueError): return None
        full = stmt.copy(); full.set('limit', None); full.set('offset', None)
        total = self.ex.scalar(alias, f'SELECT COUNT(*) FROM ({self._sql(full, alias)}) AS _probe')
        self.ran['limit'] += 1
        if total is None or total <= n: return None
        filtered = any(stmt.args.get(k) for k in ('where', 'joins', 'group'))
        return {'probe': 'limit', 'limit': n, 'full': int(total), 'filtered': bool(filtered)}

    def date_parse(self, alias: str, stmt, exp, op: Op) -> Optional[Dict[str, Any]]:
        lo, hi = op.detail.get('lo'), op.detail.get('hi')
        if not (lo or hi) or op.column in ('', '?'): return None
        aliases = {t.alias_or_name: t.name for t in stmt.find_all(exp.Table) if t.name}
        keep, table = [], None
        for where in stmt.find_all(exp.Where):
            for c in _conjuncts(where.this, exp):
                if c.find(exp.Subquery) is not None: continue
                cols = list(c.find_all(exp.Column))
                if not cols or {x.name.lower() for x in cols} != {op.column.lower()}: continue
                owners = {self._table_of(x, aliases, alias) for x in cols}
                if len(owners) != 1 or None in owners: continue
                t = owners.pop()
                if table not in (None, t): continue
                table = t; c = c.copy()
                for x in c.find_all(exp.Column): x.set('table', None)
                keep.append(self._sql(c, alias))
        if not keep or table is None: return None
        real_t, real_c = self._real(table, op.column)
        if not real_t or not real_c or self.ex.catalog.tables[real_t.lower()][0] != alias: return None
        everything = self.ex.values(alias, real_t, f'"{real_c}"')
        kept = self.ex.values(alias, real_t, f'"{real_c}"', ' AND '.join(f'({k})' for k in keep))
        self.ran['date_parse'] += 1
        raw = [v for v in everything if v is not None]
        parsed = dict(zip(raw, parse_dates(raw)))
        if sum(1 for d in parsed.values() if d is not None) < 0.5 * max(len(raw), 1): return None       # not a date column
        lo_d = dt.date.fromisoformat(lo) if lo else None; hi_d = dt.date.fromisoformat(hi) if hi else None
        inside = {v for v, d in parsed.items() if d is not None and (lo_d is None or d >= lo_d) and (hi_d is None or d <= hi_d)}
        missed = sorted((v for v in inside if v not in kept), key=str)
        extra = sorted((v for v in kept if v is not None and v not in inside and parsed.get(v) is not None), key=str)
        n_missed, n_extra = sum(everything[v] for v in missed), sum(kept[v] for v in extra)
        if not n_missed and not n_extra: self.sound.add(real_c.lower()); return None
        fmts, unread = date_formats(raw)
        return {'probe': 'date_parse', 'table': real_t, 'column': real_c, 'window': [lo, hi], 'kept': sum(kept.values()), 'formats_found': fmts, 'unread': unread,
                'in_window': sum(everything[v] for v in inside), 'missed': n_missed, 'extra': n_extra, 'formats': _formats(raw),
                'missed_examples': [str(v) for v in missed[:2]], 'extra_examples': [str(v) for v in extra[:2]],
                '_repair': ('date', op.column, table, sorted(inside, key=str))}

    def join_keys(self, alias: str, stmt, exp) -> List[Dict[str, Any]]:
        aliases = {t.alias_or_name: t.name for t in stmt.find_all(exp.Table) if t.name}
        out = []; n_eq = -1
        for j in stmt.find_all(exp.Join):
            on = j.args.get('on')
            if on is None: continue
            for eq in on.find_all(exp.EQ):
                n_eq += 1
                sides = []
                for node in (eq.this, eq.expression):
                    cols = list(node.find_all(exp.Column))
                    if len({(c.table, c.name) for c in cols}) != 1 or node.find(exp.Subquery) is not None: sides = []; break
                    t = self._table_of(cols[0], aliases, alias)
                    real_t, real_c = self._real(t, cols[0].name) if t else (None, None)
                    if not real_t or not real_c or self.ex.catalog.tables[real_t.lower()][0] != alias: sides = []; break
                    expr = node.copy()
                    for x in expr.find_all(exp.Column): x.set('table', None)
                    sides.append((real_t, real_c, self._sql(expr, alias)))
                if len(sides) != 2 or sides[0][:2] == sides[1][:2]: continue
                (ta, ca, ea), (tb, cb, eb) = sides
                tails = self.sample((alias, ta, ca), (alias, tb, cb))
                a_agent = {str(v) for v in self.ex.values(alias, ta, ea, tails=tails, on=f'"{ca}"') if v is not None}
                b_agent = {str(v) for v in self.ex.values(alias, tb, eb, tails=tails, on=f'"{cb}"') if v is not None}
                self.ran['join_keys'] += 1; self.ran['sampled'] += bool(tails)
                lad = _key_ladder(self._canon(alias, ta, ca, tails), self._canon(alias, tb, cb, tails), a_agent, b_agent, len(self._raw(alias, ta, ca, tails)))
                if lad: out.append(dict(lad, probe='join_keys', left=f'{ta}.{ca}', right=f'{tb}.{cb}', sampled=bool(tails), _repair=('join', n_eq, lad['rule'])))
                else:
                    low = _low_match(a_agent, b_agent)
                    if low: out.append(dict(self._propose(low, (alias, ta, ca), (alias, tb, cb), tails), probe='join_match', left=f'{ta}.{ca}', right=f'{tb}.{cb}', sampled=bool(tails)))
        return out

    def _spread(self, alias: str, table: str, rows: int) -> str:
        """FROM clause for about `rows` rows of a table taken from eight places along it, not only its head (a table
        sorted by person or by date holds other values further down). sqlite: ranges of rowid; elsewhere the head."""
        if self.ex.engine(alias) == 'sqlite':
            try: top = self.ex.scalar(alias, f'SELECT MAX(rowid) FROM "{table}"')
            except ProbeSkip: top = None
            if isinstance(top, int) and top > rows:
                parts = 64 if rows >= 6400 else 8
                step, span = top // parts, max(rows // parts, 1)
                return f'(SELECT * FROM "{table}" WHERE ' + ' OR '.join(f'rowid BETWEEN {i * step + 1} AND {i * step + span}' for i in range(parts)) + ') AS _part'
        return f'(SELECT * FROM "{table}" LIMIT {rows}) AS _part'

    def _texty(self, alias: str, table: str, cols: List[str]) -> List[str]:
        """The columns of a table that hold words (names, labels, notes): not numbers, dates, hashes or encoded ids."""
        k = ('texty', alias, table)
        if k not in self._keys:
            try: rows = self.ex.run(alias, 'SELECT ' + ', '.join(f'"{c}"' for c in cols) + f' FROM {self._spread(alias, table, 400)}', 400, sampled=True)
            except ProbeSkip: rows = []
            keep = []
            for i, c in enumerate(cols):
                vals = [r[i] for r in rows if r[i] is not None and r[i] != '']
                words = sum(1 for v in vals if isinstance(v, str) and re.search(r'[A-Za-z]{3}', v) and not re.fullmatch(r'[0-9a-fA-F]{16,}', v.strip()))
                if vals and words >= 0.5 * len(vals): keep.append(c)
            self._keys[k] = keep
        return self._keys[k]

    def _elsewhere(self, alias: str, lits: List[str], skip: Tuple[str, str], first: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        """For texts that match nothing in the column they were tested on: the other columns of the dataset that hold
        them. One pass over a spread sample of each table (statement tables first, same database first), within a few
        seconds. A column where the text is the whole value, or nearly, comes before one where it is a word in a
        longer text; when some column has the former, the latter are dropped."""
        k = ('elsewhere', alias, tuple(lits), skip)
        if k in self._keys: return self._keys[k]
        found: Dict[str, List[Dict[str, Any]]] = {l: [] for l in lits}
        deadline = time.time() + 10
        order = sorted(self.ex.catalog.tables.items(), key=lambda kv: (kv[0] not in {t.lower() for t in first}, kv[1][0] != alias))
        q = lambda l: l.lower().replace("'", "''")
        for low, (a, cols) in order:
            if time.time() > deadline: break
            if self.ex.ds.kind(a) == 'mongo' or self.ex.slow[low] >= 2: continue
            real = self.ex.catalog.real[low]
            cols = [c for c in self._texty(a, real, cols) if c.lower() != skip[1].lower()][:30]       # the same column name elsewhere is its key, not another home
            if not cols: continue
            rows = max(16000, 1_600_000 // (len(cols) * len(lits)))
            exprs = []
            for c in cols:
                v = f'LOWER(CAST("{c}" AS TEXT))'
                for l in lits:
                    exprs.append(f"SUM(CASE WHEN INSTR({v}, '{q(l)}') > 0 THEN 1 ELSE 0 END)")
                    exprs.append(f"SUM(CASE WHEN INSTR({v}, '{q(l)}') > 0 AND LENGTH({v}) <= {len(l) + 6} THEN 1 ELSE 0 END)")
            try: row = self.ex.run(a, f'SELECT COUNT(*), {", ".join(exprs)} FROM {self._spread(a, real, rows)}', 1, sampled=True)
            except ProbeSkip: continue
            if not row or not row[0][0]: continue
            scanned, counts = row[0][0], row[0][1:]
            for i, c in enumerate(cols):
                for j, l in enumerate(lits):
                    n, whole = counts[2 * (i * len(lits) + j)], counts[2 * (i * len(lits) + j) + 1]
                    if n: found[l].append({'table': real, 'column': c, 'rows': int(n), 'whole': int(whole or 0), 'scanned': int(scanned), 'whole_table': scanned < rows})
        for l in found:
            hits = found[l]
            if any(h['whole'] for h in hits): hits = [h for h in hits if h['whole']]
            found[l] = sorted(hits, key=lambda d: (-d['whole'] / d['scanned'], -d['rows'] / d['scanned']))[:2]
        self._keys[k] = found
        return found

    def filter_values(self, alias: str, stmt, exp) -> List[Dict[str, Any]]:
        """Text literals in WHERE, grounded in the data: a value that matches nothing in the column it is tested on while
        another column holds it, and rows that hold the same text written differently or as an item of a longer value."""
        aliases = {t.alias_or_name: t.name for t in stmt.find_all(exp.Table) if t.name}
        tests: Dict[Tuple[str, str, str], List[Tuple[str, str, str]]] = {}        # (statement table, real table, real column) -> (op, literal, predicate)
        n_lits = 0
        for where in stmt.find_all(exp.Where):
            for node in where.find_all(exp.EQ, exp.In, exp.Like, exp.ILike):
                anc, negated = node.parent, bool(node.args.get('negate'))
                while anc is not None and anc is not where:
                    if isinstance(anc, exp.Not): negated = True; break
                    anc = anc.parent
                lhs = node.this
                if negated or lhs.find(exp.Subquery) is not None or lhs.find(exp.Literal) is not None: continue
                cols = list(lhs.find_all(exp.Column))
                if len({(c.table, c.name) for c in cols}) != 1: continue
                lits = list(node.expressions) if isinstance(node, exp.In) else [node.expression]
                if isinstance(node, exp.In) and (node.args.get('query') is not None or not lits or len(lits) > 12): continue
                lits = [l.this if isinstance(l, (exp.Lower, exp.Upper)) else l for l in lits]
                if not all(isinstance(l, exp.Literal) and l.is_string for l in lits): continue
                t = self._table_of(cols[0], aliases, alias)
                real_t, real_c = self._real(t, cols[0].name) if t else (None, None)
                if not real_t or not real_c or self.ex.catalog.tables[real_t.lower()][0] != alias: continue
                for l in lits:
                    text = str(l.this)
                    if _NOT_A_NAME.match(text) or len(_fold(text)) < 4 or n_lits >= 8: continue
                    pred = exp.EQ(this=lhs.copy(), expression=l.copy()) if isinstance(node, exp.In) else node.copy()
                    for x in pred.find_all(exp.Column): x.set('table', None)
                    tests.setdefault((t, real_t, real_c), []).append(('eq' if isinstance(node, (exp.EQ, exp.In)) else 'like', text, self._sql(pred, alias)))
                    n_lits += 1
        out = []
        for (t, real_t, real_c), group in tests.items():
            everything = self.ex.values(alias, real_t, f'"{real_c}"')
            self.ran['filter_values'] += 1
            found, kept_all, widened = [], set(), set()
            kept_by = {(op, text): set(self.ex.values(alias, real_t, f'"{real_c}"', pred)) for op, text, pred in dict.fromkeys(group)}
            for kept in kept_by.values(): kept_all |= kept
            for (op, text), kept in kept_by.items():
                g = ground_literal(everything, kept, op, text, frozenset(kept_all - kept))
                if g is None: continue
                widened |= set(g.get('near_values') or [])
                found.append(g)
            dead = [g['literal'].strip('%') for g in found if not g['rows'] and not g.get('near_rows') and not g.get('inside_rows') and _wordy(g['literal'].strip('%'))]
            if dead:
                where_else = self._elsewhere(alias, dead, (real_t, real_c), list(aliases.values()))
                for g in found:
                    if not g['rows'] and g['literal'].strip('%') in where_else: g['elsewhere'] = where_else[g['literal'].strip('%')]
            found = [g for g in found if g.get('near_rows') or g.get('inside_rows') or g.get('elsewhere')]
            if not found: continue
            for g in found: g['near_values'] = len(g.get('near_values') or [])
            r = {'probe': 'filter_values', 'table': real_t, 'column': real_c, 'tests': found[:6], 'like_ignores_case': not self.ex.like_case_sensitive(alias)}
            if widened and len(group) == 1 and all(isinstance(v, str) for v in kept_all | widened):
                r['_repair'] = ('values', real_c, t, sorted(kept_all | widened))
            out.append(r)
        return out

    def py_filter(self, op: Op, hint: List[str], tables_for=None) -> Optional[Dict[str, Any]]:
        """The same grounding for a text test written in Python (==, in, startswith, str.contains). How the code folds
        case is not known here, so the test is taken to ignore case: only other spacing or punctuation counts as near."""
        d = op.detail; text = str(d.get('value') or '')
        kind = {'==': 'eq', 'contains': 'contains', 'startswith': 'startswith', 'in': 'eq'}.get(str(d.get('op')))
        if kind is None or _NOT_A_NAME.match(text) or len(_fold(text)) < 4 or (d.get('op') == 'in' and ',' in text): return None
        traced = tables_for(d.get('sources')) if tables_for else []
        owners = self._owners(op.column, traced) if traced else []
        if len(owners) != 1: owners = self._owners(op.column, hint)
        if len(owners) != 1: raise ProbeSkip('column not located' if not owners else 'column in several tables')
        alias, table, col = owners[0]
        everything = self.ex.values(alias, table, f'"{col}"')
        low = text.casefold()
        keep = (lambda v: v.casefold().strip() == low.strip()) if kind == 'eq' else (lambda v: v.casefold().lstrip().startswith(low)) if kind == 'startswith' \
            else (lambda v: low in v.casefold())
        kept = {v for v in everything if isinstance(v, str) and keep(v)}
        self.ran['py_filter_values'] += 1
        g = ground_literal(everything, kept, kind, text)
        if g is None: return None
        if not g['rows'] and not g.get('near_rows') and not g.get('inside_rows') and _wordy(text):
            g['elsewhere'] = self._elsewhere(alias, [text], (table, col), hint).get(text) or []
        if not (g.get('near_rows') or g.get('inside_rows') or g.get('elsewhere')): return None
        g['near_values'] = len(g.get('near_values') or [])
        return {'probe': 'filter_values', 'lang': 'python', 'table': table, 'column': col, 'tests': [g], 'like_ignores_case': True}

    def exclusions(self, alias: str, stmt, exp) -> List[Dict[str, Any]]:
        """Fork: a text condition that drops rows (NOT LIKE, <>, NOT IN) which the question does not state. The statement
        is re-run without it; reported when that changes what it returns. Placeholders (empty, null, N/A, '[Not
        Available]') and exclusions whose text the question itself names are not reported."""
        if not isinstance(stmt, exp.Select) or stmt.args.get('where') is None: return []
        aliases = {t.alias_or_name: t.name for t in stmt.find_all(exp.Table) if t.name}
        question = (self.question or '').lower()
        out = []
        for c in list(_conjuncts(stmt.args['where'].this, exp)):
            inner = c.this if isinstance(c, exp.Not) else c
            negated = isinstance(c, exp.Not) or bool(inner.args.get('negate'))
            if isinstance(inner, exp.NEQ): negated, lits = True, [inner.expression]
            elif isinstance(inner, (exp.Like, exp.ILike)) and negated: lits = [inner.expression]
            elif isinstance(inner, exp.In) and negated and inner.args.get('query') is None: lits = list(inner.expressions)
            else: continue
            if not lits or not all(isinstance(l, exp.Literal) and l.is_string for l in lits): continue
            cols = list(inner.this.find_all(exp.Column))
            if len({(x.table, x.name) for x in cols}) != 1 or inner.find(exp.Subquery) is not None: continue
            cores = [str(l.this).strip('%').strip() for l in lits]
            if any(_PLACEHOLDER.match(k) or re.fullmatch(r'[\d\s.,:/-]+', k) for k in cores): continue     # numbers and years: a period, not a kind
            # the question names it: a word, or a short symbol it quotes ('>')
            if any((len(k) >= 3 and k.lower() in question) or (k and re.search('[\'"`]' + re.escape(k.lower()) + '[\'"`]', question)) for k in cores): continue
            t = self._table_of(cols[0], aliases, alias)
            real_t, real_c = self._real(t, cols[0].name) if t else (None, None)
            if not real_t or not real_c: continue
            mutant = stmt.copy()
            for m in mutant.args['where'].find_all(type(c)):
                if m == c:
                    if m is mutant.args['where'].this: mutant.args['where'].set('this', exp.true())
                    else: m.replace(exp.true())
                    break
            count = lambda s: self.ex.scalar(alias, f'SELECT COUNT(*) FROM ({self._sql(s, alias)}) AS _probe')
            base = stmt.copy(); wide = mutant.copy()
            for s in (base, wide): s.set('limit', None); s.set('offset', None)
            n_kept, n_all = count(base), count(wide)
            self.ran['exclusions'] += 1
            if n_kept is None or n_all is None or n_all <= n_kept: continue
            if n_all - n_kept > 0.5 * n_all: continue                                       # a filter that removes most rows is the selection itself
            positive = inner.copy()
            if isinstance(positive, exp.NEQ): positive = exp.EQ(this=positive.this, expression=positive.expression)
            positive.set('negate', None)
            for x in positive.find_all(exp.Column): x.set('table', None)
            try: ex_vals = [str(v) for v in list(self.ex.values(alias, real_t, f'"{real_c}"', self._sql(positive, alias)))[:2]]
            except ProbeSkip: ex_vals = []
            try: base_rows, wide_rows = self.ex.run(alias, self._sql(stmt, alias), 200), self.ex.run(alias, self._sql(mutant, alias), 200)
            except ProbeSkip: base_rows, wide_rows = [], []
            out.append({'probe': 'exclusion', 'table': real_t, 'column': real_c, 'condition': self._sql(c, alias), 'core': cores[0],
                        'dropped': int(n_all - n_kept), 'rows': int(n_all), 'examples': ex_vals,
                        'base_sample': _sample_rows(base_rows), 'alt_sample': _sample_rows([r for r in wide_rows if tuple(r) not in {tuple(x) for x in base_rows}] or wide_rows)})
        return out[:2]

    def keyword_scope(self, alias: str, stmt, exp) -> List[Dict[str, Any]]:
        """Fork: entities kept by a keyword test on their own text (LIKE '%massage%' on name or description) are compared
        with the entities whose linked rows (same key column in another table: reviews, notes) mention the keyword. The
        entities found only through the linked text are reported: the category may be stated there and not in the
        columns tested."""
        aliases = {t.alias_or_name: t.name for t in stmt.find_all(exp.Table) if t.name}
        tests: Dict[Tuple[str, str], List[str]] = {}
        for where in stmt.find_all(exp.Where):
            for node in where.find_all(exp.Like, exp.ILike):
                anc, negated = node.parent, bool(node.args.get('negate'))
                while anc is not None and anc is not where:
                    if isinstance(anc, exp.Not): negated = True; break
                    anc = anc.parent
                lit = node.expression
                if negated or not (isinstance(lit, exp.Literal) and lit.is_string): continue
                m = re.fullmatch(r'%([A-Za-z][A-Za-z ]{3,30})%', str(lit.this))
                cols = list(node.this.find_all(exp.Column))
                if not m or len({(x.table, x.name) for x in cols}) != 1: continue
                t = self._table_of(cols[0], aliases, alias)
                real_t, real_c = self._real(t, cols[0].name) if t else (None, None)
                if real_t and real_c: tests.setdefault((real_t, m.group(1).strip().lower()), []).append(real_c)
        out = []
        done_tables = set()
        for (real_t, kw), tested in list(tests.items())[:3]:
            if real_t in done_tables: continue
            t_alias, t_cols = self.ex.catalog.tables[real_t.lower()]
            # the keyword is tested on free text (a description), not on a name, a code or an id
            if not any(self._prose(t_alias, real_t, c) for c in dict.fromkeys(tested)): continue
            n_rows = self.ex.scalar(t_alias, f'SELECT COUNT(*) FROM "{real_t}"') or 0
            keys = [c for c in t_cols if _KEYISH.search(c) and len(self.ex.values(t_alias, real_t, f'"{c}"')) >= 0.95 * n_rows]
            q = lambda col: f"LOWER(CAST(\"{col}\" AS TEXT)) LIKE '%{kw}%'"
            for key in keys:
                links = [(low, a, cols) for low, (a, cols) in self.ex.catalog.tables.items()
                         if low != real_t.lower() and any(c.lower() == key.lower() for c in cols)]
                if not links: continue
                own = set(self.ex.values(t_alias, real_t, f'"{key}"', ' OR '.join(q(c) for c in dict.fromkeys(tested))))
                every = set(self.ex.values(t_alias, real_t, f'"{key}"'))
                for low, a, cols in links[:3]:
                    u = self.ex.catalog.real[low]; ukey = next(c for c in cols if c.lower() == key.lower())
                    texts = [c for c in self._texty(a, u, [c for c in cols if c != ukey]) if c.lower() not in {x.lower() for x in tested}
                             and self._prose(a, u, c)]                       # free text (reviews, notes), not names or labels
                    if not texts: continue
                    hits, said = set(), []
                    for c in texts[:6]:                                 # only the columns that mention the keyword are named
                        h = set(self.ex.values(a, u, f'"{ukey}"', q(c)))
                        if h: hits |= h; said.append(c)
                    self.ran['keyword_scope'] += 1
                    extra = sorted((hits & every) - own, key=str)
                    # an entity counts when its linked text is about the keyword, not when one row happens to name it:
                    # a share of its linked rows (reviews that say 'great massage' vs one review that says 'Los Angeles')
                    if extra:
                        cond = ' OR '.join(q(c) for c in said)
                        lits = ', '.join("'" + str(k).replace("'", "''") + "'" for k in extra[:500])
                        try:
                            rows = self.ex.run(a, f'SELECT CAST("{ukey}" AS TEXT), COUNT(*), SUM(CASE WHEN {cond} THEN 1 ELSE 0 END) '
                                                  f'FROM "{u}" WHERE CAST("{ukey}" AS TEXT) IN ({lits}) GROUP BY 1', 600)
                            share = {str(k): (h or 0) / max(n, 1) for k, n, h in rows}
                        except ProbeSkip: share = {}
                        extra = [k for k in extra if share.get(str(k), 0) >= KEYWORD_SHARE]
                    if not extra: continue
                    name = next((c for c in t_cols if re.search(r'(?i)name|title', c) and c != key), None)
                    ex_rows = []
                    if name:
                        for k in extra[:2]:
                            lit = str(k).replace("'", "''")
                            got = list(self.ex.values(t_alias, real_t, f'"{name}"', f"CAST(\"{key}\" AS TEXT) = '{lit}'"))
                            if got: ex_rows.append(str(got[0]))
                    done_tables.add(real_t)
                    out.append({'probe': 'keyword_scope', 'table': real_t, 'keyword': kw, 'tested': sorted(set(tested)), 'kept': len(own),
                                'linked': f'{u}.{"/".join(said)}', 'key': key, 'extra': len(extra), 'examples': ex_rows or [str(x) for x in extra[:2]]})
                    break
                if out and out[-1]['table'] == real_t and out[-1]['keyword'] == kw: break
        return out

    def _prose(self, alias: str, table: str, col: str) -> bool:
        """The column holds free text: most sampled values have several words and the median is at least 30 characters."""
        k = ('prose', alias, table, col)
        if k not in self._keys:
            try: vals = [r[0] for r in self.ex.run(alias, f'SELECT "{col}" FROM {self._spread(alias, table, 200)}', 200, sampled=True) if isinstance(r[0], str)]
            except ProbeSkip: vals = []
            lens = sorted(len(v) for v in vals)
            self._keys[k] = bool(vals) and lens[len(lens) // 2] >= 30 and sum(len(v.split()) >= 4 for v in vals) >= 0.5 * len(vals)
        return self._keys[k]

    def date_column(self, alias: str, stmt, exp, op: Op, resolution: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not resolution or op.column in ('', '?'): return None
        mine = reading_for(resolution, op.column, op.detail.get('table', ''))
        if mine is None: return None
        aliases = {t.alias_or_name: t.name for t in stmt.find_all(exp.Table) if t.name}
        by = {r['column']: r for r in resolution.get('readings') or []}
        original, alts = None, []
        for other in contrasts(resolution, mine['column']):
            o = by[other['column']]
            target = next((a for a, t in aliases.items() if t.lower() == str(o.get('table', '')).lower()), None)
            if target is None: continue                                             # the other reading's table is not in the statement
            mutant = stmt.copy(); changed = 0
            for where in mutant.find_all(exp.Where):
                for c in _conjuncts(where.this, exp):
                    cols = list(c.find_all(exp.Column))
                    if not cols or {x.name.lower() for x in cols} != {op.column.lower()}: continue
                    for x in cols:
                        if (self._table_of(x, aliases, alias) or '').lower() != str(mine.get('table', '')).lower(): continue
                        x.set('this', exp.to_identifier(o['name'], quoted=True))
                        x.set('table', exp.to_identifier(target) if (x.table or len(aliases) > 1) else None); changed += 1
            if not changed: continue
            if original is None: original = self.ex.run(alias, self._sql(stmt, alias), 5000)
            swapped = self.ex.run(alias, self._sql(mutant, alias), 5000)
            self.ran['date_column'] += 1
            a, b = Counter(map(tuple, original)), Counter(map(tuple, swapped))
            shared = sum((a & b).values())
            if a != b: alts.append({'other': f"{o.get('table')}.{o.get('name')}", 'rows': len(swapped), 'shared': shared,
                                    'sample': _sample_rows(swapped)})
        if not alts: return None
        return {'probe': 'date_column', 'column': f"{mine.get('table')}.{mine.get('name')}", 'rows': len(original), 'alternatives': alts[:3],
                'base_sample': _sample_rows(original)}

    # ------------------------------------------------------------ answer-time fork: the column the answer's groups come from
    def group_columns(self, answer: str, tables: Sequence[str] = (), max_values: int = 200, question: Optional[str] = None) -> List[Dict[str, Any]]:
        """Columns whose values the answer lists as its groups (two or more labels of 4+ characters), each with a sibling
        column of the same table that refines it: most rows of a sibling value carry one value of the column, and some
        value of the column the answer names spreads over several sibling values. The answer naming none of them, and the
        question naming the sibling's words no less than the column's ('histology types': both; 'histological types':
        histological_type only, no fork)."""
        if not answer: return []
        q = self.question if question is None else question
        text = answer.lower(); out = []
        names = [t.lower() for t in tables if t.lower() in self.ex.catalog.tables] or list(self.ex.catalog.tables)
        for low in dict.fromkeys(names):
            alias, cols = self.ex.catalog.tables[low]
            if self.ex.ds.kind(alias) == 'mongo': continue
            real = self.ex.catalog.real[low]
            for x in cols:
                sibs = [y for y in cols if y != x and _stem_shared(x, y)]
                if not sibs: continue
                try: xs = self.ex.run(alias, f'SELECT DISTINCT "{x}" FROM "{real}" LIMIT {max_values + 1}', max_values + 1)
                except Exception: continue
                if not 2 <= len(xs) <= max_values: continue
                labels = [str(v[0]) for v in xs if isinstance(v[0], str) and len(v[0].strip()) >= 4 and not v[0].startswith('[')
                          and re.search(r'(?<![\w/])' + re.escape(v[0].strip().lower()) + r'(?![\w/])', text)]
                if len(labels) < 2: continue
                for y in sibs:
                    if q and _named(q, x) > _named(q, y): continue          # the question names the column the answer used
                    try: pairs = self.ex.run(alias, f'SELECT "{x}", "{y}", COUNT(*) FROM "{real}" WHERE "{x}" IS NOT NULL AND "{y}" IS NOT NULL GROUP BY 1, 2', 20000)
                    except Exception: continue
                    self.ran['group_column'] += 1
                    down, up = defaultdict(Counter), defaultdict(Counter)     # over the rows of the answer's groups
                    for a, b, n in pairs:
                        if str(b).startswith('[') or str(a) not in labels: continue
                        down[str(a)][str(b)] += n; up[str(b)][str(a)] += n
                    total = sum(sum(c.values()) for c in up.values())
                    if not total or sum(c.most_common(1)[0][1] for c in up.values()) < 0.8 * total: continue    # not a refinement
                    if len(up) > max(10, 4 * len(down)): continue          # a key or a name per row, not a finer grouping
                    split = {v: [b for b, _ in down[v].most_common(5)] for v in labels if len(down.get(v, ())) > 1}
                    if not split or any(re.search(r'(?<![\w/])' + re.escape(b.lower()) + r'(?![\w/])', text) for bs in split.values() for b in bs): continue
                    out.append({'probe': 'group_column', 'column': f'{real}.{x}', 'other': f'{real}.{y}', 'labels': labels[:6],
                                'split': dict(list(split.items())[:4])})
        return out

    # ------------------------------------------------------------ impact: does the defect change what this step returns?
    def _repaired(self, alias: str, stmt, exp, repair) -> Optional[Any]:
        """The statement with the defect removed: the date predicate replaced by the rows whose parsed date lies in its
        window, or the join compared on canonical keys. None when the repair cannot be written for this engine."""
        import sqlglot
        fixed = stmt.copy()
        if repair[0] in ('date', 'values'):
            _, column, table, inside = repair
            if len(inside) > 6000 or any(not isinstance(v, str) for v in inside): return None
            aliases = {t.alias_or_name: t.name for t in fixed.find_all(exp.Table) if t.name}
            done = False
            for where in fixed.find_all(exp.Where):
                for c in list(_conjuncts(where.this, exp)):
                    cols = list(c.find_all(exp.Column))
                    if c.find(exp.Subquery) is not None or not cols or {x.name.lower() for x in cols} != {column.lower()}: continue
                    if {self._table_of(x, aliases, alias) for x in cols} != {table}: continue
                    new = exp.true() if done else (exp.In(this=cols[0].copy(), expressions=[exp.Literal.string(v) for v in inside]) if inside else exp.false())
                    if c is where.this: where.set('this', new)
                    else: c.replace(new)
                    done = True
            return fixed if done else None
        _, n_eq, rule = repair
        engine = self.ex.engine(alias)
        if rule.startswith('trimmed'): wrap = "LOWER(TRIM(REPLACE(CAST({} AS TEXT), '#', '')))"
        elif not rule.startswith('embedded integer'): return None      # the other rules are not written in SQL here
        elif engine == 'duckdb': wrap = "TRY_CAST(REGEXP_REPLACE(CAST({} AS TEXT), '[^0-9]', '', 'g') AS BIGINT)"
        else: wrap = "CAST(NULLIF(REGEXP_REPLACE(CAST({} AS TEXT), '[^0-9]', '', 'g'), '') AS INTEGER)"
        i = -1
        for j in fixed.find_all(exp.Join):
            on = j.args.get('on')
            for eq in (on.find_all(exp.EQ) if on is not None else []):
                i += 1
                if i != n_eq: continue
                for side in ('this', 'expression'):
                    eq.set(side, sqlglot.parse_one(wrap.format(eq.args[side].sql(dialect=engine)), read=engine))
                return fixed
        return None

    def impact(self, alias: str, stmt, exp, repair) -> Optional[Dict[str, Any]]:
        """Run the statement as written and repaired; say whether the result a reader would take from it changes.
        A ranked statement (ORDER BY) is compared on the entities at its top, any other on its full set of rows."""
        fixed = self._repaired(alias, stmt, exp, repair)
        if fixed is None: return None
        a_stmt, b_stmt = stmt, fixed
        ranked = isinstance(stmt, exp.Select) and stmt.args.get('order') is not None
        limit = None
        if isinstance(stmt, exp.Select) and stmt.args.get('limit') is not None:
            try: limit = int(stmt.args['limit'].expression.this)
            except (AttributeError, TypeError, ValueError): limit = None
            if not ranked:                                             # an unordered LIMIT keeps arbitrary rows: compare without it
                a_stmt, b_stmt = stmt.copy(), fixed.copy()
                for x in (a_stmt, b_stmt): x.set('limit', None)
        norm = lambda rows: [tuple(round(v, 6) if isinstance(v, float) else v for v in r) for r in rows]
        a, b = norm(self.ex.run(alias, self._sql(a_stmt, alias), 5000)), norm(self.ex.run(alias, self._sql(b_stmt, alias), 5000))
        self.ran['impact'] += 1
        out = {'rows': len(a), 'rows_repaired': len(b), 'ranked': ranked}
        if ranked:
            k = max(1, min(limit or 3, 5))
            names = [i for i in range(len(a[0]) if a else (len(b[0]) if b else 0)) if any(isinstance(r[i], str) for r in (a + b)[:20])]
            sig = lambda rows: [tuple(r[i] for i in names) if names else r for r in rows[:k]]
            out['changed'] = sig(a) != sig(b)
            out['top'] = ', '.join(str(x) for x in (sig(a)[0] if a else ()))[:80]; out['top_repaired'] = ', '.join(str(x) for x in (sig(b)[0] if b else ()))[:80]
        else:
            out['changed'] = Counter(a) != Counter(b)
            if out['changed'] and len(a) == len(b) and len(a) <= 50:           # same shape, other values: show one
                was, now = next(((x, y) for x, y in zip(sorted(a, key=repr), sorted(b, key=repr)) if x != y), (None, None))
                if was is not None: out['was'], out['now'] = ', '.join(map(str, was))[:80], ', '.join(map(str, now))[:80]
        return out

    # ------------------------------------------------------------ Python steps: nothing is executed
    def _owners(self, column: str, hint: List[str]) -> List[Tuple[str, str, str]]:
        """(alias, table, column) for every table that has this column, restricted to the tables the step reads when known."""
        hinted = {h.lower() for h in hint}
        out = []
        for low, (alias, cols) in self.ex.catalog.tables.items():
            real = next((c for c in cols if c.lower() == column.lower()), None)
            if real and (not hinted or low in hinted): out.append((alias, self.ex.catalog.real[low], real))
        return out

    def py_date(self, op: Op, hint: List[str], tables_for=None) -> Optional[Dict[str, Any]]:
        preds, lo, hi = op.detail.get('preds'), op.detail.get('lo'), op.detail.get('hi')
        if not preds or not (lo or hi) or op.column in ('', '?'): return None
        traced = tables_for(op.detail.get('sources')) if tables_for else []       # the tables this record variable was loaded from
        owners = self._owners(op.column, traced) if traced else []
        if len(owners) != 1: owners = self._owners(op.column, hint)
        if len(owners) != 1: raise ProbeSkip('column not located' if not owners else 'column in several tables')
        alias, table, col = owners[0]
        everything = self.ex.values(alias, table, f'"{col}"')
        raw = self._raw(alias, table, col)
        if len(raw) > 60000: raise ProbeSkip('too many distinct dates to emulate')
        pk = ('dates', alias, table, col)
        if pk not in self._keys: self._keys[pk] = dict(zip(raw, parse_dates(raw)))
        parsed = self._keys[pk]
        if sum(1 for d in parsed.values() if d is not None) < 0.5 * max(len(raw), 1): return None
        fmts = op.detail.get('fmts') or []
        kept = set()
        for v in raw:
            k = _py_keeps(v, parsed[v], preds, fmts)
            if k is None: raise ProbeSkip('predicate not emulated')
            if k: kept.add(v)
        self.ran['py_date_parse'] += 1
        lo_d = dt.date.fromisoformat(lo) if lo else None; hi_d = dt.date.fromisoformat(hi) if hi else None
        inside = {v for v, d in parsed.items() if d is not None and (lo_d is None or d >= lo_d) and (hi_d is None or d <= hi_d)}
        missed = sorted((v for v in inside if v not in kept), key=str)
        extra = sorted((v for v in kept if v not in inside and parsed.get(v) is not None), key=str)
        n_missed, n_extra = sum(everything[v] for v in missed), sum(everything[v] for v in extra)
        if not n_missed and not n_extra: self.clean.add(col.lower()); return None
        vias = {p['via'] for p in preds}
        # why rows are missed: the parser gives nothing for them (formats), or they parse and fall on the far side of a bound
        def parses(v):
            s_ = str(v)
            return all(p['via'] == 'string' or (parsed[v] is not None if p['via'] == 'robust' else bool(_ISO_DAY.match(s_)) if p['via'] == 'iso'
                                                else _strptime_any(s_, fmts)) for p in preds)
        cause = 'string' if vias == {'string'} else 'boundary' if missed and all(parses(v) for v in missed) else 'formats'
        how = 'a string comparison' if vias == {'string'} else f"strptime with {len(fmts)} format{'s' if len(fmts) != 1 else ''}" if 'strptime' in vias \
            else 'an ISO parser' if 'iso' in vias else 'parsed dates'
        found, unread = date_formats(raw)
        return {'probe': 'date_parse', 'lang': 'python', 'how': how, 'cause': cause, 'table': table, 'column': col, 'window': [lo, hi], 'formats_found': found, 'unread': unread,
                'kept': sum(everything[v] for v in kept), 'in_window': sum(everything[v] for v in inside), 'missed': n_missed, 'extra': n_extra,
                'formats': _formats(raw), 'missed_examples': [str(v) for v in missed[:2]], 'extra_examples': [str(v) for v in extra[:2]]}

    def py_join(self, op: Op, hint: List[str], tables_for=None) -> Optional[Dict[str, Any]]:
        d = op.detail
        if 'a_src' not in d: return None
        a_col, b_col = d.get('pair') or d['keys'][:2]
        ta = tables_for(d.get('a_sources')) if tables_for else []; tb = tables_for(d.get('b_sources')) if tables_for else []
        oa = (self._owners(a_col, ta) if ta else []) or self._owners(a_col, hint)
        ob = (self._owners(b_col, tb) if tb else []) or self._owners(b_col, hint)
        if a_col.lower() == b_col.lower() and len(oa) == 1 and len(ob) == 1 and oa[0][:2] != ob[0][:2]: oa = [oa[0], ob[0]]     # each side traced to its table
        if a_col.lower() == b_col.lower():                     # merge(on='id'): the two tables that carry the column
            if len(oa) != 2: raise ProbeSkip('join tables not located')
            la, lb = oa
        else:
            # 'Id' is in both tables, 'ContractID__c' in one: the side that is certain decides the other
            if len(oa) == 1 and len(ob) > 1: ob = [x for x in ob if x[:2] != oa[0][:2]]
            if len(ob) == 1 and len(oa) > 1: oa = [x for x in oa if x[:2] != ob[0][:2]]
            if len(oa) != 1 or len(ob) != 1: raise ProbeSkip('join tables not located')
            la, lb = oa[0], ob[0]
        if la[:2] == lb[:2]: return None
        tails = self.sample(la, lb)
        try:
            a_agent = self._agent_keys(*la, d['a_src'], d.get('helpers'), tails); b_agent = self._agent_keys(*lb, d['b_src'], d.get('helpers'), tails)
        except Unsupported as e: raise ProbeSkip(f'key expression not interpreted: {e}')
        self.ran['py_join_keys'] += 1; self.ran['sampled'] += bool(tails)
        lad = _key_ladder(self._canon(*la, tails), self._canon(*lb, tails), a_agent, b_agent, len(self._raw(*la, tails)))
        if not lad:
            low = _low_match(a_agent, b_agent)
            return dict(self._propose(low, la, lb, tails), probe='join_match', lang='python', left=f'{la[1]}.{la[2]}', right=f'{lb[1]}.{lb[2]}', sampled=bool(tails)) if low else None
        lad['sampled'] = bool(tails)
        return dict(lad, probe='join_keys', lang='python', left=f'{la[1]}.{la[2]}', right=f'{lb[1]}.{lb[2]}')

    def py_extract(self, op: Op, hint: List[str], tables_for=None) -> Optional[Dict[str, Any]]:
        """The agent's own pattern over every value of the column it is applied to."""
        d = op.detail
        traced = tables_for(d.get('sources')) if tables_for else []
        owners = self._owners(op.column, traced) if traced else []
        if len(owners) != 1: owners = self._owners(op.column, hint)
        if len(owners) != 1: raise ProbeSkip('column not located' if not owners else 'column in several tables')
        alias, table, col = owners[0]
        try: rx = re.compile(d['pattern'], re.I if d.get('ignore_case') else 0)
        except re.error: raise ProbeSkip('pattern does not compile')
        tails = self.sample(owners[0])
        counts = self.ex.values(alias, table, f'"{col}"', tails=tails)
        texts = [(v, n) for v, n in counts.items() if isinstance(v, str) and v.strip()][:30000]
        if not texts: return None
        find = rx.search if d.get('fn') in ('search', 'findall', 'finditer') else getattr(rx, d.get('fn') or 'search')
        anchor = _anchor(d['pattern']); low = anchor.lower()
        rows = matched = missed = cut = 0; missed_ex: List[str] = []; cut_ex: List[Tuple[str, str]] = []
        deadline = time.time() + 6
        for v, n in texts:
            if time.time() > deadline: raise ProbeSkip('pattern too slow')
            t = v[:6000]; rows += n
            m = find(t)
            if m:
                matched += n
                tr = _truncated(m, t) if anchor else None          # a quantity sits next to a word: forks, stars, bytes
                if tr:
                    cut += n
                    if len(cut_ex) < 2: cut_ex.append(tr)
            elif low and low in t.lower():
                missed += n
                if len(missed_ex) < 2:
                    i = t.lower().index(low); missed_ex.append(t[max(0, i - 30):i + len(low) + 12].strip())
        self.ran['py_extract'] += 1; self.ran['sampled'] += bool(tails)
        fix = _widen(d['pattern'], anchor, texts, re.I if d.get('ignore_case') else 0) if (cut or missed) else None
        if fix and (fix['matched'] - fix['truncated']) <= (matched - cut): fix = None     # no better than the agent's
        if matched + missed < 20: return None                                   # too few values to say anything
        if cut < 3 and missed < max(5, 0.02 * (matched + missed)): return None
        if cut < 3: cut, cut_ex = 0, []
        return {'probe': 'extract', 'lang': 'python', 'table': table, 'column': col, 'pattern': d['pattern'], 'anchor': anchor, 'rows': rows, 'fix': fix,
                'matched': matched, 'missed': missed, 'truncated': cut, 'missed_examples': missed_ex, 'truncated_examples': cut_ex, 'sampled': bool(tails)}

    def run_python(self, code: str, ops: List[Op], hint: List[str], tables_for=None) -> List[Dict[str, Any]]:
        """Probes on the Python operations of one step. `hint`: the tables whose rows the step reads, when known;
        `tables_for(sources)` maps the sources the extractor traced for one operation to tables."""
        memo = ('py', code, tuple(sorted(hint)), tuple(sorted((s, tuple(tables_for([s]))) for o in ops for k in ('sources', 'a_sources', 'b_sources')
                                                             for s in o.detail.get(k) or [])) if tables_for else ())
        if memo in self._seen: return [dict(r) for r in self._seen[memo][0]]
        out: List[Dict[str, Any]] = []
        for op in ops:
            if op.lang != 'python' or op.kind not in ('date_filter', 'join', 'extract', 'filter'): continue
            try:
                r = self.py_date(op, hint, tables_for) if op.kind == 'date_filter' else self.py_extract(op, hint, tables_for) if op.kind == 'extract' \
                    else self.py_filter(op, hint, tables_for) if op.kind == 'filter' else self.py_join(op, hint, tables_for)
                if r: out.append(r)
            except ProbeSkip as e:
                reason = 'py: ' + str(e).split(':')[0][:34]; self.skipped[reason] += 1
                self.skip_examples.setdefault(reason, f'{op.kind} {op.column} {op.detail.get("keys", "")}: {e}'[:200])
            except Exception as e: self.skipped[f'py: error {type(e).__name__}'] += 1
        self._seen[memo] = (out, set())
        return [dict(r) for r in out]

    # ------------------------------------------------------------ one step
    def run(self, sql: str, ops: List[Op], *, db: str = '', resolution: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """Every probe that applies to one SQL statement; material results only."""
        memo = (db, sql, _digest(resolution))
        if memo in self._seen:
            out, self.sound = self._seen[memo]
            return [dict(r) for r in out]
        self.sound = set()
        out = self._run(sql, ops, db, resolution); self._seen[memo] = (out, set(self.sound))
        return [dict(r) for r in out]

    def _run(self, sql: str, ops: List[Op], db: str, resolution: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
        try:
            from sqlglot import exp
            from ..methods import tables_in
            alias = self.ex.alias_for(tables_in(sql), db)
            if alias is None: raise ProbeSkip('no database for these tables')
            stmt = self._parse(sql, alias)
            if not isinstance(stmt, exp.Query): raise ProbeSkip('not a SELECT')        # only queries are ever re-run
        except ProbeSkip as e: self.skipped[str(e)[:40]] += 1; return []
        out: List[Dict[str, Any]] = []

        def attempt(fn, *args):
            try:
                r = fn(alias, stmt, exp, *args)
                if isinstance(r, list): out.extend(r)
                elif r: out.append(r)
            except ProbeSkip as e:
                reason = str(e).split(':')[0][:40]; self.skipped[reason] += 1
                self.skip_examples.setdefault(reason, f'{fn.__name__}: {e} | {sql[:110]}'[:260])
            except Exception as e: self.skipped[f'error {type(e).__name__}'] += 1          # a probe never breaks the run
        if isinstance(stmt, exp.Select): attempt(self.limit)
        attempt(self.join_keys)
        attempt(self.filter_values)
        attempt(self.exclusions)
        attempt(self.keyword_scope)
        for op in ops:
            if op.kind == 'date_filter' and op.lang == 'sql':
                attempt(self.date_parse, op)
                if resolution and resolution.get('status') == 'live fork': attempt(self.date_column, op, resolution)
        kept = []
        for r in out:                     # a defect counts when repairing it changes what the statement returns
            repair = r.pop('_repair', None)
            if repair is not None and self.measure_impact:
                try: r['impact'] = self.impact(alias, stmt, exp, repair)
                except ProbeSkip as e: self.skipped['impact: ' + str(e).split(':')[0][:30]] += 1; r['impact'] = None
                except Exception as e: self.skipped[f'impact: error {type(e).__name__}'] += 1; r['impact'] = None
                if r['impact'] is not None and not r['impact']['changed']:
                    self.immaterial[r['probe']] += 1; self.immaterial_log.append(dict(r, sql=sql[:160])); continue
            kept.append(r)
        return kept
