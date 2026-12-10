"""dabcheck.diffwit: lining up evidence tables of several attempts and finding the rows that separate them."""
import sqlite3
from dabcheck import diffwit as D

A = """project,forks,in_answer
mui-org/material-ui,30522,1
moment/moment,7201,1
react-native-elements/react-native-elements,4623,1
sveltejs/svelte,4091,1
tailwindcss/tailwindcss,3848,1
styled-components/styled-components,2513,0
"""
B = """ProjectName;fork_count;license;selected
MUI-org/material-ui;30,522;MIT;1
semantic-org/semantic-ui;4955;MIT;1
react-native-elements/react-native-elements;4623.0;MIT;1
sveltejs/svelte;4091;MIT;1
tailwindcss/tailwindcss;3848;MIT;1
styled-components/styled-components;2513;MIT;0
"""
C = """n_forks,name
30522,mui-org/material-ui
7201,moment/moment
4955,semantic-org/semantic-ui
4623,react-native-elements/react-native-elements
4091,sveltejs/svelte
522,tailwindcss/tailwindcss
"""


def tables(): return [D.read_table('A', A), D.read_table('B', B), D.read_table('C', C)]


def test_read_table_finds_delimiter_and_flag():
    a, b, c = tables()
    assert b.columns == ['ProjectName', 'fork_count', 'license', 'selected'] and len(b.rows) == 6
    assert a.flag == 'in_answer' and b.flag == 'selected' and c.flag is None
    assert D.read_table('X', '').rows == [] and D.read_table('X', '').note


def test_norm_numbers_and_text():
    assert D.norm('30,522') == D.norm('30522.0') == '30522'
    assert D.norm('  MUI-Org/Material-UI ') == 'mui-org/material-ui'
    assert D.norm('007') == '007'                       # a padded code stays a text


def test_columns_match_by_values_not_names():
    a, b, c = tables()
    assert D.match_columns(a, b)['project'] == 'ProjectName' and D.match_columns(a, b)['forks'] == 'fork_count'
    assert D.match_columns(a, c) == {'project': 'name', 'forks': 'n_forks'}


def test_key_is_the_name_column_and_membership_patterns():
    d = D.diff(tables())
    assert d.key is not None
    assert {n: cols for n, cols in d.key.columns.items()} == {'B': ('ProjectName',), 'A': ('project',), 'C': ('name',)}
    pat = {frozenset(p): sorted(k[0] for k in ks) for p, ks in d.patterns.items()}
    assert pat[frozenset('AC')] == ['moment/moment']
    assert pat[frozenset('BC')] == ['semantic-org/semantic-ui']
    assert pat[frozenset('AB')] == ['styled-components/styled-components']
    assert len(pat[frozenset('ABC')]) == 4 and d.witnesses == 3


def test_value_differences_on_shared_rows():
    d = D.diff(tables())
    cells = {(v['key'][0], v['column']) for v in d.value_diffs}
    assert cells == {('tailwindcss/tailwindcss', 'fork_count')}        # 3848 against 522; '30,522' = 30522 = 30522.0
    assert d.answer_sets['A'] - d.answer_sets['B'] == {('moment/moment',)}


def test_tables_without_a_common_key_are_reported_not_compared():
    x = D.read_table('A', 'city,total\nParis,10\nRome,12\n')
    y = D.read_table('B', 'month,share\n2020-01,0.4\n2020-02,0.6\n')
    d = D.diff([x, y])
    assert d.key is None and 'no column' in d.problem
    assert 'could not be lined up' in D.report(d)
    assert D.diff([x, D.read_table('B', '')]).key is None


def test_report_names_the_separating_rows_and_their_raw_records(tmp_path):
    db = tmp_path / 'p.sqlite'
    con = sqlite3.connect(db)
    con.execute('CREATE TABLE project_info (name TEXT, info TEXT)')
    con.executemany('INSERT INTO project_info VALUES (?, ?)', [
        ('moment/moment', 'The project moment/moment has a forks count of 7201.'), ('semantic-org/semantic-ui', 'It has 4955 forks.'),
        ('mui-org/material-ui', '30,522 forks'), ('sveltejs/svelte', '4091 forks'), ('tailwindcss/tailwindcss', '3848 forks')])
    con.commit(); con.close()
    d = D.diff(tables())
    text = D.report(d, databases={'project_database': str(db)}, notes={'A': 'REPRODUCED'})
    assert 'held by A, C; missing from B' in text and 'moment/moment' in text
    assert 'SAME ROW, DIFFERENT VALUE' in text and '522' in text
    assert 'RAW RECORDS' in text and 'project_database.project_info' in text and 'forks count of 7201' in text
    src = D.find_sources({'project_database': str(db)}, ['moment/moment', 'sveltejs/svelte', 'nowhere/else'])
    assert src[0]['table'] == 'project_info' and src[0]['column'] == 'name' and src[0]['hits'] == 2


def test_different_levels_of_detail_fall_back_to_pairs_then_to_distinct_values():
    samples = 'Beach Name,Year,Level\n' + ''.join(f'{b},{y},{i}\n' for i, (b, y) in enumerate([(b, y) for b in ('Wollaston', 'Tenean', 'Malibu') for y in (2012, 2013) for _ in range(3)]))
    per_beach = 'beach_name,rate_2012,rate_2013\nwollaston,0.1,0.2\ntenean,0.0,0.3\nRevere,0.2,0.1\n'
    d = D.diff([D.read_table('A', samples), D.read_table('B', per_beach)])
    assert d.key is not None and not d.key.exact and d.key.columns == {'A': ('Beach Name',), 'B': ('beach_name',)}
    pat = {frozenset(p): sorted(k[0] for k in ks) for p, ks in d.patterns.items()}
    assert pat[frozenset('A')] == ['malibu'] and pat[frozenset('B')] == ['revere'] and d.value_diffs == []
    assert 'different levels of detail' in D.report(d) and 'SEPARATING VALUES' in D.report(d)
    # three tables, two of which share a row key: compared as that pair
    a = D.read_table('A', 'state,gacc,share\nUtah,Great Basin,0.9\nUtah,Rocky Mountain,0.1\nIdaho,Great Basin,0.6\n')
    b = D.read_table('B', 'adm1,gacc_name,n\nUtah,Great Basin,20\nIdaho,Great Basin,30\nIdaho,Northern Rockies,14\n')
    c = D.read_table('C', 'county,abbr\nAda,GBCC\nBoise,GBCC\n')
    out = D.compare([a, b, c])
    assert len(out) == 1 and sorted(t.name for t in out[0].tables) == ['A', 'B'] and out[0].key.exact
    assert out[0].witnesses == 2 and 'compared in pairs' not in D.report_all(out)


def test_row_level_vote_keeps_what_most_attempts_hold():
    d = D.diff(tables())
    table, stats = D.consensus(d)
    names = [r['ProjectName'] for r in table.rows]
    assert set(n.lower() for n in names) == {'mui-org/material-ui', 'moment/moment', 'semantic-org/semantic-ui', 'react-native-elements/react-native-elements',
                                             'sveltejs/svelte', 'tailwindcss/tailwindcss', 'styled-components/styled-components'}
    assert stats == {'3': 4, '2': 3}                       # no attempt had this row set: A lacks semantic-ui, B lacks moment
    by = {r['ProjectName'].lower(): r for r in table.rows}
    assert D.number(by['tailwindcss/tailwindcss']['fork_count']) == 3848          # 3848, 3848 against 522
    assert by['moment/moment']['held_by'] == 'AC' and 'selected' not in table.columns
    assert D.read_table('X', D.to_csv(table)).columns == table.columns
    assert D.consensus(D.diff(tables()[:2])) is None       # two tables: no majority
