"""dabcheck.metamorph: rewriting values into another written form the column already uses, without losing anything."""
import sqlite3
from dabcheck import metamorph as M

DATES = ['2013-07-08 21:47:00', 'August 01, 2016 at 03:44 AM', '29 May 2013, 23:01'] * 10 + ['2015-01-02 03:04:05'] * 5 + ['n/a'] * 3


def test_dates_move_to_the_next_format_of_the_column_and_keep_the_moment():
    p = M.plan_column(DATES)
    assert p.kind == 'dates' and len(p.formats) == 3
    for v in ('2013-07-08 21:47:00', 'August 01, 2016 at 03:44 AM', '29 May 2013, 23:01'):
        w = M.mutate_value(v, p)
        assert w != v and M.date_format(w)[1] == M.date_format(v)[1]         # another writing, the same moment
    assert M.mutate_value('2015-01-02 03:04:05', p) == '2015-01-02 03:04:05'  # seconds: the other formats cannot hold them
    assert M.mutate_value('n/a', p) == 'n/a' and M.mutate_value(None, p) is None and M.mutate_value(7, p) == 7


def test_a_column_with_one_format_is_left_alone():
    assert M.plan_column(['2013-07-08 21:47:00'] * 40) is None
    assert M.plan_column(['2013-07-08'] * 30 + ['2013-7-8'] * 30) is None          # '2013-7-8' is not written as any format writes it
    assert M.plan_column(['x'] * 5) is None


def test_variants_of_one_value_change_places():
    vals = ['MIT'] * 20 + ['mit'] * 6 + ['Apache-2.0'] * 20 + ['ISC'] * 10 + ['isc '] * 1
    p = M.plan_column(vals)
    assert p.kind == 'variants' and p.swap == {'MIT': 'mit', 'mit': 'MIT'}       # 'isc ' occurs once: too rare to count as a writing
    assert M.mutate_value('MIT', p) == 'mit' and M.mutate_value('Apache-2.0', p) == 'Apache-2.0'


def test_mutate_sqlite_rewrites_a_copy_only(tmp_path):
    src, dst = tmp_path / 'a.sqlite', tmp_path / 'mut' / 'a.sqlite'
    con = sqlite3.connect(src)
    con.execute('CREATE TABLE review (id INTEGER, date TEXT, stars INTEGER)')
    con.executemany('INSERT INTO review VALUES (?, ?, ?)', [(i, d, i % 5) for i, d in enumerate(DATES)])
    con.commit(); con.close()
    plans = M.plan(str(src))
    assert list(plans) == [('review', 'date')]
    changed = M.mutate(str(src), str(dst), plans)
    assert changed == {'review.date': 30}
    a = sqlite3.connect(src).execute('SELECT id, date FROM review ORDER BY id').fetchall()
    b = sqlite3.connect(dst).execute('SELECT id, date FROM review ORDER BY id').fetchall()
    assert [x[1] for x in a] == DATES                                      # the original is untouched
    moments = lambda rows: [(M.date_format(d) or (None, d))[1] for _, d in rows]
    assert moments(a) == moments(b) and sum(x != y for x, y in zip(a, b)) == 30
