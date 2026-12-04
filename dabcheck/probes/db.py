"""Read-only access to the SQL databases of one task folder (sqlite, duckdb, postgres through the job sockets).

`work/db_config.yaml` (copied from the dataset) names the databases; sqlite / duckdb paths are relative to `work`
(`query_dataset/...`, a symlink to the dataset). MongoDB is not probed. Every query goes through `select`, which runs
only a single SELECT / WITH statement, with a row cap and a timeout, on a read-only connection.
"""
from __future__ import annotations
import sqlite3, threading, time
from pathlib import Path
from typing import Any, Dict, List, Optional

DIALECTS = {'sqlite': 'sqlite', 'duckdb': 'duckdb', 'postgres': 'postgres'}


class NotSelect(ValueError):
    """The statement is not exactly one SELECT / WITH query."""


class QueryTimeout(Exception):
    """A query ran past its timeout and was interrupted."""


def check_select(sql: str, dialect: str):
    """The parsed statement when `sql` is exactly one read-only query; NotSelect otherwise."""
    import sqlglot
    from sqlglot import exp
    try:
        trees = [t for t in sqlglot.parse(sql, read=dialect) if t is not None]
    except Exception as e:
        raise NotSelect(f'unparsable: {str(e)[:100]}')
    if len(trees) != 1 or not isinstance(trees[0], exp.Query): raise NotSelect('not a single SELECT / WITH statement')
    bad = (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Command, exp.Merge, exp.Into, exp.Pragma,
           exp.Alter, exp.TruncateTable, exp.Copy, exp.Set, exp.Use, exp.Attach, exp.Detach, exp.Lock)
    if any(isinstance(n, bad) for n in trees[0].walk()): raise NotSelect('statement writes or changes state')
    return trees[0]


class TaskDatabases:
    def __init__(self, clients: Dict[str, Dict[str, Any]], work: Path, sockets: Optional[Path] = None):
        self.work = Path(work); self.sockets = Path(sockets) if sockets else None
        self.clients = {a: dict(c) for a, c in clients.items() if c.get('db_type') in DIALECTS
                        and (c['db_type'] != 'postgres' or self.sockets is not None)}
        self.skipped = {a: c.get('db_type') for a, c in clients.items() if a not in self.clients}
        self._cons: Dict[str, Any] = {}
        self._schemas: Optional[Dict[str, Dict[str, List[str]]]] = None
        self.errors: Dict[str, str] = {}

    @classmethod
    def from_task(cls, work: Path, sockets: Optional[Path] = None) -> 'TaskDatabases':
        import yaml
        cfg = yaml.safe_load((Path(work) / 'db_config.yaml').read_text())['db_clients']
        return cls(cfg, Path(work), sockets)

    def dialect(self, alias: str) -> str: return DIALECTS[self.clients[alias]['db_type']]

    # ---------------------------------------------------------------- connections
    def _path(self, alias: str) -> Path:
        p = Path(self.clients[alias]['db_path'])
        return p if p.is_absolute() else self.work / p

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
            con = duckdb.connect(str(self._path(alias)), read_only=True)
        else:
            import psycopg2
            con = psycopg2.connect(dbname=self.clients[alias]['db_name'], host=str(self.sockets), user='dab_readonly',
                                   port=5432, connect_timeout=5, options='-c default_transaction_read_only=on')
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
        check_select(sql, self.dialect(alias))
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
