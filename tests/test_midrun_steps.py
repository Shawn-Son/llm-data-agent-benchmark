"""Mid-run intent checks, Task 2: step text and operation extraction (synthetic snippets only)."""
from dabcheck.midrun.steps import Op, step_text, extract_ops


def kinds(ops): return {o.kind for o in ops}


def by_kind(ops, k): return [o for o in ops if o.kind == k]


def test_sql_date_filter():
    sql = ("SELECT o.owner, AVG(julianday(c.signed)-julianday(o.created)) FROM opp o JOIN con c ON o.id=c.opp "
           "WHERE o.created >= '2023-04-01' AND o.created < '2023-05-01' GROUP BY o.owner ORDER BY 2 LIMIT 1")
    ops = extract_ops(f'sqlite3 db.sqlite "{sql}"')
    assert {'date_filter', 'join', 'groupby', 'rank'} <= kinds(ops)
    d = by_kind(ops, 'date_filter')[0]
    assert 'created' in d.columns and '2023-04-01' in d.literals and d.field == 'event_date_field'
    assert ['>=', '2023-04-01'] in d.bounds and ['<', '2023-05-01'] in d.bounds
    assert by_kind(ops, 'rank')[0].literals == ['1'] and by_kind(ops, 'rank')[0].field == 'ranking'
    assert by_kind(ops, 'join')[0].field == 'population' and by_kind(ops, 'groupby')[0].field == 'aggregate'
    assert all(len(o.snippet) <= 400 for o in ops)


def test_sql_other_filter():
    ops = extract_ops("SELECT COUNT(*) FROM t WHERE status = 'won' AND region = 'north'")
    f = by_kind(ops, 'filter')
    assert f and f[0].field == 'filters' and 'status' in f[0].columns and not by_kind(ops, 'date_filter')


def test_sql_year_function():
    ops = extract_ops("SELECT COUNT(*) FROM t WHERE strftime('%Y', created) = '2021'")
    d = by_kind(ops, 'date_filter')
    assert d and d[0].columns == ['created'] and d[0].literals == ['2021']


def test_pandas_startswith_date():
    ops = extract_ops('df = df[df.CreatedAt.str.startswith("2023-04")]')
    d = by_kind(ops, 'date_filter')
    assert d and 'CreatedAt' in d[0].columns and '2023-04' in d[0].literals


def test_pandas_compare_to_datetime():
    ops = extract_ops("x = df[(df['ts'] >= pd.to_datetime('2022-01-01')) & (df['kind'] == 'a')]")
    d = by_kind(ops, 'date_filter')
    assert d and d[0].columns == ['ts'] and ['>=', '2022-01-01'] in d[0].bounds
    assert by_kind(ops, 'filter') and by_kind(ops, 'filter')[0].columns == ['kind']


def test_pandas_merge_groupby_nlargest():
    code = ("m = a.merge(b, on='cust_id', how='left')\n"
            "g = m.groupby('region')['amount'].sum()\n"
            "top = g.nlargest(3)\n")
    ops = extract_ops(code)
    assert {'join', 'groupby', 'rank'} <= kinds(ops)
    assert 'cust_id' in by_kind(ops, 'join')[0].columns
    assert 'region' in by_kind(ops, 'groupby')[0].columns
    assert by_kind(ops, 'rank')[0].literals == ['3']


def test_pandas_sort_head_is_rank_but_head_alone_is_not():
    assert by_kind(extract_ops("r = df.sort_values('n', ascending=False).head(2)"), 'rank')[0].literals == ['2']
    assert extract_ops('print(df.head())') == []
    assert extract_ops("g = df.groupby('k')") == []      # no aggregate


def test_pymongo_match_dates():
    ops = extract_ops('coll.find({"ts": {"$gte": "2021-01-01", "$lt": "2022-01-01"}})')
    d = by_kind(ops, 'date_filter')
    assert d and d[0].columns == ['ts'] and set(d[0].literals) == {'2021-01-01', '2022-01-01'}
    assert ['>=', '2021-01-01'] in d[0].bounds and ['<', '2022-01-01'] in d[0].bounds


def test_pymongo_aggregate_match():
    ops = extract_ops('list(db.ev.aggregate([{"$match": {"when": {"$gt": "2020-05-01"}, "kind": "x"}}]))')
    assert by_kind(ops, 'date_filter')[0].columns == ['when']


def test_heredoc_python():
    cmd = "cd /w && python3 - <<'PY'\nimport pandas as pd\ndf = pd.read_csv('x.csv')\nprint(df[df.day >= '2020-02-01'].shape)\nPY"
    d = by_kind(extract_ops(cmd), 'date_filter')
    assert d and d[0].columns == ['day']


def test_peek_is_not_an_op():
    assert extract_ops('SELECT * FROM t LIMIT 5') == []
    assert extract_ops("sqlite3 x.db 'PRAGMA table_info(t)'") == []
    assert extract_ops("SELECT column_name FROM information_schema.columns WHERE table_name = 't'") == []


def test_garbage_never_raises():
    for g in ['', 'ls -la', "python -c 'def('", 'SELECT FROM WHERE ((', '\x00', 'SELECT * FROM (((( WHERE x >= ',
              '{"$gte": ', 'df[', None]:
        assert isinstance(extract_ops(g), list)


def test_step_text_reads_executed_file(tmp_path):
    (tmp_path / 'a.py').write_text("print('hi')\n")
    t = step_text({'tool_name': 'Bash', 'tool_input': {'command': 'cd w && python3 a.py --x 1'}}, tmp_path)
    assert 'python3 a.py' in t and "print('hi')" in t
    assert step_text({'tool_name': 'Write', 'tool_input': {'file_path': 'a.py', 'content': 'x'}}, tmp_path) is None
    assert step_text({'tool_name': 'Read', 'tool_input': {}}, tmp_path) is None
    assert step_text({'tool_name': 'Bash', 'tool_input': {'command': 'python missing.py'}}, tmp_path) == 'python missing.py'


def test_step_text_replay_files_dict(tmp_path):
    files = {'/abs/work/b.py': "x = df[df.ts >= '2021-01-01']\n"}
    t = step_text({'tool_name': 'Bash', 'tool_input': {'command': 'python b.py'}}, tmp_path / 'nowhere', files=files)
    assert "df.ts >= '2021-01-01'" in t
    assert by_kind(extract_ops(t), 'date_filter')[0].columns == ['ts']


def test_op_dataclass_defaults():
    o = Op(kind='filter', field='filters', columns=['a'], literals=[], snippet='x')
    assert o.bounds == []


# ---- security: the hook runs outside the sandbox, so step_text must only read regular files inside work
SECRET = "x = df[df.ts >= '2021-01-01']  # SECRET-CONTENT\n"


def _cmd(name): return {'tool_name': 'Bash', 'tool_input': {'command': f'python3 {name}'}}


def test_step_text_refuses_absolute_path(tmp_path):
    work = tmp_path / 'work'; work.mkdir()
    outside = tmp_path / 'outside.py'; outside.write_text(SECRET)
    assert 'SECRET-CONTENT' not in step_text(_cmd(str(outside)), work)


def test_step_text_refuses_dotdot(tmp_path):
    work = tmp_path / 'work'; work.mkdir()
    (tmp_path / 'outside.py').write_text(SECRET)
    assert 'SECRET-CONTENT' not in step_text(_cmd('../outside.py'), work)
    (work / 'sub').mkdir()
    assert 'SECRET-CONTENT' not in step_text(_cmd('sub/../../outside.py'), work)


def test_step_text_refuses_symlink(tmp_path):
    work = tmp_path / 'work'; work.mkdir()
    (tmp_path / 'outside.py').write_text(SECRET)
    (work / 'link.py').symlink_to(tmp_path / 'outside.py')
    assert 'SECRET-CONTENT' not in step_text(_cmd('link.py'), work)
    (work / 'd').symlink_to(tmp_path, target_is_directory=True)        # symlinked directory component
    assert 'SECRET-CONTENT' not in step_text(_cmd('d/outside.py'), work)


def test_step_text_refuses_oversized_and_non_regular(tmp_path):
    work = tmp_path / 'work'; work.mkdir()
    (work / 'big.py').write_text('# SECRET-CONTENT\n' + 'x = 1\n' * 200_000)
    leaked = 'SECRET-CONTENT' in step_text(_cmd('big.py'), work)   # (no large-string diff on failure)
    assert not leaked
    (work / 'dir.py').mkdir()
    assert step_text(_cmd('dir.py'), work) == 'python3 dir.py'


def test_step_text_reads_nested_file_inside_work(tmp_path):
    work = tmp_path / 'work'; (work / 'sub').mkdir(parents=True)
    (work / 'sub' / 'ok.py').write_text(SECRET)
    assert 'SECRET-CONTENT' in step_text(_cmd('sub/ok.py'), work)
    assert 'SECRET-CONTENT' in step_text(_cmd(str(work / 'sub' / 'ok.py')), work)   # absolute but inside work


# ---- replay tuning 1: inline python -c, plain-Python ranking and filters, context lines
INLINE = ('cd /w; timeout 110 python3 -c "\nimport sqlite3\ncon = sqlite3.connect(\'shop.db\')\n'
          'rows = con.execute(\\"SELECT item, SUM(qty) FROM orders WHERE shipped_at >= \'2022-01-01\' GROUP BY item\\").fetchall()\n'
          'rows.sort(key=lambda r: (-r[1], r[0]))\nprint(rows[:3])\n"')


def test_inline_python_double_quoted():
    ops = extract_ops(INLINE)
    ks = kinds(ops)
    assert {'date_filter', 'groupby', 'rank'} <= ks
    r = by_kind(ops, 'rank')[0]
    assert '-r[1]' in r.snippet and 'rows[:3]' in r.snippet and r.literals == ['3']
    assert 'SELECT item' in r.context                      # context lines carry the query that produced r[1]
    assert len([o for o in ops if o.kind == 'date_filter']) == 1   # SQL not double-counted from the escaped shell text


def test_inline_python_shell_unescape():
    from dabcheck.midrun.steps import shell_c_sources
    cmd = 'python3 -u -c "x = \\"a\\\\\\"b\\"; y = \\$HOME; z = \\`q\\`" && echo done'
    assert shell_c_sources(cmd) == ['x = "a\\"b"; y = $HOME; z = `q`']
    cmd = "python3 -c 'items = [r for r in rows if r[2] > 5]'; python -c 'it'\\''s = 1'"
    assert shell_c_sources(cmd) == ['items = [r for r in rows if r[2] > 5]', "it's = 1"]
    assert shell_c_sources('python3 -c "unterminated') == ['unterminated']


def test_heredoc_dash_python():
    cmd = "python3 - <<EOF\nbest = max(totals.items(), key=lambda kv: kv[1])\nEOF"
    r = by_kind(extract_ops(cmd), 'rank')
    assert r and r[0].literals == ['1'] and 'kv[1]' in r[0].snippet


def test_plain_python_ranking_forms():
    code = ("from collections import Counter\nimport heapq\n"
            "top = sorted(totals, key=lambda t: t[1], reverse=True)[:5]\n"
            "low = min(items, key=lambda i: i.price)\n"
            "big = heapq.nlargest(2, items, key=lambda i: i.qty)\n"
            "common = Counter(names).most_common(4)\n"
            "ranked = sorted(totals, key=lambda t: t[1])\n"
            "print(ranked[:7])\n")
    ranks = by_kind(extract_ops(code), 'rank')
    lims = sorted(r.literals[0] for r in ranks if r.literals)
    assert lims == ['1', '2', '4', '5', '7'] and all(r.field == 'ranking' for r in ranks)
    assert any('t[1]' in r.snippet and 'reverse=True' in r.snippet for r in ranks)
    assert any('ranked[:7]' in r.snippet for r in ranks)
    assert extract_ops('x = sorted(names)') == []          # a plain sort is not a ranking


def test_plain_python_filters():
    code = ("keep = [r for r in rows if r[1] > r[2]]\n"
            "for name, up, down in stats:\n    if n and up > down:\n        out.append(name)\n"
            "late = [o for o in orders if o[3] >= '2022-07-01']\n")
    ops = extract_ops(code)
    f = by_kind(ops, 'filter')
    assert any(o.snippet == 'r[1] > r[2]' for o in f) and any(o.snippet == 'n and up > down' for o in f)
    d = by_kind(ops, 'date_filter')
    assert d and d[0].bounds == [['>=', '2022-07-01']] and d[0].columns == ['o[3]']
    assert extract_ops("import sys\nif len(sys.argv) > 1:\n    print(1)\n") == []   # not inside a loop


# ------------------------------------------------------------------ chained shell commands (final30 Task 6 fix)

def _filters(ops): return sorted(lit for o in ops for lit in o.literals)


def test_sql_in_chained_shell_commands():
    sel = "SELECT COUNT(*) FROM orders WHERE status = 'shipped' AND created_at >= '2022-01-01'"
    want = _filters(extract_ops(f'sqlite3 shop.db "{sel}"'))
    assert want
    for cmd in (f'sqlite3 shop.db "{sel}" && echo done',
                f'sqlite3 shop.db "{sel}" || echo failed',
                f'sqlite3 shop.db "{sel}"; echo done',
                f'cd x; psql -c "{sel}" | head',
                f'echo start && sqlite3 -header shop.db "{sel}" | sort | head -5 ; ls',
                f'cd work\nsqlite3 shop.db "{sel}" && echo ok'):
        assert _filters(extract_ops(cmd)) == want, cmd


def test_chain_split_is_quote_aware():
    from dabcheck.midrun.steps import split_shell_chain
    cmd = "sqlite3 a.db \"SELECT a FROM t WHERE b = 'x;y' AND c = 'p|q'\" && echo 'a && b' ; echo \"c || d\" | cat"
    parts = [p.strip() for p in split_shell_chain(cmd)]
    assert parts == ["sqlite3 a.db \"SELECT a FROM t WHERE b = 'x;y' AND c = 'p|q'\"", "echo 'a && b'", 'echo "c || d"', 'cat']
    assert split_shell_chain('') == [] or split_shell_chain('') == ['']


def test_two_chained_queries_both_found():
    a = "SELECT id FROM orders WHERE region = 'EU'"
    b = "SELECT id FROM orders WHERE region = 'US'"
    lits = _filters(extract_ops(f'sqlite3 s.db "{a}" && sqlite3 s.db "{b}" | wc -l'))
    assert any('EU' in str(x) for x in lits) and any('US' in str(x) for x in lits)


def test_heredoc_and_python_c_still_found_in_chains():
    py = "import pandas as pd\ndf = pd.read_csv('a.csv')\nprint(df[df['date'] >= '2021-01-01'].shape)\n"
    assert extract_ops(f"cd w && python3 - <<'PY'\n{py}PY\necho done")
    assert extract_ops('cd w; python3 -c "import sqlite3; print(sqlite3.connect(\'a.db\').execute(\'SELECT id FROM t WHERE d >= 2020\').fetchall())" | head')
