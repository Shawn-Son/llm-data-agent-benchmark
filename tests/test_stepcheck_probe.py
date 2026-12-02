"""Fork resolution against the data and counterfactual probes, on a small dataset built in a temporary directory."""
import datetime as dt
import sqlite3
import pytest
from dabcheck.dabdata import DABDataset
from dabcheck.stepcheck import Monitor, Step, normalize_card
from dabcheck.stepcheck.ops import ops_from_sql
from dabcheck.stepcheck.probe import ProbeEngine
from dabcheck.stepcheck.resolve import parse_dates, resolve_forks


@pytest.fixture(scope='module')
def ds(tmp_path_factory):
    """Two sqlite databases in DAB's layout: sales (opportunities and contracts with '#'-corrupted keys) and reviews
    (a time column that mixes three date formats)."""
    root = tmp_path_factory.mktemp('dab'); d = root / 'query_toy'; (d / 'query_dataset').mkdir(parents=True)
    (d / 'db_config.yaml').write_text('db_clients:\n  sales:\n    db_type: sqlite\n    db_path: query_dataset/sales.db\n'
                                      '  reviews:\n    db_type: sqlite\n    db_path: query_dataset/reviews.db\n')
    con = sqlite3.connect(d / 'query_dataset' / 'sales.db')
    con.execute('CREATE TABLE Opportunity (Id TEXT, OwnerId TEXT, ContractID__c TEXT, CreatedDate TEXT, Amount INTEGER)')
    con.execute('CREATE TABLE Contract (Id TEXT, CompanySignedDate TEXT, Note TEXT)')
    con.execute('CREATE TABLE Campaign (Name TEXT, StartDate TEXT)')
    opps, contracts = [], []
    for i in range(40):
        created = dt.date(2023, 4, 1) + dt.timedelta(days=i) if i < 10 else dt.date(2023, 1, 1) + dt.timedelta(days=i)   # 10 created in April
        signed = dt.date(2023, 4, 2) + dt.timedelta(days=i - 20) if 20 <= i < 28 else dt.date(2023, 7, 1) + dt.timedelta(days=i)   # 8 signed in April
        cid = f'800C{i:04d}'
        opps.append((f'006O{i:04d}', f'005U{i % 4}', ('#' + cid) if i % 4 == 0 else cid + ' ' if i % 4 == 1 else cid, created.isoformat() + 'T10:45:30.000+0000', 100 + i))
        contracts.append((cid, signed.isoformat(), 'n'))
    con.executemany('INSERT INTO Opportunity VALUES (?,?,?,?,?)', opps); con.executemany('INSERT INTO Contract VALUES (?,?,?)', contracts)
    con.executemany('INSERT INTO Campaign VALUES (?,?)', [(f'c{i}', f'2023-04-{i + 1:02d}') for i in range(12)])
    con.commit(); con.close()
    con = sqlite3.connect(d / 'query_dataset' / 'reviews.db')
    con.execute('CREATE TABLE review (review_id TEXT, time TEXT, clean_day TEXT, rating INTEGER)')
    rows = []
    for i in range(30):
        day = dt.date(2019, 1, 1) + dt.timedelta(days=12 * i)                              # 30 reviews in 2019
        text = (day.isoformat() + ' 16:53:51', day.strftime('%B %d, %Y at 08:27 PM'), day.strftime('%d %b %Y, 18:35'))[i % 3]
        rows.append((f'r{i}', text, day.isoformat(), 5))
    rows += [(f'old{i}', f'2018-0{i + 1}-15 10:00:00', f'2018-0{i + 1}-15', 3) for i in range(5)]
    con.executemany('INSERT INTO review VALUES (?,?,?,?)', rows); con.commit(); con.close()
    return DABDataset(root, 'toy')


CARD = normalize_card({'date_field': 'Opportunity.CreatedDate',
                       'date_field_alternatives': ['Contract.CompanySignedDate', 'Contract.Note', 'Campaign.StartDate', 'Nowhere.When'],
                       'window': {'start': '2023-04-01', 'end': '2023-04-30'}})
RAW_JOIN = "SELECT o.Id, o.OwnerId FROM Opportunity o JOIN Contract c ON o.ContractID__c = c.Id WHERE o.CreatedDate LIKE '2023-04%'"
CLEAN_JOIN = RAW_JOIN.replace('o.ContractID__c = c.Id', "TRIM(REPLACE(o.ContractID__c, '#', '')) = c.Id")


def test_parse_dates_as_written():
    got = parse_dates(['2023-04-25T23:45:30.000-0800', 'October 06, 2021 at 03:53 PM', '01 Sep 2019, 17:20', 1556668800, None, 'abc', '12'])
    assert got == [dt.date(2023, 4, 25), dt.date(2021, 10, 6), dt.date(2019, 9, 1), dt.date(2019, 5, 1), None, None, None]


def test_resolve_forks_keeps_only_readings_that_select_different_entities(ds):
    r = resolve_forks(CARD, ds)
    by = {x['column']: x for x in r['readings']}
    assert r['status'] == 'live fork' and r['base'] == {'table': 'Opportunity', 'key': 'Id', 'rows': 40}
    assert by['Opportunity.CreatedDate']['entities'] == 10
    assert by['Contract.CompanySignedDate']['entities'] == 8 and by['Contract.CompanySignedDate']['link'] == 'Opportunity.ContractID__c = Contract.Id'   # through '#' and spaces
    assert by['Contract.Note']['status'] == 'not a date column' and by['Campaign.StartDate']['status'] == 'no key link to the base table'
    assert by['Nowhere.When']['status'] == 'not in the data'
    assert r['live'] == ['Opportunity.CreatedDate', 'Contract.CompanySignedDate'] and r['pairs'][0]['shared'] == 0
    same = normalize_card({'date_field': 'review.time', 'date_field_alternatives': ['review.clean_day'], 'window': {'start': '2019-01-01', 'end': '2019-12-31'}})
    assert resolve_forks(same, ds)['status'] == 'readings agree'                    # two columns, one population: not a fork
    one = normalize_card({'date_field': 'review.time', 'window': {'start': '2019-01-01', 'end': '2019-12-31'}})
    assert resolve_forks(one, ds)['status'] == 'nothing to resolve'


def test_resolved_card_gives_a_fork_notice_with_counts_and_enforces_no_choice(ds):
    card = dict(CARD, resolution=resolve_forks(CARD, ds))
    w = Monitor(card).observe(Step(1, 'query_db', [('sql', RAW_JOIN)]))
    assert [(f.kind, f.key) for f in w] == [('fork', 'date_field:fork')]
    assert 'selects 10 Opportunity records' in w[0].message() and 'on Contract.CompanySignedDate it selects 8, 0 of them the same' in w[0].message()
    other = RAW_JOIN.replace("o.CreatedDate LIKE '2023-04%'", "c.CompanySignedDate LIKE '2023-04%'")
    w = Monitor(card).observe(Step(1, 'query_db', [('sql', other)]))                # the card chose CreatedDate; that choice is not enforced
    assert [(f.kind, f.key) for f in w] == [('fork', 'date_field:fork')] and 'selects 8 Opportunity records' in w[0].message()
    agree = normalize_card({'date_field': 'review.time', 'date_field_alternatives': ['review.clean_day'], 'window': {'start': '2019-01-01', 'end': '2019-12-31'}})
    agree = dict(agree, resolution=resolve_forks(agree, ds))
    assert Monitor(agree, fork_notices=True).observe(Step(1, 'query_db', [('sql', "SELECT * FROM review WHERE clean_day LIKE '2019%'")])) == []


def test_date_parse_probe_counts_rows_a_string_filter_misses(ds):
    pe = ProbeEngine(ds)
    for sql in ("SELECT review_id FROM review WHERE time LIKE '2019%'", "SELECT review_id FROM review WHERE time >= '2019-01-01' AND time < '2020-01-01'"):
        r = pe.run(sql, ops_from_sql(sql), db='reviews')
        assert len(r) == 1 and r[0]['probe'] == 'date_parse'
        assert (r[0]['kept'], r[0]['in_window'], r[0]['missed'], r[0]['extra'], r[0]['formats']) == (10, 30, 20, 0, 3)
    clean = "SELECT review_id FROM review WHERE clean_day LIKE '2019%'"
    assert pe.run(clean, ops_from_sql(clean), db='reviews') == []
    # a date literal against times of day: the last day of the period is cut
    last = "SELECT Id FROM Opportunity WHERE CreatedDate >= '2023-04-01' AND CreatedDate <= '2023-04-10'"
    r = pe.run(last, ops_from_sql(last), db='sales')
    assert [(x['probe'], x['missed']) for x in r] == [('date_parse', 1)] and r[0]['missed_examples'][0].startswith('2023-04-10T')


def test_join_keys_probe_counts_keys_lost_to_formatting(ds):
    pe = ProbeEngine(ds)
    r = [x for x in pe.run(RAW_JOIN, ops_from_sql(RAW_JOIN), db='sales') if x['probe'] == 'join_keys']
    assert len(r) == 1 and (r[0]['agent'], r[0]['canonical'], r[0]['left_keys']) == (20, 40, 40)
    assert r[0]['examples'] and r[0]['examples'][0][0].strip().lstrip('#') == r[0]['examples'][0][1]
    assert [x for x in pe.run(CLEAN_JOIN, ops_from_sql(CLEAN_JOIN), db='sales') if x['probe'] == 'join_keys'] == []      # the agent normalised: nothing lost


def test_limit_probe_is_reported_where_the_cut_result_is_used(ds):
    card = normalize_card({})
    mon = Monitor(card, probes=ProbeEngine(ds))
    cut = Step(1, 'query_db', [('sql', "SELECT Id, OwnerId, Amount FROM Opportunity WHERE Amount >= 100 LIMIT 25")], db='sales', result_key='var_a1')
    assert mon.observe(cut) == [] and mon.truncated                                  # a preview so far
    ranked = Step(2, 'query_db', [('sql', "SELECT Id FROM Opportunity ORDER BY Amount DESC LIMIT 5")], db='sales', result_key='var_a2')
    assert mon.observe(ranked) == [] and list(mon.truncated) == ['var_a1']            # ORDER BY .. LIMIT is a ranking, not a cut
    w = mon.observe(Step(3, 'execute_python', [('python', 'rows = var_a1\nprint(sum(r["Amount"] for r in rows) / len(rows))')]))
    assert [(f.kind, f.key, f.step) for f in w] == [('defect', 'limit:1', 3)] and 'cut to 25 of 40 rows' in w[0].message()
    # in a script the notice is sent when the same code computes on the cut rows; a preview alone is not a defect
    preview = 'import sqlite3\ncon = sqlite3.connect("sales.db")\nprint(con.execute("SELECT Id, Amount FROM Opportunity WHERE Amount >= 100 LIMIT 25").fetchall())'
    assert Monitor(card, probes=ProbeEngine(ds)).observe(Step(1, 'Bash', [('python', preview)])) == []
    computed = ('import sqlite3, statistics\ncon = sqlite3.connect("sales.db")\n'
                'rows = con.execute("SELECT o.Id, o.Amount FROM Opportunity o, Contract c WHERE o.Amount >= 0 LIMIT {n}").fetchall()\n'
                'print(statistics.mean(r[1] for r in rows))')
    w = Monitor(card, probes=ProbeEngine(ds)).observe(Step(1, 'Bash', [('python', computed.replace('{n}', '60'))]))
    assert [(f.kind, f.key) for f in w] == [('defect', 'limit:1')] and 'returned 60 rows because of LIMIT 60' in w[0].message()
    assert Monitor(card, probes=ProbeEngine(ds)).observe(Step(1, 'Bash', [('python', computed.replace('{n}', '20'))])) == []      # a short LIMIT is a look at the data
    assert Monitor(card, probes=ProbeEngine(ds)).observe(Step(1, 'Bash', [('sql', "SELECT Id FROM Opportunity WHERE Amount >= 100 LIMIT 25")])) == []


def test_probes_in_the_monitor_date_column_swap_and_defects(ds):
    card = dict(CARD, resolution=resolve_forks(CARD, ds))
    mon = Monitor(card, probes=ProbeEngine(ds))
    w = mon.observe(Step(1, 'query_db', [('sql', RAW_JOIN)], db='sales'))
    kinds = {(f.kind, f.key.split(':')[0]) for f in w}
    assert kinds == {('fork', 'date_field'), ('defect', 'join_keys')}
    fork = next(f for f in w if f.kind == 'fork')
    # the raw join keeps 4 of the 10 April-created opportunities; the same query on the signing date returns 4 others
    assert 'returns 4 rows' in fork.message() and 'with the period on Contract.CompanySignedDate returns 4 rows, 0 of them the same' in fork.message()
    assert mon.observe(Step(2, 'query_db', [('sql', RAW_JOIN)], db='sales')) == []     # each warning once per run
    assert {p['probe'] for p in mon.probe_log} == {'join_keys', 'date_column'}


def test_probes_never_raise(ds):
    pe = ProbeEngine(ds)
    for sql in ('SELECT * FROM nowhere WHERE x = 1', 'this is not sql', "DELETE FROM review", "SELECT * FROM review WHERE time LIKE '2019%' AND ("):
        assert pe.run(sql, ops_from_sql(sql), db='reviews') == []
    assert pe.skipped['not a SELECT'] >= 1 and sum(pe.skipped.values()) >= 2
    assert ds.query('reviews', 'SELECT COUNT(*) FROM review') == [(35,)]            # a statement that is not a query is never executed


def test_a_date_defect_stays_open_until_the_agent_parses_the_dates(ds):
    card = normalize_card({})
    bad = Step(1, 'query_db', [('sql', "SELECT review_id, time FROM review WHERE time LIKE '2019%'")], db='reviews')
    mon = Monitor(card, probes=ProbeEngine(ds))
    assert [f.key for f in mon.observe(bad)] == ['date_parse:sql:review.time'] and list(mon.open) == ['time']
    last = mon.finish(2)
    assert [f.key for f in last] == ['open:review.time'] and 'rests on the filter of step 1' in last[0].message() and 'misses 20 rows' in last[0].message()
    fixed = Monitor(card, probes=ProbeEngine(ds)); fixed.observe(bad)
    redo = 'for r in rows:\n    d = datetime.strptime(r["time"], fmt)\n    if datetime(2019, 1, 1) <= d < datetime(2020, 1, 1): keep.append(r)'
    assert fixed.observe(Step(2, 'execute_python', [('python', redo)])) == [] and not fixed.open and fixed.finish(3) == []


# ---------------------------------------------------------------- Python steps: evaluated from the code, never executed

def test_safe_evaluator_interprets_key_expressions_and_refuses_everything_else():
    from dabcheck.stepcheck.safeeval import Unsupported, compile_key
    clean = "def clean(x):\n    if x is None: return None\n    s = str(x).strip()\n    if s.startswith('#'): s = s[1:]\n    return s.strip()"
    assert [compile_key('clean(__v__)', {'clean': clean})(v) for v in ('#800A ', ' 800B', None, 12)] == ['800A', '800B', None, '12']
    assert compile_key("__v__.replace('businessref_', 'businessid_')")('businessref_9') == 'businessid_9'
    assert compile_key("__v__.astype(str).map(lambda x: x.lower())")('AbC') == 'abc' and compile_key("int(__v__[:4])")('2018-01-02') == 2018
    assert compile_key("__v__.strip()")(7) is None                                  # fails on this value, as in the agent's run
    for bad in ("__import__('os').system('x')", "open(__v__).read()", "__v__.__class__", "[c for c in __v__]", "eval(__v__)", "__v__.format(0)"):
        with pytest.raises(Unsupported): compile_key(bad)('x')


def test_python_date_filter_is_emulated_from_how_the_code_reads_the_value(ds):
    pe = ProbeEngine(ds)
    from dabcheck.stepcheck.ops import ops_from_python
    string = 'rows = [r for r in data if r["time"].startswith("2019")]'
    r = pe.run_python(string, ops_from_python(string), ['review'])
    assert len(r) == 1 and (r[0]['how'], r[0]['kept'], r[0]['in_window'], r[0]['missed']) == ('a string comparison', 10, 30, 20)
    contains = 'rows = [r for r in data if "2019" in r["time"]]'                    # a substring test reaches every format
    assert pe.run_python(contains, ops_from_python(contains), ['review']) == [] and 'time' in pe.clean
    one_format = ('from datetime import datetime\ndef parse(s):\n    try: return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")\n    except ValueError: return None\n'
                  'rows = [r for r in data if parse(r["time"]) and parse(r["time"]).year == 2019]')
    r = pe.run_python(one_format, ops_from_python(one_format), ['review'])
    assert (r[0]['how'], r[0]['missed']) == ('strptime with 1 format', 20)
    all_formats = one_format.replace('try: return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")\n    except ValueError: return None',
                                     'for f in ("%Y-%m-%d %H:%M:%S", "%B %d, %Y at %I:%M %p", "%d %b %Y, %H:%M"):\n        try: return datetime.strptime(s, f)\n'
                                     '        except ValueError: pass\n    return None')
    assert pe.run_python(all_formats, ops_from_python(all_formats), ['review']) == []
    pandas = 'df = df[pd.to_datetime(df["time"], format="mixed").dt.year == 2019]'
    assert pe.run_python(pandas, ops_from_python(pandas), ['review']) == []
    assert pe.run_python(string, ops_from_python(string), ['Opportunity']) == [] and pe.skipped['py: column not located'] == 1


def test_python_join_written_as_a_lookup_or_a_merge(ds):
    from dabcheck.stepcheck.ops import ops_from_python
    pe = ProbeEngine(ds)
    raw = 'signed = {c["Id"]: c["CompanySignedDate"] for c in contracts}\nfor o in opps:\n    d = signed.get(o["ContractID__c"])'
    r = pe.run_python(raw, ops_from_python(raw), ['Opportunity', 'Contract'])
    assert len(r) == 1 and (r[0]['probe'], r[0]['lang'], r[0]['agent'], r[0]['canonical']) == ('join_keys', 'python', 20, 40)
    cleaned = ('def clean(x):\n    return str(x).strip().lstrip("#").strip()\nsigned = {clean(c["Id"]): c for c in contracts}\n'
               'hits = [o for o in opps if clean(o["ContractID__c"]) in signed]')
    assert pe.run_python(cleaned, ops_from_python(cleaned), ['Opportunity', 'Contract']) == []           # the code's own clean() is evaluated, not run
    merge = 'm = opps.merge(contracts, left_on="ContractID__c", right_on="Id")'
    assert pe.run_python(merge, ops_from_python(merge), ['Opportunity', 'Contract'])[0]['agent'] == 20
    fixed = 'opps["ContractID__c"] = opps["ContractID__c"].str.strip().str.lstrip("#")\n' + merge
    assert pe.run_python(fixed, ops_from_python(fixed), ['Opportunity', 'Contract']) == []
    opaque = 'signed = {mystery(c["Id"]): c for c in contracts}\nhits = [o for o in opps if mystery(o["ContractID__c"]) in signed]'
    assert pe.run_python(opaque, ops_from_python(opaque), ['Opportunity', 'Contract']) == [] and pe.skipped['py: key expression not interpreted'] == 1


def test_monitor_follows_stored_results_into_python_steps(ds):
    mon = Monitor(normalize_card({}), probes=ProbeEngine(ds))
    load = Step(1, 'query_db', [('sql', 'SELECT review_id, time, rating FROM review')], db='reviews', result_key='var_r1')
    assert mon.observe(load) == [] and mon.key_tables == {'var_r1': ['review']}
    bad = Step(2, 'execute_python', [('python', 'data = var_r1\nkeep = [r for r in data if r["time"][:4] == "2019"]\nprint(len(keep))')])
    w = mon.observe(bad)
    assert [(f.kind, f.key) for f in w] == [('defect', 'date_parse:python:review.time')] and '(a string comparison in Python)' in w[0].message()
    assert list(mon.open) == ['time'] and [f.key for f in mon.finish(3)] == ['open:review.time']
    # a Python filter that still drops rows does not close an earlier defect; a sound one does
    mon = Monitor(normalize_card({}), probes=ProbeEngine(ds))
    mon.observe(Step(1, 'query_db', [('sql', "SELECT review_id, time FROM review WHERE time LIKE '2019%'")], db='reviews', result_key='var_r1'))
    mon.observe(bad)
    assert list(mon.open) == ['time'] and mon.resolved == []
    good = Step(3, 'execute_python', [('python', 'data = var_r1\nkeep = [r for r in data if "2019" in r["time"]]')])
    assert mon.observe(good) == [] and not mon.open and mon.resolved == ['time']


def test_python_date_finding_names_the_cause(ds):
    from dabcheck.stepcheck.check import probe_finding
    from dabcheck.stepcheck.ops import ops_from_python
    pe = ProbeEngine(ds)
    boundary = ('from datetime import datetime\nkeep = [o for o in opps if datetime.strptime(o["CreatedDate"][:19], "%Y-%m-%dT%H:%M:%S") >= datetime(2023, 4, 1)\n'
                '        and datetime.strptime(o["CreatedDate"][:19], "%Y-%m-%dT%H:%M:%S") <= datetime(2023, 4, 10)]')
    r = pe.run_python(boundary, ops_from_python(boundary), ['Opportunity'])
    assert (r[0]['cause'], r[0]['missed']) == ('boundary', 1)                      # the format is right; the last day is cut at midnight
    m = probe_finding(r[0]).message()
    assert 'stops at midnight' in m and 'Compare with the start of the next day' in m
    formats = 'from datetime import datetime\nkeep = [r for r in data if datetime.strptime(r["time"], "%Y-%m-%d %H:%M:%S").year == 2019]'
    r = pe.run_python(formats, ops_from_python(formats), ['review'])
    m = probe_finding(r[0]).message()
    assert r[0]['cause'] == 'formats' and r[0]['formats_found'] == ['%Y-%m-%d %H:%M:%S', '%B %d, %Y at %I:%M %p', '%d %b %Y, %H:%M']
    assert "parse with these formats: '%Y-%m-%d %H:%M:%S', '%B %d, %Y at %I:%M %p', '%d %b %Y, %H:%M'" in m and 'Parse with all of them before filtering' in m
    string = 'keep = [r for r in data if r["time"][:4] == "2019"]'
    r = pe.run_python(string, ops_from_python(string), ['review'])
    assert r[0]['cause'] == 'string' and 'Parse with these formats before filtering' in probe_finding(r[0]).message()


def test_lineage_separates_tables_that_share_a_column_name(ds):
    """Both Opportunity and Contract have 'Id'; reviews and opportunities both have a date-like text column. The record
    variable is traced to the query that loaded it."""
    from dabcheck.stepcheck.ops import ops_from_python
    mon = Monitor(normalize_card({}), probes=ProbeEngine(ds))
    mon.observe(Step(1, 'query_db', [('sql', 'SELECT Id, ContractID__c, CreatedDate FROM Opportunity')], db='sales', result_key='var_o'))
    mon.observe(Step(2, 'query_db', [('sql', 'SELECT Id, CompanySignedDate FROM Contract')], db='sales', result_key='var_c'))
    code = 'opps = var_o\ncontracts = var_c\nby_id = {c["Id"]: c for c in contracts}\nlinked = [o for o in opps if o["Id"] and o["ContractID__c"] in by_id]'
    ops = [o for o in ops_from_python(code) if o.kind == 'join']
    assert ops[0].detail['a_sources'] == ['var_c'] and ops[0].detail['b_sources'] == ['var_o']
    w = mon.observe(Step(3, 'execute_python', [('python', code)]))
    assert [(f.kind, f.key) for f in w] == [('defect', 'join_keys:contract.id:opportunity.contractid__c')]
    # the same column name on both sides of a merge, each frame loaded by its own SQL in the script
    script = ('import duckdb\ncon = duckdb.connect("x.db")\na = con.sql("select Id, OwnerId from Opportunity").df()\n'
              'b = con.sql("select Id, CompanySignedDate from Contract").df()\nm = a.merge(b, on="Id")')
    j = [o for o in ops_from_python(script) if o.kind == 'join'][0]
    assert j.detail['a_sources'] == ['table:Opportunity'] and j.detail['b_sources'] == ['table:Contract']
    pe = ProbeEngine(ds)
    r = pe.run_python(script, ops_from_python(script), [], lambda src: [s[6:] for s in src or [] if s.startswith('table:')])
    # each frame is located in its own table; the ids of two different entities share nothing, which the match-rate probe reports
    assert [(x['probe'], x['left'], x['right'], x['matched']) for x in r] == [('join_match', 'Opportunity.Id', 'Contract.Id', 0)]
    assert pe.ran['py_join_keys'] == 1 and not pe.skipped


def test_impact_keeps_only_defects_that_change_what_the_statement_returns(ds):
    from dabcheck.stepcheck.check import probe_finding
    pe = ProbeEngine(ds)
    # the date filter drops 20 of 30 reviews, and the count it feeds changes
    count = "SELECT COUNT(*) FROM review WHERE time LIKE '2019%'"
    r = pe.run(count, ops_from_sql(count), db='reviews')
    assert r[0]['impact'] == {'rows': 1, 'rows_repaired': 1, 'ranked': False, 'changed': True, 'was': '10', 'now': '30'}
    from dabcheck.stepcheck.check import probe_finding as pf
    assert 'On parsed dates your query returns 30, not 10.' in pf(r[0]).message()
    # a ranking is compared on the entities at its top; with no name column the whole top row counts, and its count changes
    top = "SELECT rating, COUNT(*) AS n FROM review WHERE time LIKE '2019%' GROUP BY rating ORDER BY n DESC LIMIT 1"
    r = pe.run(top, ops_from_sql(top), db='reviews')
    assert r[0]['impact']['ranked'] and r[0]['impact']['changed'] and pe.immaterial['date_parse'] == 0
    # a ranking whose top entity is the same under the repair is not reported: the first id is 'r0' either way
    names = "SELECT review_id FROM review WHERE time LIKE '2019%' ORDER BY review_id LIMIT 1"
    assert pe.run(names, ops_from_sql(names), db='reviews') == [] and pe.immaterial['date_parse'] == 1
    # the raw join loses 20 of 40 keys; the rows it returns change, and the warning says so
    r = [x for x in pe.run(RAW_JOIN, ops_from_sql(RAW_JOIN), db='sales') if x['probe'] == 'join_keys']
    assert r[0]['impact']['changed'] and (r[0]['impact']['rows'], r[0]['impact']['rows_repaired']) == (4, 10)
    assert 'With canonical keys your query returns 10 rows, not 4.' in probe_finding(r[0]).message()
    # the same lossy join under a filter none of the lost keys pass: nothing changes, nothing is reported
    narrow = RAW_JOIN.replace("o.CreatedDate LIKE '2023-04%'", "o.Id = '006O0002'")
    assert [x for x in pe.run(narrow, ops_from_sql(narrow), db='sales') if x['probe'] == 'join_keys'] == [] and pe.immaterial['join_keys'] == 1
    assert ProbeEngine(ds, measure_impact=False).run(narrow, ops_from_sql(narrow), db='sales')[0]['probe'] == 'join_keys'


def test_large_key_columns_are_probed_on_a_sample_both_sides_share(ds):
    from dabcheck.stepcheck.check import probe_finding
    pe = ProbeEngine(ds); pe.ex.max_values = 15                    # pretend the key columns are too large to read in full
    r = [x for x in pe.run(RAW_JOIN, ops_from_sql(RAW_JOIN), db='sales') if x['probe'] == 'join_keys']
    assert len(r) == 1 and r[0]['sampled'] and pe.ran['sampled'] == 1
    tails = pe.sample(('sales', 'Opportunity', 'ContractID__c'), ('sales', 'Contract', 'Id'))
    assert tails and all(len(t) == 2 for t in tails)
    left, right = pe._canon('sales', 'Opportunity', 'ContractID__c', tails), pe._canon('sales', 'Contract', 'Id', tails)
    base = next(iter(left))
    assert set(left[base]) == set(right[base]) and 0 < len(left[base]) < 40          # the same keys on both sides, fewer than all
    assert r[0]['canonical'] == len(left[base]) and r[0]['agent'] < r[0]['canonical'] and 'of a sample of' in probe_finding(r[0]).message()
    assert [x for x in pe.run(CLEAN_JOIN, ops_from_sql(CLEAN_JOIN), db='sales') if x['probe'] == 'join_keys'] == []


def test_a_table_that_times_out_twice_is_not_scanned_again(ds):
    pe = ProbeEngine(ds)
    pe.ex.slow['review'] = 2
    sql = "SELECT review_id FROM review WHERE time LIKE '2019%'"
    assert pe.run(sql, ops_from_sql(sql), db='reviews') == [] and pe.skipped['slow table'] >= 1
    other = "SELECT Id FROM Opportunity WHERE CreatedDate >= '2023-04-01' AND CreatedDate <= '2023-04-10'"
    assert pe.run(other, ops_from_sql(other), db='sales')                           # other tables are unaffected


def test_a_sound_sql_filter_closes_an_earlier_date_defect(ds):
    mon = Monitor(normalize_card({}), probes=ProbeEngine(ds))
    mon.observe(Step(1, 'Bash', [('sql', "SELECT COUNT(*) FROM review WHERE time LIKE '2019%'")]))
    assert list(mon.open) == ['time']
    mon.observe(Step(2, 'Bash', [('sql', "SELECT COUNT(*) FROM review WHERE time LIKE '%2019%'")]))       # every format carries the year
    assert not mon.open and mon.resolved == ['time'] and mon.finish(3) == []


# ---------------------------------------------------------------- extraction and match-rate probes

@pytest.fixture(scope='module')
def text_ds(tmp_path_factory):
    """Project descriptions with star and fork counts in several phrasings, and two key columns in different encodings."""
    root = tmp_path_factory.mktemp('dab2'); d = root / 'query_text'; (d / 'query_dataset').mkdir(parents=True)
    (d / 'db_config.yaml').write_text('db_clients:\n  projects:\n    db_type: sqlite\n    db_path: query_dataset/p.db\n')
    con = sqlite3.connect(d / 'query_dataset' / 'p.db')
    con.execute('CREATE TABLE project_info (Name TEXT, Project_Information TEXT)')
    con.execute('CREATE TABLE kev (id INTEGER, cve_id TEXT)'); con.execute('CREATE TABLE vulns (vuln_id TEXT, score REAL)')
    rows = []
    for i in range(60):
        forks = 300 + i if i % 3 else 30000 + i                      # every third project has a five-digit fork count
        text = f'The project has {forks:,} forks and {10 + i} stars.' if i % 4 else f'This repo was forked {forks:,} times; stars count of {10 + i}.'
        rows.append((f'p{i}', text))
    con.executemany('INSERT INTO project_info VALUES (?,?)', rows)
    con.executemany('INSERT INTO kev VALUES (?,?)', [(i, f'CVE-2023-{1000 + i}') for i in range(50)])
    # six ids in the same form; the rest in an encoding no trimming or digit rule recovers
    con.executemany('INSERT INTO vulns VALUES (?,?)', [((f'CVE-2023-{1000 + i}' if i < 6 else 'vuln:' + format(7919 * (i + 3), 'x')), 7.5) for i in range(50)])
    con.commit(); con.close()
    return DABDataset(root, 'text')


def test_extraction_probe_counts_missed_and_truncated_values(text_ds):
    from dabcheck.stepcheck.check import probe_finding
    from dabcheck.stepcheck.ops import ops_from_python
    pe = ProbeEngine(text_ds)
    code = ('import re\nout = {}\nfor name, info in con.execute("SELECT Name, Project_Information FROM project_info").fetchall():\n'
            '    m = re.search(r"(\\d+) forks", info)\n    if m: out[name] = int(m.group(1))')
    ops = ops_from_python(code)
    assert [(o.kind, o.column, o.detail['sources']) for o in ops if o.kind == 'extract'] == [('extract', 'Project_Information', ['table:project_info'])]
    r = pe.run_python(code, ops, [], lambda src: [s[6:] for s in src or [] if s.startswith('table:')])
    # 45 values say "N forks" (the 15 that say "forked N times" do not carry the word); 15 of the 45 have five-digit counts
    assert len(r) == 1 and (r[0]['matched'], r[0]['missed'], r[0]['truncated'], r[0]['anchor']) == (45, 0, 15, 'forks')
    m = probe_finding(r[0]).message()
    assert "In 15 the digits it captures are part of a longer number ('30,003' is read as 003)" in m
    assert r[0]['fix'] and r[0]['fix']['matched'] - r[0]['fix']['truncated'] == r[0]['fix']['of'] and 'A wider pattern' in m
    wide = code.replace('(\\d+) forks', '([\\d,]+) forks')
    assert wide != code
    r = pe.run_python(wide, ops_from_python(wide), [], lambda src: [s[6:] for s in src or [] if s.startswith('table:')])
    assert r == []                                                    # separators allowed: nothing is cut, and no row mentions "forks" unmatched
    stars = code.replace('(\\d+) forks', '(\\d+) stars')
    r = pe.run_python(stars, ops_from_python(stars), [], lambda src: [s[6:] for s in src or [] if s.startswith('table:')])
    assert (r[0]['matched'], r[0]['missed'], r[0]['truncated']) == (45, 15, 0) and "stars count of" in r[0]['missed_examples'][0]


def test_join_match_reports_keys_in_different_encodings(text_ds):
    from dabcheck.stepcheck.check import probe_finding
    from dabcheck.stepcheck.ops import ops_from_python
    pe = ProbeEngine(text_ds)
    code = ('kev = {r[1].upper() for r in con.execute("select id, cve_id from kev")}\n'
            'hits = [v for v in con.execute("select vuln_id, score from vulns").fetchall() if v[0].upper() in kev]')
    r = pe.run_python(code, ops_from_python(code), [], lambda src: [s[6:] for s in src or [] if s.startswith('table:')])
    assert len(r) == 1 and (r[0]['probe'], r[0]['matched'], r[0]['smaller_side']) == ('join_match', 6, 50)
    m = probe_finding(r[0]).message()
    assert 'finds a partner for 6 of 50 keys (12%)' in m and 'encode them differently' in m
    sql = 'SELECT k.cve_id, v.score FROM kev k JOIN vulns v ON v.vuln_id = k.cve_id'
    assert [x['probe'] for x in pe.run(sql, ops_from_sql(sql), db='projects')] == ['join_match']


def test_join_match_carries_a_rewrite_only_when_the_data_verifies_it(text_ds):
    import json as _json
    from dabcheck.llm import MockLLM
    from dabcheck.propose import propose_join
    from dabcheck.stepcheck.check import probe_finding
    sql = 'SELECT k.cve_id, v.score FROM kev k JOIN vulns v ON v.vuln_id = k.cve_id'
    plain = "def right(x):\n    return x.strip().upper()"
    good = ("def left(x):\n    m = re.fullmatch(r'vuln:([0-9a-f]+)', x.strip())\n"
            "    return 'CVE-2023-' + str(int(m.group(1), 16) // 7919 + 997) if m else x.strip().upper()")
    wrong = "def left(x):\n    return x.strip().upper()[-4:]"
    for left, accepted in ((good, True), (wrong, False)):
        pe = ProbeEngine(text_ds)
        llm = MockLLM(handler=lambda *a, left=left: _json.dumps([{"why": "hex of 7919 times the index", "left": left, "right": plain}]))
        pe.proposer = lambda p, llm=llm: propose_join(llm, p, model='mock', rounds=1)
        r = [x for x in pe.run(sql, ops_from_sql(sql), db='projects') if x['probe'] == 'join_match']
        assert len(r) == 1 and bool(r[0].get('fix')) is accepted and r[0]['proposals'] == 1
        m = probe_finding(r[0]).message()
        if accepted:
            assert r[0]['fix']['matched_after'] == 50 and 'checked on the data' in m and "def left(x)" in m
            assert 'vulns' in llm.log[0]['user'] and 'kev' in llm.log[0]['user']
        else: assert "encode them differently" in m and "def left" not in m


def test_rows_are_traced_only_through_plain_fetches():
    from dabcheck.stepcheck.ops import ops_from_python
    # a dict of parsed values is not a row sequence: d.year here is a parsed date, and no string filter must be reported
    built = ('users = {u: parse(y) for u, y in c.sql("select user_id, yelping_since from user").fetchall()}\n'
             'reg = {u for u, d in users.items() if d and d.year == 2016}')
    assert [o for o in ops_from_python(built) if o.kind == 'date_filter' and o.detail.get('preds')] == []
    plain = 'rows = c.sql("select user_id, yelping_since from user").fetchall()\nreg = {u for u, y in rows if y[:4] == "2016"}'
    o = [x for x in ops_from_python(plain) if x.kind == 'date_filter'][0]
    assert (o.column, o.detail['sources'], o.detail['preds'][0]['via']) == ('yelping_since', ['table:user'], 'string')
    reused = ('a = {r[0] for r in con.execute("select business_ref from review")}\n'
              'b = [r for r in con.execute("select business_id, name from business") if r[0] in a]')
    j = [x for x in ops_from_python(reused) if x.kind == 'join'][0]
    assert j.detail['keys'] == ['business_ref', 'business_id'] and j.detail['a_sources'] == ['table:review'] and j.detail['b_sources'] == ['table:business']


# ---------------------------------------------------------------- live delivery: the hook, called as Claude Code calls it

def _hook(event, state, ds, mode='warn'):
    import json as _json, os, subprocess, sys
    from pathlib import Path
    env = dict(os.environ, DABCHECK_STATE=str(state), DABCHECK_DAB_ROOT=str(ds.root), DABCHECK_DATASET=ds.name, DABCHECK_MODE=mode)
    hook = Path(__file__).resolve().parents[1] / 'dabcheck' / 'stepcheck' / 'hook.py'
    p = subprocess.run([sys.executable, str(hook)], input=_json.dumps(event) if not isinstance(event, str) else event,
                       capture_output=True, text=True, env=env, timeout=120)
    assert p.returncode == 0, p.stderr
    return _json.loads(p.stdout) if p.stdout.strip() else {}


def test_hook_delivers_a_warning_once_and_a_reminder_at_stop(ds, tmp_path):
    import json as _json
    state = tmp_path / 'state'
    look = {'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_input': {'command': 'ls -la'}, 'tool_response': {'stdout': 'reviews.db'}}
    assert _hook(look, state, ds) == {}
    script = ("python3 - <<'PY'\nimport sqlite3\ncon = sqlite3.connect('reviews.db')\n"
              "print(con.execute(\"SELECT COUNT(*) FROM review WHERE time LIKE '2019%'\").fetchall())\nPY")
    bad = {'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_input': {'command': script}, 'tool_response': {'stdout': '[(10,)]', 'stderr': ''}}
    reply = _hook(bad, state, ds)
    text = reply['hookSpecificOutput']['additionalContext']
    assert reply['hookSpecificOutput']['hookEventName'] == 'PostToolUse' and text.startswith('A check of your last step against the database found:')
    assert 'keeps 10 rows' in text and 'misses 20 of them' in text and 'On parsed dates your query returns 30, not 10.' in text
    assert _hook(bad, state, ds) == {}                                              # the same finding is not sent twice
    stop = {'hook_event_name': 'Stop', 'stop_hook_active': False, 'last_assistant_message': 'The answer is 10.'}
    reply = _hook(stop, state, ds)
    assert reply['decision'] == 'block' and 'Your answer rests on the filter of step 2' in reply['reason']
    assert _hook(dict(stop, stop_hook_active=True), state, ds) == {} and _hook(stop, state, ds) == {}     # no loop, no repeat
    log = [_json.loads(l) for l in (state / 'log.jsonl').read_text().splitlines()]
    assert [(x['when'], x['kind']) for x in log] == [('step', 'defect'), ('stop', 'defect')]
    assert len((state / 'steps.jsonl').read_text().splitlines()) == 3 and (state / 'probes.pkl').exists()


def test_hook_control_mode_and_errors_never_reach_the_agent(ds, tmp_path):
    script = "sqlite3 reviews.db \"SELECT COUNT(*) FROM review WHERE time LIKE '2019%'\""
    bad = {'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_input': {'command': script}, 'tool_response': '10'}
    silent = tmp_path / 'silent'
    assert _hook(bad, silent, ds, mode='silent') == {}                              # recorded, not sent
    assert 'date_parse' in (silent / 'log.jsonl').read_text()
    broken = tmp_path / 'broken'
    assert _hook('this is not json', broken, ds) == {} and (broken / 'hook_errors.log').exists()
    assert _hook({'hook_event_name': 'SessionStart'}, tmp_path / 'other', ds) == {}


# ---------------------------------------------------------------- per-category probes: filter values, key spellings, coverage

@pytest.fixture(scope='module')
def cohort_ds(tmp_path_factory):
    """Tracks with one title spelled without a space, writing credits kept in a note column and not in the role table,
    keyword ids spelled several ways on one side of a join, and two tables that cover different repositories."""
    root = tmp_path_factory.mktemp('dab3'); d = root / 'query_cohort'; (d / 'query_dataset').mkdir(parents=True)
    (d / 'db_config.yaml').write_text('db_clients:\n  media:\n    db_type: sqlite\n    db_path: query_dataset/m.db\n')
    con = sqlite3.connect(d / 'query_dataset' / 'm.db')
    con.execute('CREATE TABLE tracks (track_id INTEGER, title TEXT, genres TEXT)')
    titles = ['Get Me Bodied'] * 3 + ['GetMe Bodied'] + ['Nugget Mebodied'] + [f'Song {i}' for i in range(40)]
    con.executemany('INSERT INTO tracks VALUES (?,?,?)', [(i, t, 'Pop, R&B' if i % 2 else 'Pop') for i, t in enumerate(titles)])
    con.execute('CREATE TABLE role_type (id TEXT, role TEXT)')
    con.executemany('INSERT INTO role_type VALUES (?,?)', [(f'r{i}', r) for i, r in enumerate(['actor', 'actress', 'writer', 'director', 'producer'])])
    con.execute('CREATE TABLE credits (person TEXT, role_id TEXT, note TEXT)')
    notes = ['(head writer)', '(written by)', '(story)', '(screenplay)', None, '(producer)']
    con.executemany('INSERT INTO credits VALUES (?,?,?)', [(f'person {i}', f'r{i % 5}', notes[i % 6]) for i in range(600)])
    con.execute('CREATE TABLE keyword (id TEXT, keyword TEXT)'); con.execute('CREATE TABLE movie_keyword (movie_id INTEGER, keyword_id TEXT)')
    con.executemany('INSERT INTO keyword VALUES (?,?)', [(f'kwd..{100 + i}', f'word{i}') for i in range(80)])
    con.executemany('INSERT INTO movie_keyword VALUES (?,?)', [(m, (f'KW0000{100 + m % 80}', f'kw_{100 + m % 80}', f'{100 + m % 80}')[m % 3]) for m in range(480)])
    con.execute('CREATE TABLE files (repo TEXT, path TEXT)'); con.execute('CREATE TABLE contents (repo TEXT, body TEXT)')
    con.executemany('INSERT INTO files VALUES (?,?)', [(f'owner{i}/repo-{i}', 'README.md') for i in range(200)])
    con.executemany('INSERT INTO contents VALUES (?,?)', [(f'owner{i}/repo-{i}', 'text') for i in range(150, 230)])
    con.commit(); con.close()
    return DABDataset(root, 'cohort')


def test_filter_values_finds_the_same_text_written_differently(cohort_ds):
    from dabcheck.stepcheck.check import probe_finding
    from dabcheck.stepcheck.ops import ops_from_python
    pe = ProbeEngine(cohort_ds)
    sql = "SELECT track_id, title FROM tracks WHERE title LIKE '%get me bodied%'"
    r = [x for x in pe.run(sql, ops_from_sql(sql), db='media') if x['probe'] == 'filter_values']
    # 'GetMe Bodied' is the same title; 'Nugget Mebodied' only contains the letters (the text is bounded at both ends)
    assert len(r) == 1 and (r[0]['tests'][0]['rows'], r[0]['tests'][0]['near_rows'], r[0]['tests'][0]['near_examples']) == (3, 1, ['GetMe Bodied'])
    assert r[0]['impact'] == {'rows': 3, 'rows_repaired': 4, 'ranked': False, 'changed': True}
    m = probe_finding(r[0]).message()
    assert "LIKE '%get me bodied%' keeps 3 rows" in m
    assert "1 more row holds a value that differs from 'get me bodied' only in spacing, punctuation or case (for example 'GetMe Bodied')" in m
    # two readings: the agent decides, and is told what decides (the database description), not which one is right
    assert probe_finding(r[0]).kind == 'fork' and 'if nothing says so, keep the exact value and your filter' in m
    months = "SELECT COUNT(*) FROM tracks WHERE title LIKE '%April%'"                  # a month name is a date test, not a name to ground
    assert pe.run(months, ops_from_sql(months), db='media') == []
    assert 'your query returns 4 rows, not 3' in m
    both = "SELECT track_id FROM tracks WHERE title LIKE '%get me bodied%' OR title LIKE '%getme bodied%'"
    assert pe.run(both, ops_from_sql(both), db='media') == []                         # the other spelling is already kept by the statement
    paths = "SELECT track_id FROM tracks WHERE title LIKE '%/Song 3'"                  # a literal that starts with a delimiter is deliberate
    assert pe.run(paths, ops_from_sql(paths), db='media') == []
    exact = "SELECT COUNT(*) FROM tracks WHERE title = 'Song 3'"
    assert pe.run(exact, ops_from_sql(exact), db='media') == []                       # nothing else spells it: no finding
    lists = "SELECT COUNT(*) FROM tracks WHERE genres = 'R&B'"                         # ('R&B' folds to three characters: too short to ground)
    assert pe.run(lists, ops_from_sql(lists), db='media') == []
    code = 'hits = [t for t in con.execute("SELECT track_id, title FROM tracks").fetchall() if "get me bodied" in t[1].lower()]'
    r = pe.run_python(code, ops_from_python(code), [], lambda src: [s[6:] for s in src or [] if s.startswith('table:')])
    assert [(x['probe'], x['tests'][0]['near_rows']) for x in r] == [('filter_values', 1)]


def test_filter_values_points_to_the_column_that_holds_a_condition(cohort_ds):
    from dabcheck.stepcheck.check import probe_finding
    pe = ProbeEngine(cohort_ds)
    sql = "SELECT id FROM role_type WHERE role IN ('writer', 'head writer', 'written by', 'story', 'gaffer')"
    r = pe.run(sql, ops_from_sql(sql), db='media')
    assert len(r) == 1 and [t['literal'] for t in r[0]['tests']] == ['head writer', 'written by', 'story']      # 'writer' matches; 'gaffer' is nowhere
    assert all(t['rows'] == 0 and t['elsewhere'][0]['column'] == 'note' and t['elsewhere'][0]['rows'] == 100 for t in r[0]['tests'])
    m = probe_finding(r[0]).message()
    assert "No value of role_type.role contains 'head writer', 'written by', 'story'; credits.note does (100, 100, 100 rows)" in m
    assert 'Check whether the condition belongs on credits.note' in m


def test_join_on_postgres_key_expressions_and_ids_spelled_several_ways(cohort_ds):
    from dabcheck.stepcheck.check import probe_finding
    pe = ProbeEngine(cohort_ds)
    # regexp_replace does not exist in sqlite: the engine supplies it, so the statement runs as the agent wrote it
    sql = ("SELECT COUNT(*) FROM movie_keyword mk JOIN keyword k ON regexp_replace(k.id, '[^0-9a-z]', '', 'g') = "
           "regexp_replace(lower(mk.keyword_id), '[^0-9a-z]', '', 'g')")
    r = [x for x in pe.run(sql, ops_from_sql(sql), db='media') if x['probe'] == 'join_keys']
    # movie_keyword spells each id three ways, so the integer rule merges its keys; they all land on a keyword id, which keeps it a key rule
    assert len(r) == 1 and (r[0]['agent'], r[0]['canonical'], r[0]['rule']) == (0, 80, 'embedded integer id')
    assert r[0]['impact']['changed'] and 'With keys embedded integer id, 80 match' in probe_finding(r[0]).message()


def test_join_match_tells_coverage_from_encoding(cohort_ds):
    from dabcheck.stepcheck.check import probe_finding
    pe = ProbeEngine(cohort_ds)
    sql = 'SELECT COUNT(*) FROM files f JOIN contents c ON f.repo = c.repo'
    r = [x for x in pe.run(sql, ops_from_sql(sql), db='media') if x['probe'] == 'join_match']
    assert len(r) == 1 and (r[0]['matched'], r[0]['smaller_side'], r[0]['cause']) == (50, 80, 'coverage')
    # same key form on both sides: a gap in coverage, which is how the data is and not a defect; no warning is sent
    assert probe_finding(r[0]) is None
    assert Monitor(normalize_card({}), probes=ProbeEngine(cohort_ds)).observe(Step(1, 'query_db', [('sql', sql)], db='media')) == []


def test_hook_keeps_the_fork_resolution_of_the_card(ds, tmp_path):
    """The session reloads the card on every hook call; the resolution of its date forks must survive that, or the
    card's own choice is enforced again and an agent that tries the other reading is told to go back."""
    import json as _json
    state = tmp_path / 'state'; state.mkdir()
    card = dict(CARD, resolution=resolve_forks(CARD, ds))
    assert normalize_card(card)['resolution']['status'] == 'live fork'
    (state / 'card.json').write_text(_json.dumps(card))
    run = lambda sql: {'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_response': {'stdout': '[]'},
                       'tool_input': {'command': f"python3 - <<'PY'\nimport sqlite3\ncon = sqlite3.connect('sales.db')\nprint(con.execute(\"{sql}\").fetchall())\nPY"}}
    text = _hook(run(RAW_JOIN.replace('"', "'")), state, ds)['hookSpecificOutput']['additionalContext']
    # the fork is reported with what the agent's own query returns under the other reading (the date_column probe)
    assert 'puts the period on Opportunity.CreatedDate and returns 4 rows' in text and 'with the period on Contract.CompanySignedDate returns 4 rows, 0 of them the same' in text
    assert 'give one answer' in text
    other = RAW_JOIN.replace('"', "'").replace("o.CreatedDate LIKE '2023-04%'", "c.CompanySignedDate LIKE '2023-04%'")
    reply = _hook(run(other), state, ds)                                         # the other reading: no 'the card puts the period on ...'
    assert 'The card puts the period' not in _json.dumps(reply)


def test_answer_form_check_is_optional_and_reads_only_the_final_message(ds, tmp_path):
    from dabcheck.stepcheck.answer import answer_form_findings
    assert [f.key for f in answer_form_findings('**Answer: 1 of 3, or about 33%.**')] == ['answer:share']
    assert answer_form_findings('The proportion is 0.33 (33%).') == [] and answer_form_findings('The top agent is 005A with 12 deals.') == []
    hedge = 'It is 005A.\n\nIf "closing" means the opportunity CloseDate instead, the answer would be 005B (81 days).'
    assert answer_form_findings(hedge) == []                # a second reading in the answer is left alone (tried live, removed: see answer.py)
    state = tmp_path / 'state'
    stop = {'hook_event_name': 'Stop', 'stop_hook_active': False, 'last_assistant_message': 'About 33% of them.'}
    assert _hook(stop, state, ds) == {}                                             # off unless the harness turns it on
    import json as _json, os, subprocess, sys
    from pathlib import Path
    env = dict(os.environ, DABCHECK_STATE=str(state), DABCHECK_DAB_ROOT=str(ds.root), DABCHECK_DATASET=ds.name, DABCHECK_ANSWER_FORM='1')
    hook = Path(__file__).resolve().parents[1] / 'dabcheck' / 'stepcheck' / 'hook.py'
    p = subprocess.run([sys.executable, str(hook)], input=_json.dumps(stop), capture_output=True, text=True, env=env, timeout=120)
    reply = _json.loads(p.stdout)
    assert reply['decision'] == 'block' and 'State it as a decimal as well (0.33)' in reply['reason'] and reply['reason'].endswith('Rewrite the final answer accordingly.')


def test_a_year_filter_on_a_candidate_the_resolution_could_not_read_still_counts_as_the_period():
    """imdb: the card puts 2000-2010 on title.production_year, an integer column the resolution does not read as dates.
    The agent's BETWEEN on it is the period; without this the run was stopped before every answer."""
    card = normalize_card({'date_field': 'title.production_year', 'date_field_alternatives': ['aka_title.production_year'],
                           'window': {'start': '2000-01-01', 'end': '2010-12-31'}})
    card['resolution'] = {'status': 'one usable reading', 'window': ['2000-01-01', '2010-12-31'], 'pairs': [], 'live': [],
                          'readings': [{'column': 'title.production_year', 'table': 'title', 'name': 'production_year', 'status': 'not a date column'}]}
    mon = Monitor(card)
    assert mon.observe(Step(1, 'Bash', [('sql', 'SELECT id FROM title WHERE production_year BETWEEN 2000 AND 2010')])) == []
    assert mon.finish(2) == []
    idle = Monitor(card); idle.observe(Step(1, 'Bash', [('sql', 'SELECT id FROM title LIMIT 3')]))
    assert [f.key for f in idle.finish(2)] == ['window:absent']                       # no period anywhere: still reported


@pytest.fixture(scope='module')
def shops_ds(tmp_path_factory):
    """Businesses described in their own text and in reviews, and packages some of whose names hold a path."""
    root = tmp_path_factory.mktemp('dab3'); d = root / 'query_shops'; (d / 'query_dataset').mkdir(parents=True)
    (d / 'db_config.yaml').write_text('db_clients:\n  shops:\n    db_type: sqlite\n    db_path: query_dataset/s.db\n')
    con = sqlite3.connect(d / 'query_dataset' / 's.db')
    con.execute('CREATE TABLE business (gmap_id TEXT, name TEXT, description TEXT)')
    con.execute('CREATE TABLE review (gmap_id TEXT, rating INTEGER, text TEXT)')
    con.execute('CREATE TABLE package (Name TEXT, Stars INTEGER, Status TEXT)')
    biz = [(f'g{i}', f'Shop {i}', 'A relaxing massage and spa studio in the old town centre' if i < 5 else
            'Therapies and body treatments for tired muscles and backs' if i < 8 else 'A hardware store with tools, paint and garden supplies')
           for i in range(30)]
    con.executemany('INSERT INTO business VALUES (?,?,?)', biz)
    con.executemany('INSERT INTO review VALUES (?,?,?)', [(f'g{i}', 5, 'A great massage, very thorough and relaxing, will come back' if i < 8 else 'Good tools and friendly staff, fair prices overall') for i in range(30)])
    con.executemany('INSERT INTO package VALUES (?,?,?)', [(f'pkg{i}' if i % 5 else f'app>{i}>lib', 1000 - i, 'N/A' if i % 7 == 0 else 'ok') for i in range(40)])
    con.commit(); con.close()
    return DABDataset(root, 'shops')


def test_an_exclusion_the_question_does_not_state_is_a_fork(shops_ds):
    from dabcheck.stepcheck.check import probe_finding
    pe = ProbeEngine(shops_ds); pe.question = 'Which packages are the top 5 by stars?'
    sql = "SELECT Name, Stars FROM package WHERE Name NOT LIKE '%>%' ORDER BY Stars DESC LIMIT 5"
    r = [x for x in pe.run(sql, ops_from_sql(sql), db='shops') if x['probe'] == 'exclusion']
    assert len(r) == 1 and (r[0]['dropped'], r[0]['rows']) == (8, 40) and r[0]['examples'][0].startswith('app>')
    f = probe_finding(r[0]); assert f.kind == 'fork' and 'does not state this exclusion' in f.message()
    pe2 = ProbeEngine(shops_ds); pe2.question = "Top 5 packages by stars, excluding names that contain '>'"
    assert not [x for x in pe2.run(sql, ops_from_sql(sql), db='shops') if x['probe'] == 'exclusion']      # the question names it
    sql2 = "SELECT Name FROM package WHERE Status <> 'N/A'"                                              # a placeholder: cleaning
    assert not [x for x in ProbeEngine(shops_ds).run(sql2, ops_from_sql(sql2), db='shops') if x['probe'] == 'exclusion']


def test_a_keyword_test_on_own_text_is_compared_with_linked_text(shops_ds):
    from dabcheck.stepcheck.check import probe_finding
    pe = ProbeEngine(shops_ds)
    sql = "SELECT name FROM business WHERE description LIKE '%massage%' OR name LIKE '%massage%'"
    r = [x for x in pe.run(sql, ops_from_sql(sql), db='shops') if x['probe'] == 'keyword_scope']
    assert len(r) == 1 and (r[0]['kept'], r[0]['extra'], r[0]['linked']) == (5, 3, 'review.text')
    assert set(r[0]['examples']) <= {'Shop 5', 'Shop 6', 'Shop 7'} and 'review.text' in probe_finding(r[0]).message()


def test_group_column_fork_names_a_finer_sibling_column_the_answer_does_not_use(tmp_path):
    """The answer's groups are values of histological_type; icd_o_3_histology refines them. A sibling that does not
    refine (a grade shared by every type) and a key-like sibling are not reported."""
    d = tmp_path / 'query_bio'; (d / 'query_dataset').mkdir(parents=True)
    (d / 'db_config.yaml').write_text('db_clients:\n  clin:\n    db_type: sqlite\n    db_path: query_dataset/clin.db\n')
    con = sqlite3.connect(d / 'query_dataset' / 'clin.db')
    con.execute('CREATE TABLE clinical (patient TEXT, histological_type TEXT, icd_o_3_histology TEXT, neoplasm_histologic_grade TEXT)')
    codes = {'Astrocytoma': ['9400/3', '9401/3'], 'Oligodendroglioma': ['9450/3', '9451/3'], 'Oligoastrocytoma': ['9382/3']}
    rows = [(f'p{i}', t, codes[t][i % len(codes[t])], f'G{2 + i % 2}') for i, t in enumerate(list(codes) * 20)]
    con.executemany('INSERT INTO clinical VALUES (?,?,?,?)', rows); con.commit(); con.close()
    eng = ProbeEngine(DABDataset(tmp_path, 'bio'), timeout=10)
    got = eng.group_columns('Astrocytoma 2.57, Oligodendroglioma 2.68, Oligoastrocytoma 2.71', ['clinical'])
    assert [(r['column'], r['other']) for r in got] == [('clinical.histological_type', 'clinical.icd_o_3_histology')]
    assert got[0]['split']['Astrocytoma'] == ['9400/3', '9401/3'] or set(got[0]['split']['Astrocytoma']) == {'9400/3', '9401/3'}
    assert eng.group_columns('9400/3 2.60, 9401/3 2.56, Astrocytoma, Oligodendroglioma', ['clinical']) == []   # the codes are named
    assert eng.group_columns('The average is 2.64.', ['clinical']) == []
    mon = Monitor(normalize_card({'question': 'x'}), probes=eng, fork_notices=True)
    sent = mon.finish(3, answer='Astrocytoma 2.57, Oligodendroglioma 2.68, Oligoastrocytoma 2.71')
    assert any(f.kind == 'fork' and 'icd_o_3_histology' in f.message() for f in sent)
