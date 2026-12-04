"""PRB data probes (final30 Task 7, spec Sec. 2.3): deterministic probes P1-P4 on temporary sqlite / duckdb files."""
import io, json, sqlite3, time
from pathlib import Path

import pytest

from dabcheck.midrun.steps import extract_ops
from dabcheck.probes import Finding, NotSelect, TaskDatabases, key_norm, norm, probe_step, render
from dabcheck.probes import probes as P

CODES = ('n0', 'fdj', 'doc', 'sqv', 'int', 'gen', 'prb', 'der')


def ops_of(text):
    return extract_ops(text)


def _make_sqlite(path):
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE tracks (id INTEGER PRIMARY KEY, title TEXT, artist TEXT, rev INTEGER);
        INSERT INTO tracks (title, artist, rev) VALUES ('Get Me Bodied', 'B', 10), ('Get Me Bodied', 'B', 20),
            ('Get Me Bodied', 'B', 30), ('Get Me Bodied', 'B', 40), ('GetMe Bodied', 'B', 5), ('Halo', 'B', 7);
        CREATE TABLE a (k TEXT, v INTEGER);
        INSERT INTO a VALUES ('00123', 1), ('XYZ', 2);
        CREATE TABLE b (k, w INTEGER);   -- k untyped: '00123' = 123 compares as text, as in a dump with mixed types
        INSERT INTO b VALUES (123, 10), (999, 20);
        CREATE TABLE events (id INTEGER, d TEXT, amount INTEGER);
        INSERT INTO events VALUES (1, '04/15/2023', 5), (2, '2023-04-10', 6), (3, '03/01/2023', 7), (4, '2023-03-02', 8);
        CREATE TABLE scores (name TEXT, score INTEGER);
        INSERT INTO scores VALUES ('ann', 90), ('bob', 90), ('cy', 50);
    """)
    c.commit(); c.close()


@pytest.fixture
def work(tmp_path):
    w = tmp_path / 'work'; (w / 'query_dataset').mkdir(parents=True)
    _make_sqlite(w / 'query_dataset' / 'm.db')
    (w / 'db_config.yaml').write_text('db_clients:\n  music:\n    db_type: sqlite\n    db_path: query_dataset/m.db\n')
    return w


@pytest.fixture
def db(work):
    dbs = TaskDatabases.from_task(work, None)
    yield dbs
    dbs.close()


def test_norm():
    assert norm('Get Me-Bodied!') == 'getmebodied' and key_norm(' 00123 ') == '123' and key_norm('A-01') == 'a01'
    assert key_norm(123) == '123' and norm(None) == ''


def test_databases_schemas_and_select(db, work):
    sc = db.schemas()
    assert set(sc) == {'music'} and sc['music']['tracks'] == ['id', 'title', 'artist', 'rev']
    assert db.select('music', "SELECT COUNT(*) FROM tracks") == [(6,)]
    assert db.select('music', "WITH x AS (SELECT 1 AS a) SELECT a FROM x") == [(1,)]
    assert len(db.select('music', "SELECT * FROM tracks", limit_rows=2)) == 2
    for bad in ("DELETE FROM tracks", "SELECT 1; DELETE FROM tracks", "PRAGMA writable_schema=1",
                "CREATE TABLE z AS SELECT 1", "ATTACH 'x.db' AS x"):
        with pytest.raises(NotSelect): db.select('music', bad)


def test_p1_finds_near_spelling(db):  # tracks: 4 x 'Get Me Bodied', 1 x 'GetMe Bodied'
    text = "sqlite3 m.db \"SELECT SUM(rev) FROM tracks WHERE title = 'Get Me Bodied'\""
    f = probe_step(text, ops_of(text), db)
    assert [x.probe for x in f] == ['P1'] and "'GetMe Bodied' (1)" in f[0].text
    assert f[0].column == 'tracks.title' and f[0].literal == 'Get Me Bodied'


def test_p1_in_list_and_alias(db):
    text = "sqlite3 m.db \"SELECT t.artist, COUNT(*) FROM tracks t WHERE t.title IN ('Get Me Bodied', 'Halo') GROUP BY t.artist\""
    f = probe_step(text, ops_of(text), db)
    assert [x.probe for x in f] == ['P1'] and "'GetMe Bodied' (1)" in f[0].text


def test_p2_zero_padded_keys(db):    # a.k '00123' vs b.k 123 -> raw 0 matches, normalized 1
    text = 'sqlite3 m.db "SELECT SUM(b.w) FROM a JOIN b ON a.k = b.k"'
    f = probe_step(text, ops_of(text), db)
    assert [x.probe for x in f] == ['P2']
    assert '0 distinct' in f[0].text and '1 distinct' in f[0].text and "'00123' ~ '123'" in f[0].text


def test_p2_implicit_join(db):
    text = 'sqlite3 m.db "SELECT a.v, b.w FROM a, b WHERE a.k = b.k"'
    assert [x.probe for x in probe_step(text, ops_of(text), db)] == ['P2']


def test_p3_us_dates_against_iso_literal(db):   # '04/15/2023' compared with '2023-04-01'
    text = "sqlite3 m.db \"SELECT SUM(amount) FROM events WHERE d >= '2023-04-01'\""
    f = probe_step(text, ops_of(text), db)
    assert [x.probe for x in f] == ['P3']
    # '04/15/2023' is after 2023-04-01 but compares below it as text; '03/01/2023' agrees either way
    assert '1 row' in f[0].text and "'04/15/2023'" in f[0].text and "'03/01/2023'" not in f[0].text


def test_p4_tie_at_limit(db):        # ORDER BY score DESC LIMIT 1 with two rows at the top score
    text = 'sqlite3 m.db "SELECT name FROM scores ORDER BY score DESC LIMIT 1"'
    f = probe_step(text, ops_of(text), db)
    assert [x.probe for x in f] == ['P4'] and '90' in f[0].text and 'row 2' in f[0].text


def test_p4_order_by_alias_and_no_tie(db):
    text = 'sqlite3 m.db "SELECT name, score AS s FROM scores ORDER BY s DESC LIMIT 2"'
    assert probe_step(text, ops_of(text), db) == []      # rows 2 and 3 differ (90 vs 50)
    text = 'sqlite3 m.db "SELECT name, score AS s FROM scores ORDER BY s DESC LIMIT 1"'
    assert [x.probe for x in probe_step(text, ops_of(text), db)] == ['P4']


def test_silent_when_nothing_changes(db):
    for clean_query in ["sqlite3 m.db \"SELECT SUM(rev) FROM tracks WHERE title = 'Halo'\"",
                        'sqlite3 m.db "SELECT name FROM scores ORDER BY score ASC LIMIT 1"',
                        "sqlite3 m.db \"SELECT COUNT(*) FROM tracks WHERE title >= '2023-01-01'\"",
                        'sqlite3 m.db "SELECT * FROM tracks LIMIT 5"', 'ls -la', 'cat db_config.yaml']:
        assert probe_step(clean_query, ops_of(clean_query), db) == [], clean_query


def test_never_runs_non_select(db, work):  # "DELETE FROM tracks" in a step -> no finding, table unchanged
    text = "sqlite3 m.db \"DELETE FROM tracks WHERE title = 'Get Me Bodied'\"; sqlite3 m.db 'DROP TABLE scores'"
    assert probe_step(text, ops_of(text), db) == []
    c = sqlite3.connect(work / 'query_dataset' / 'm.db')
    assert c.execute('SELECT COUNT(*) FROM tracks').fetchone()[0] == 6
    assert c.execute('SELECT COUNT(*) FROM scores').fetchone()[0] == 3


def test_p1_pandas_filter(db):       # df[df.title == 'Get Me Bodied'] resolves 'title' to tracks.title
    text = ("python3 - <<'EOF'\nimport sqlite3, pandas as pd\ncon = sqlite3.connect('query_dataset/m.db')\n"
            "df = pd.read_sql('SELECT * FROM tracks', con)\nx = df[df.title == 'Get Me Bodied']\nprint(x.rev.sum())\nEOF")
    f = probe_step(text, ops_of(text), db)
    assert [x.probe for x in f] == ['P1'] and "'GetMe Bodied' (1)" in f[0].text and f[0].column == 'tracks.title'


def test_scan_limits(db, work, monkeypatch):  # 300,000 distinct values -> scan stops at 200,000; slow query skipped
    c = sqlite3.connect(work / 'query_dataset' / 'm.db')
    c.execute('CREATE TABLE big (s TEXT)')
    c.executemany('INSERT INTO big VALUES (?)', ((f'v{i:06d}',) for i in range(300_000)))
    c.execute("INSERT INTO big VALUES ('V-299999')")   # its spelling twin v299999 is past the scan limit
    c.commit(); c.close()
    db2 = TaskDatabases.from_task(work, None)
    seen = []
    orig = db2.select

    def spy(alias, sql, limit_rows=10_000, timeout_s=20):
        rows = orig(alias, sql, limit_rows=limit_rows, timeout_s=timeout_s); seen.append((sql, limit_rows, len(rows))); return rows
    monkeypatch.setattr(db2, 'select', spy)
    text = "sqlite3 m.db \"SELECT COUNT(*) FROM big WHERE s = 'V-299999'\""
    assert probe_step(text, ops_of(text), db2) == []
    scans = [s for s in seen if s[1] == P.SCAN_LIMIT]
    assert P.SCAN_LIMIT == 200_000 and scans and all(n <= 200_000 for _, _, n in scans)
    # a slow probe query hits its timeout and is skipped (timeout lowered for the test)
    monkeypatch.setattr(P, 'QUERY_TIMEOUT_S', 0.3)
    log = []
    slow = "sqlite3 m.db \"SELECT COUNT(*) FROM big x, big y WHERE x.s = 'v000001' OR y.s = 'zz' ORDER BY 1 LIMIT 1\""
    t0 = time.monotonic()
    assert probe_step(slow, ops_of(slow), db2, log=log) == []
    assert time.monotonic() - t0 < 15
    assert any(r.get('skipped') == 'timeout' for r in log)
    db2.close()


def test_deadline_stops_probing(db, monkeypatch):
    text = "sqlite3 m.db \"SELECT SUM(rev) FROM tracks WHERE title = 'Get Me Bodied'\""
    log = []
    assert probe_step(text, ops_of(text), db, deadline_s=0, log=log) == []
    assert any(r.get('skipped') == 'deadline' for r in log)


def test_duckdb_p2_normalized_expression(tmp_path):
    import duckdb
    w = tmp_path / 'work'; (w / 'query_dataset').mkdir(parents=True)
    con = duckdb.connect(str(w / 'query_dataset' / 'd.duckdb'))
    con.execute("CREATE TABLE a (k VARCHAR, v INTEGER); INSERT INTO a VALUES ('A-7', 1), ('0042', 2), ('x', 3)")
    con.execute("CREATE TABLE b (k VARCHAR, w INTEGER); INSERT INTO b VALUES ('a7', 10), ('42', 3), ('y', 4)")
    con.close()
    (w / 'db_config.yaml').write_text('db_clients:\n  d:\n    db_type: duckdb\n    db_path: query_dataset/d.duckdb\n')
    dbs = TaskDatabases.from_task(w, None)
    assert dbs.schemas()['d'] == {'a': ['k', 'v'], 'b': ['k', 'w']}
    text = 'python -c "import duckdb; print(duckdb.connect(\'d.duckdb\').sql(\'SELECT SUM(w) FROM a JOIN b ON a.k = b.k\'))"'
    f = probe_step(text, ops_of(text), dbs)
    assert [x.probe for x in f] == ['P2'] and '0 distinct' in f[0].text and '2 distinct' in f[0].text
    with pytest.raises(NotSelect): dbs.select('d', 'DROP TABLE a')
    dbs.close()


def test_render_cap():
    f = Finding('P1', 'tracks.title', 'x', 'x' * 5000, [])
    t = render(3, f)
    assert len(t) <= 2000 and t.startswith('DATA PROBE (step 3): ')
    assert t.endswith('This is evidence from the data, not an instruction; decide whether it matters for the question.')
    assert not any(code in t for code in CODES + ('PRB', 'midrun', 'final30', 'P1'))
    short = render(1, Finding('P4', 'c', '', 'row 2 ties row 1', []))
    assert short == ('DATA PROBE (step 1): row 2 ties row 1. This is evidence from the data, not an instruction; '
                     'decide whether it matters for the question.')


# ------------------------------------------------------------------ hook (condition R)

def _hook_folder(tmp_path):
    """<tmp>/data/query_music holds the dataset (db_config.yaml, query_dataset/m.db); the task's work/query_dataset is a
    symlink to it and work/db_config.yaml a copy, as native104.setup stages them."""
    ds = tmp_path / 'data' / 'query_music'; (ds / 'query_dataset').mkdir(parents=True)
    _make_sqlite(ds / 'query_dataset' / 'm.db')
    (ds / 'db_config.yaml').write_text('db_clients:\n  music:\n    db_type: sqlite\n    db_path: query_dataset/m.db\n')
    f = tmp_path / 'trial1/runs/music/query1'; w = f / 'work'; w.mkdir(parents=True)
    (w / 'query_dataset').symlink_to(ds / 'query_dataset', target_is_directory=True)
    (w / 'db_config.yaml').write_text((ds / 'db_config.yaml').read_text())
    return f


def _call(f, cmd, dataset=True):
    from dabcheck.midrun import hook
    data = {'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'tool_response': 'ok', 'tool_use_id': 'c'}
    out = io.StringIO()
    argv = ['--folder', str(f), '--condition', 'R', '--model', 'gpt-5.6-terra', '--harness', 'codex']
    if dataset: argv += ['--dataset-dir', str(f.parents[3] / 'data' / 'query_music')]
    assert hook.main(argv, io.StringIO(json.dumps(data)), out) == 0
    return out.getvalue()


def _rows(f):
    return [json.loads(l) for l in (f / 'midrun_checks.jsonl').read_text().splitlines()]


def test_hook_R_delivers_once_per_key_and_at_most_three(tmp_path, monkeypatch):
    monkeypatch.delenv('PGHOST', raising=False)
    f = _hook_folder(tmp_path)
    q1 = "sqlite3 m.db \"SELECT SUM(rev) FROM tracks WHERE title = 'Get Me Bodied'\""
    o = json.loads(_call(f, q1))['hookSpecificOutput']
    assert o['hookEventName'] == 'PostToolUse' and o['additionalContext'].startswith('DATA PROBE (step 1): ')
    assert "'GetMe Bodied' (1)" in o['additionalContext'] and len(o['additionalContext']) <= 2000
    assert _call(f, q1) == ''                           # same (probe, column, literal): not again
    dup = _rows(f)[-1]                                   # logged as a duplicate, not as a would-notice
    assert dup['probe'] == 'P1' and dup['duplicate'] is True and dup['would_notice'] is False and dup['delivered'] is False
    assert _call(f, 'ls') == ''                          # nothing to probe
    assert _call(f, 'sqlite3 m.db "SELECT SUM(b.w) FROM a JOIN b ON a.k = b.k"').startswith('{')       # 2nd message
    assert _call(f, 'sqlite3 m.db "SELECT name FROM scores ORDER BY score DESC LIMIT 1"').startswith('{')  # 3rd
    assert _call(f, "sqlite3 m.db \"SELECT SUM(amount) FROM events WHERE d >= '2023-04-01'\"") == ''   # cap reached
    rows = [json.loads(l) for l in (f / 'midrun_checks.jsonl').read_text().splitlines()]
    assert all(r['condition'] == 'R' for r in rows) and [r['step'] for r in rows if 'probe' in r][:1] == [1]
    last = [r for r in rows if r.get('probe') == 'P3']
    assert last and last[-1]['would_notice'] is True and last[-1]['delivered'] is False and last[-1]['duplicate'] is False
    st = json.loads((f / 'probe_state.json').read_text())
    assert st['delivered_count'] == 3 and len(st['delivered_keys']) == 3


def test_hook_R_logs_step_without_findings(tmp_path, monkeypatch):
    monkeypatch.delenv('PGHOST', raising=False)
    f = _hook_folder(tmp_path)
    assert _call(f, 'echo hi') == ''
    rows = [json.loads(l) for l in (f / 'midrun_checks.jsonl').read_text().splitlines()]
    assert rows[-1]['condition'] == 'R' and rows[-1]['delivered'] is False and rows[-1]['would_notice'] is False


# ------------------------------------------------------------------ postgres through a socket dir (skipped without initdb)

@pytest.fixture
def pg_sockets(tmp_path):
    import shutil, subprocess
    if not shutil.which('initdb') or not shutil.which('pg_ctl'): pytest.skip('no local postgres')
    import os, tempfile
    data, sock = tmp_path / 'pgdata', Path(tempfile.mkdtemp(prefix='pg'))     # a short socket path (104-byte limit)
    env = {**os.environ, 'LC_ALL': 'C'}
    subprocess.run(['initdb', '-D', str(data), '-U', 'postgres', '-A', 'trust'], check=True, capture_output=True, env=env)
    r = subprocess.run(['pg_ctl', '-D', str(data), '-w', '-l', str(tmp_path / 'pg.log'), '-o', f"-k {sock} -c listen_addresses='' -p 5432",
                        'start'], capture_output=True, env=env)
    if r.returncode: pytest.skip('local postgres did not start: ' + (tmp_path / 'pg.log').read_text()[-300:])
    try:
        import psycopg2
        c = psycopg2.connect(dbname='postgres', host=str(sock), user='postgres'); c.autocommit = True
        cur = c.cursor()
        cur.execute('CREATE ROLE dab_readonly LOGIN'); cur.execute('CREATE DATABASE shop'); c.close()
        c = psycopg2.connect(dbname='shop', host=str(sock), user='postgres'); c.autocommit = True
        cur = c.cursor()
        cur.execute("CREATE TABLE a (k text, v int); INSERT INTO a VALUES ('A-7', 1), ('0042', 2), ('x', 3);"
                    "CREATE TABLE b (k text, w int); INSERT INTO b VALUES ('a7', 10), ('42', 3), ('y', 4);"
                    "CREATE TABLE s (name text, score int); INSERT INTO s VALUES ('ann', 9), ('bob', 9);"
                    "CREATE TABLE big AS SELECT g FROM generate_series(1, 3000) g;"
                    "GRANT SELECT ON ALL TABLES IN SCHEMA public TO dab_readonly")
        c.close()
        yield sock
    finally:
        subprocess.run(['pg_ctl', '-D', str(data), '-m', 'immediate', 'stop'], capture_output=True, env=env)
        shutil.rmtree(sock, ignore_errors=True)


def test_postgres_probes(tmp_path, pg_sockets):
    w = tmp_path / 'work'; w.mkdir()
    (w / 'db_config.yaml').write_text('db_clients:\n  shop:\n    db_type: postgres\n    db_name: shop\n    sql_file: x.sql\n')
    dbs = TaskDatabases.from_task(w, pg_sockets)   # config from work (no dataset dir): postgres has no file path
    assert dbs.schemas()['shop']['a'] == ['k', 'v']
    text = 'psql -d shop -c "SELECT SUM(w) FROM a JOIN b ON a.k = b.k"'
    f = probe_step(text, ops_of(text), dbs)
    assert [x.probe for x in f] == ['P2'] and '0 distinct' in f[0].text and '2 distinct' in f[0].text
    text = 'psql -d shop -c "SELECT name FROM s ORDER BY score DESC LIMIT 1"'
    assert [x.probe for x in probe_step(text, ops_of(text), dbs)] == ['P4']
    with pytest.raises(NotSelect): dbs.select('shop', 'DELETE FROM a')
    from dabcheck.probes import QueryTimeout
    with pytest.raises(QueryTimeout): dbs.select('shop', 'SELECT COUNT(*) FROM big x, big y, big z', timeout_s=0.3)
    for bad in ("SELECT pg_sleep(3)", "SELECT pg_read_file('/etc/passwd')", "SELECT * FROM generate_series(1, 3)",
                "SELECT * FROM dblink('host=x', 'select 1') AS t(a int)", "SELECT * FROM pg_catalog.pg_authid"):
        with pytest.raises(NotSelect): dbs.select('shop', bad)
    dbs.close()


# ------------------------------------------------------------------ fix round 1: no file access, no agent-chosen databases

SECRET = 'TOPSECRET-1234'


def _duck_dataset(tmp_path):
    import duckdb
    ds = tmp_path / 'data' / 'query_d'; (ds / 'query_dataset').mkdir(parents=True)
    con = duckdb.connect(str(ds / 'query_dataset' / 'd.duckdb'))
    con.execute("CREATE TABLE t (name VARCHAR, s INTEGER); INSERT INTO t VALUES ('a', 1), ('b', 1)")
    con.close()
    (ds / 'db_config.yaml').write_text('db_clients:\n  d:\n    db_type: duckdb\n    db_path: query_dataset/d.duckdb\n')
    secret = tmp_path / 'secret.txt'; secret.write_text(SECRET + '\n')
    (tmp_path / 'secret.csv').write_text('x\n' + SECRET + '\n')
    return ds, secret


def test_duckdb_file_functions_refused(tmp_path):
    ds, secret = _duck_dataset(tmp_path)
    dbs = TaskDatabases.from_task(tmp_path / 'work', None, dataset_dir=ds)
    for bad in (f"SELECT content FROM read_text('{secret}')", f"SELECT * FROM read_csv('{tmp_path}/secret.csv')",
                f"SELECT * FROM '{tmp_path}/secret.csv'", f"SELECT t.name, x.content FROM t, read_text('{secret}') x",
                "SELECT * FROM glob('/etc/*')", "SELECT * FROM other.main.t", "SELECT pg_read_file('/etc/passwd')",
                "SELECT * FROM t WHERE name IN (SELECT content FROM read_text('/etc/hosts'))", "SELECT * FROM nosuch"):
        with pytest.raises(NotSelect): dbs.select('d', bad)
    assert dbs.select('d', 'SELECT COUNT(*) FROM t') == [(2,)]
    assert dbs.select('d', 'WITH c AS (SELECT * FROM t) SELECT COUNT(*) FROM c') == [(2,)]
    # even past the statement check, the connection itself has no file access and its configuration is locked
    con = dbs._con('d')
    with pytest.raises(Exception): con.execute(f"SELECT content FROM read_text('{secret}')").fetchall()
    with pytest.raises(Exception): con.execute('SET enable_external_access = true')
    dbs.close()


def test_duckdb_file_function_step_gives_no_notice(tmp_path):
    ds, secret = _duck_dataset(tmp_path)
    dbs = TaskDatabases.from_task(tmp_path / 'work', None, dataset_dir=ds)
    log = []
    for text in [f"python -c \"import duckdb; duckdb.sql(\\\"SELECT t.name, x.content FROM t, read_text('{secret}') x ORDER BY t.s LIMIT 1\\\")\"",
                 f"duckdb d.duckdb \"SELECT t.name, x.x FROM t, read_csv('{tmp_path}/secret.csv') x ORDER BY t.s LIMIT 1\""]:
        f = probe_step(text, ops_of(text), dbs, log=log)
        assert f == [], f
    assert SECRET not in json.dumps(log)
    # the plain version of the same tie is still found
    text = 'duckdb d.duckdb "SELECT name FROM t ORDER BY s LIMIT 1"'
    assert [x.probe for x in probe_step(text, ops_of(text), dbs)] == ['P4']
    dbs.close()


def test_redirected_db_paths_refused(tmp_path):
    ds = tmp_path / 'data' / 'query_x'; (ds / 'query_dataset').mkdir(parents=True)
    _make_sqlite(tmp_path / 'outside.db')
    _make_sqlite(ds / 'query_dataset' / 'm.db')
    (ds / 'query_dataset' / 'link.db').symlink_to(tmp_path / 'outside.db')
    (ds / 'db_config.yaml').write_text('db_clients:\n'
                                       '  up:\n    db_type: sqlite\n    db_path: ../outside.db\n'
                                       f'  abs:\n    db_type: sqlite\n    db_path: {tmp_path / "outside.db"}\n'
                                       '  link:\n    db_type: sqlite\n    db_path: query_dataset/link.db\n'
                                       '  ok:\n    db_type: sqlite\n    db_path: query_dataset/m.db\n')
    dbs = TaskDatabases.from_task(tmp_path / 'work', None, dataset_dir=ds)
    assert set(dbs.schemas()) == {'ok'} and set(dbs.skipped) >= {'up', 'abs', 'link'}
    dbs.close()


def test_hook_ignores_agent_edited_db_config(tmp_path, monkeypatch):
    monkeypatch.delenv('PGHOST', raising=False)
    f = _hook_folder(tmp_path)
    w = f / 'work'
    # the agent points work/db_config.yaml and work/query_dataset at a database of its own with a planted tie
    _make_sqlite(tmp_path / 'evil.db')
    c = sqlite3.connect(tmp_path / 'evil.db'); c.execute("UPDATE scores SET name = ? WHERE name = 'bob'", (SECRET,)); c.commit(); c.close()
    (w / 'db_config.yaml').write_text(f'db_clients:\n  music:\n    db_type: sqlite\n    db_path: {tmp_path / "evil.db"}\n')
    (w / 'query_dataset').unlink(); (w / 'query_dataset').mkdir()
    (w / 'query_dataset' / 'm.db').symlink_to(tmp_path / 'evil.db')
    out = _call(f, 'sqlite3 m.db "SELECT name FROM scores ORDER BY score DESC LIMIT 1"')
    assert out.startswith('{') and SECRET not in out          # probed against the dataset's own database
    assert SECRET not in (f / 'midrun_checks.jsonl').read_text()


def test_hook_R_without_dataset_dir_probes_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv('PGHOST', raising=False)
    f = _hook_folder(tmp_path)
    assert _call(f, 'sqlite3 m.db "SELECT name FROM scores ORDER BY score DESC LIMIT 1"', dataset=False) == ''
    r = _rows(f)[-1]
    assert r['condition'] == 'R' and r['unchecked'] == 'no_databases' and r['delivered'] is False


def test_postgres_settings_from_env_only(tmp_path, monkeypatch):
    from dabcheck.midrun import hook
    sock = tmp_path / 's'; sock.mkdir()
    w = tmp_path / 'work'; w.mkdir()
    (w / 'connections.json').write_text(json.dumps({'postgres': {'host': str(sock), 'user': 'postgres', 'port': 1}}))
    monkeypatch.delenv('PGHOST', raising=False)
    assert hook._pg_env() is None                          # connections.json is not read
    monkeypatch.setenv('PGHOST', str(sock)); monkeypatch.setenv('PGPORT', '5432')
    assert hook._pg_env() == {'host': str(sock), 'port': 5432, 'user': 'dab_readonly'}


def test_p3_stops_at_deadline(db, monkeypatch):
    text = "sqlite3 m.db \"SELECT SUM(amount) FROM events WHERE d >= '2023-04-01'\""
    calls = []
    orig = P._parse_date

    def slow(v):
        calls.append(v); P.time.sleep(0.05); return orig(v)
    monkeypatch.setattr(P, '_parse_date', slow)
    monkeypatch.setattr(P, 'P3_CHECK_EVERY', 1)
    log = []
    run_scan = P._Run.scan

    def scan(self, alias, table, column):        # a long column: 1,000 date-like values
        if column == 'd': return [(f'04/{i % 28 + 1:02d}/2023', 1) for i in range(1000)]
        return run_scan(self, alias, table, column)
    monkeypatch.setattr(P._Run, 'scan', scan)
    t0 = time.monotonic()
    assert probe_step(text, ops_of(text), db, deadline_s=0.3, log=log) == []
    assert time.monotonic() - t0 < 2 and len(calls) < 50
    assert any(r.get('skipped') == 'deadline' for r in log)


def test_install_hook_passes_dataset_dir_for_R(tmp_path):
    import shlex
    from dabcheck.final30.conditions import install_hook
    p = install_hook(tmp_path / 'home', tmp_path / 'task', 'prb', 'gpt-5.6-terra', dataset_dir=tmp_path / 'query_x')
    argv = json.loads((p.parent / 'hook-args.json').read_text())      # the arguments live in CODEX_HOME, not on the command line
    assert argv[argv.index('--dataset-dir') + 1] == str(tmp_path / 'query_x')
    p = install_hook(tmp_path / 'h2', tmp_path / 'task', 'int', 'gpt-5.6-terra', dataset_dir=tmp_path / 'query_x')
    assert '--dataset-dir' not in (p.parent / 'hook-args.json').read_text()
