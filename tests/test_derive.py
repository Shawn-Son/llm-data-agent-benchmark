import sqlite3

from dabcheck import derive as dv


def test_key_canonical_pairs_keys_written_in_several_ways(tmp_path):
    cols = {'Account.Id': ['001A', '001B', '001C'], 'Case.AccountId': ['#001a', ' 001B ', '001C', '001D']}
    joins = [{'a': 'Account.Id', 'b': 'Case.AccountId', 'form_a': 'trimmed, without leading "#", lower case',
              'form_b': 'trimmed, without leading "#", lower case', 'matches': 3, 'raw_matches': 1},
             {'a': 'Account.Id', 'b': 'Other.Id', 'form_a': 'as written', 'form_b': 'as written', 'matches': 3, 'raw_matches': 3}]
    tables, lines = dv.derive_keys(joins, lambda c: cols[c], log=lambda m: None)
    assert list(tables) == ['key_canonical'] and 'Other.Id' not in '\n'.join(lines)       # only joins that gain
    dv.write(tables, '\n'.join(lines), tmp_path)
    con = sqlite3.connect(tmp_path / 'derived.sqlite')
    got = con.execute("""SELECT a.source_value, b.source_value FROM key_canonical a JOIN key_canonical b ON a.key = b.key
                         WHERE a.source_column = 'Account.Id' AND b.source_column = 'Case.AccountId' ORDER BY 1""").fetchall()
    assert got == [('001A', '#001a'), ('001B', ' 001B '), ('001C', '001C')]


def test_dates_already_written_as_iso_are_not_derived():
    assert dv._already_iso([('2021-03-04', '2021-03-04'), ('2021-03-05T10:00:00.000+0000', '2021-03-05')])
    assert not dv._already_iso([('03/04/2021', '2021-03-04'), ('2021-03-05', '2021-03-05')])


def test_table_names_are_short_and_plain():
    n = dv._name('numeric', 'books_info', 'details', 'page')
    assert n == 'numeric__books_info__details__page' and len(dv._name('x' * 50, 'y' * 50)) <= 60
