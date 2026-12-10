"""Read-only access to the SQL databases of one task folder (sqlite, duckdb, postgres through the job sockets).

The hook reads the dataset's own `db_config.yaml` (`dataset_dir`, outside the agent-writable work folder); every
sqlite / duckdb path must resolve, symlinks followed, inside `<dataset_dir>/query_dataset`, otherwise the database is
refused. Postgres host, port and user come from the hook's environment (hook.py), never from work/connections.json.
MongoDB is not probed.

Every query goes through `select`: one SELECT / WITH statement whose sources are only base tables of that database
(no table functions, file paths, other catalogs or file / server functions), with a row cap and a timeout, on a
read-only connection (duckdb additionally without any external access, extension autoloading or configuration changes).
"""
from __future__ import annotations
import re, sqlite3, threading, time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

DIALECTS = {'sqlite': 'sqlite', 'duckdb': 'duckdb', 'postgres': 'postgres'}


class NotSelect(ValueError):
    """The statement is not exactly one SELECT / WITH query."""


class QueryTimeout(Exception):
    """A query ran past its timeout and was interrupted."""


_BAD_FUNC = re.compile(r'^(pg_|lo_|dblink|read_|glob$|query|sniff_|parquet_|iceberg_|delta_|http|load_extension|readfile|'
                       r'writefile|edit$|fsdir|current_setting|set_config|getenv|install|copy|system|shell|duckdb_|'
                       r'sqlite_|json_execute|import|export|attach|detach)', re.I)


def check_select(sql: str, dialect: str, tables: Optional[Iterable[str]] = None):
    """The parsed statement when `sql` is exactly one read-only query; NotSelect otherwise. With `tables`, every
    source must be a CTE or one of these base tables (no table function, file path, schema-qualified other catalog),
    and no file- or server-access function may appear anywhere."""
    import sqlglot
    from sqlglot import exp
    try:
        trees = [t for t in sqlglot.parse(sql, read=dialect) if t is not None]
    except Exception as e:
        raise NotSelect(f'unparsable: {str(e)[:100]}')
    if len(trees) != 1 or not isinstance(trees[0], exp.Query): raise NotSelect('not a single SELECT / WITH statement')
    tree = trees[0]
    bad = (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Command, exp.Merge, exp.Into, exp.Pragma,
           exp.Alter, exp.TruncateTable, exp.Copy, exp.Set, exp.Use, exp.Attach, exp.Detach, exp.Lock)
    if any(isinstance(n, bad) for n in tree.walk()): raise NotSelect('statement writes or changes state')
    if tables is None: return tree
    allowed = {t.lower() for t in tables}
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for t in tree.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier): raise NotSelect('a source is not a table')
        if t.catalog or (t.db and t.db.lower() not in ('public', 'main')): raise NotSelect('a source is in another database')
        name = t.name.lower()
        if name not in allowed and not (name in ctes and not t.db): raise NotSelect(f'unknown table {t.name[:60]!r}')
    for f in tree.find_all(exp.Func):
        name = f.name if isinstance(f, exp.Anonymous) else (f.sql_name() if hasattr(f, 'sql_name') else type(f).__name__)
        if type(f).__name__.startswith('Read') or _BAD_FUNC.match(str(name or '')): raise NotSelect(f'function {str(name)[:40]} not allowed')
    return tree


class TaskDatabases:
    def __init__(self, clients: Dict[str, Dict[str, Any]], root: Path, sockets: Optional[Path] = None,
                 pg_port: int = 5432, pg_user: str = 'dab_readonly'):
        """`root`: the folder the config's paths are relative to (the dataset dir; in tests also a work dir)."""
        self.root = Path(root); self.sockets = Path(sockets) if sockets else None
        self.pg_port, self.pg_user = int(pg_port), str(pg_user)
        self.clients: Dict[str, Dict[str, Any]] = {}
        self.skipped: Dict[str, str] = {}
        base = (self.root / 'query_dataset').resolve()
        for a, c in (clients or {}).items():
            kind = c.get('db_type') if isinstance(c, dict) else None
            if kind not in DIALECTS: self.skipped[a] = str(kind); continue
            if kind == 'postgres':
                if self.sockets is None: self.skipped[a] = 'postgres: no PGHOST'; continue
                if not isinstance(c.get('db_name'), str): self.skipped[a] = 'postgres: no db_name'; continue
            else:
                rel = c.get('db_path')
                path = (self.root / str(rel)).resolve() if isinstance(rel, str) else None
                if path is None or not path.is_relative_to(base):
                    self.skipped[a] = f'{kind}: path outside {base}'; continue
                c = {**c, 'resolved_path': str(path)}
            self.clients[a] = dict(c)
        self._cons: Dict[str, Any] = {}
        self._schemas: Optional[Dict[str, Dict[str, List[str]]]] = None
        self.errors: Dict[str, str] = {}

    @classmethod
    def from_task(cls, work: Path, sockets: Optional[Path] = None, dataset_dir: Optional[Path] = None,
                  pg_port: int = 5432, pg_user: str = 'dab_readonly') -> 'TaskDatabases':
        """The databases named by `<dataset_dir>/db_config.yaml` (the hook always passes the dataset dir: the work copy
        is agent-writable); without `dataset_dir`, `work/db_config.yaml` relative to `work` (tests, offline tools)."""
        import yaml
        root = Path(dataset_dir) if dataset_dir is not None else Path(work)
        cfg = yaml.safe_load((root / 'db_config.yaml').read_text())['db_clients']
        return cls(cfg, root, sockets, pg_port, pg_user)

    def dialect(self, alias: str) -> str: return DIALECTS[self.clients[alias]['db_type']]

    # ---------------------------------------------------------------- connections
    def _path(self, alias: str) -> Path:
        return Path(self.clients[alias]['resolved_path'])

    def _con(self, alias: str):
        if alias in self._cons: return self._cons[alias]
        kind = self.clients[alias]['db_type']
        if kind == 'sqlite':
            from .norm import key_norm
            path = self._path(alias)
            if not path.exists(): raise FileNotFoundError(str(path))
            con = sqlite3.connect(f'file:{path}?mode=ro', uri=True, check_same_thread=False)
            con.execute('PRAGMA query_only = 1')
            con.create_function('dab_key_norm', 1, lambda v: None if v is None else key_norm(v), deterministic=True)
        elif kind == 'duckdb':
            import duckdb
            con = duckdb.connect(str(self._path(alias)), read_only=True, config={
                'enable_external_access': False, 'autoload_known_extensions': False,
                'autoinstall_known_extensions': False, 'lock_configuration': True})
        else:
            import psycopg2
            con = psycopg2.connect(dbname=self.clients[alias]['db_name'], host=str(self.sockets), user=self.pg_user,
                                   port=self.pg_port, connect_timeout=5,
                                   options='-c default_transaction_read_only=on -c statement_timeout=20000')
            con.set_session(readonly=True, autocommit=True)
        self._cons[alias] = con
        return con

    def close(self) -> None:
        for con in self._cons.values():
            try: con.close()
            except Exception: pass
        self._cons = {}

    # ---------------------------------------------------------------- schemas
    def _schema(self, alias: str) -> Dict[str, List[str]]:
        kind = self.clients[alias]['db_type']
        con = self._con(alias)
        out: Dict[str, List[str]] = {}
        if kind == 'sqlite':
            names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') "
                                               "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            for n in names:
                out[n] = [r[1] for r in con.execute(f'PRAGMA table_info("{n}")')]
            return out
        q = ("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema NOT IN "
             "('information_schema', 'pg_catalog') ORDER BY table_schema, table_name, ordinal_position")
        if kind == 'duckdb': rows = con.execute(q).fetchall()
        else:
            with con.cursor() as cur:
                cur.execute(q.replace("NOT IN ('information_schema', 'pg_catalog')", "= 'public'")); rows = cur.fetchall()
        for t, c in rows: out.setdefault(t, []).append(c)
        return out

    def schemas(self) -> Dict[str, Dict[str, List[str]]]:
        """{alias: {table: [columns]}} of every reachable SQL database; an unreachable one is left out (self.errors)."""
        if self._schemas is None:
            self._schemas = {}
            for a in self.clients:
                try: self._schemas[a] = self._schema(a)
                except Exception as e: self.errors[a] = f'{type(e).__name__}: {str(e)[:200]}'
        return self._schemas

    # ---------------------------------------------------------------- queries
    def select(self, alias: str, sql: str, limit_rows: int = 10_000, timeout_s: float = 20) -> List[tuple]:
        """At most `limit_rows` rows of one SELECT / WITH statement; NotSelect for anything else, QueryTimeout when
        it runs past `timeout_s`."""
        sc = self.schemas().get(alias)
        if sc is None: raise NotSelect(f'database {alias} is not available')
        check_select(sql, self.dialect(alias), sc.keys())
        kind = self.clients[alias]['db_type']
        con = self._con(alias)
        timeout_s = max(0.01, float(timeout_s))
        if kind == 'sqlite':
            end = time.monotonic() + timeout_s
            con.set_progress_handler(lambda: 1 if time.monotonic() > end else 0, 10_000)
            try:
                return [tuple(r) for r in con.execute(sql).fetchmany(limit_rows)]
            except sqlite3.OperationalError as e:
                if 'interrupted' in str(e).lower(): raise QueryTimeout(f'{timeout_s:.1f}s')
                raise
            finally:
                con.set_progress_handler(None, 0)
        if kind == 'duckdb':
            import duckdb
            fired = []
            timer = threading.Timer(timeout_s, lambda: (fired.append(1), con.interrupt()))
            timer.start()
            try:
                return [tuple(r) for r in con.execute(sql).fetchmany(limit_rows)]
            except duckdb.Error as e:
                if fired or 'interrupt' in str(e).lower(): raise QueryTimeout(f'{timeout_s:.1f}s')
                raise
            finally:
                timer.cancel()
        import psycopg2
        with con.cursor() as cur:
            cur.execute(f'SET statement_timeout = {int(timeout_s * 1000)}')
            try:
                cur.execute(sql)
                return [tuple(r) for r in cur.fetchmany(limit_rows)]
            except psycopg2.errors.QueryCanceled:
                raise QueryTimeout(f'{timeout_s:.1f}s')
