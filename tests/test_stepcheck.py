"""Card -> Check -> Warn: operation extraction, card normalisation, step rules, the monitor and trajectory replay."""
import json
from dabcheck.llm import MockLLM
from dabcheck.stepcheck import (Monitor, Step, blocks_from_shell, finish_findings, make_card, normalize_card, ops_from_mongo,
                                ops_from_python, ops_from_sql, render_card, replay, rule_findings, State, steps_from_events,
                                steps_from_tool_calls)
from dabcheck.stepcheck.check import same_column

# crmarenapro q12: "quickest average turnaround ... in April 2023"; the month belongs to the signing date.
SQL_WRONG = ("SELECT o.Id, o.OwnerId, c.CompanySignedDate FROM Opportunity o JOIN Contract c ON TRIM(REPLACE(o.ContractID__c,'#',''))="
             "TRIM(REPLACE(c.Id,'#','')) WHERE o.CreatedDate LIKE '2023-04%' AND c.CompanySignedDate IS NOT NULL")
SQL_RIGHT = ("SELECT o.OwnerId, AVG(julianday(c.CompanySignedDate) - julianday(o.CreatedDate)) AS d FROM Opportunity o "
             "LEFT JOIN Contract c ON c.Id = o.ContractID__c WHERE c.CompanySignedDate >= '2023-04-01' AND c.CompanySignedDate < '2023-05-01' "
             "GROUP BY o.OwnerId ORDER BY d LIMIT 1")
CARD = normalize_card({
    'population': 'Opportunities with a signed contract', 'population_unmatched': 'drop',
    'date_field': 'Contract.CompanySignedDate', 'date_field_alternatives': ['Opportunity.CreatedDate'],
    'date_field_reason': '"contracted" fits CompanySignedDate', 'window': {'start': '2023-04-01', 'end': '2023-04-30'},
    'aggregate': {'func': 'mean', 'of': 'signed date - created date', 'per': ['agent']},
    'rank': {'by': 'average days', 'direction': 'asc', 'limit': 1}})


def kinds(ops, kind): return [o for o in ops if o.kind == kind]


def step(i, lang, code, output='', final=False): return Step(i, 'tool', [(lang, code)] if code else [], output, final)


# ---------------------------------------------------------------- operations

def test_sql_ops_window_join_aggregate_rank():
    wrong, right = ops_from_sql(SQL_WRONG), ops_from_sql(SQL_RIGHT)
    f = kinds(wrong, 'date_filter')[0]
    assert (f.column, f.detail['lo'], f.detail['hi'], f.detail['table']) == ('CreatedDate', '2023-04-01', '2023-04-30', 'Opportunity')
    assert kinds(wrong, 'join')[0].detail['how'] == 'inner'
    f = kinds(right, 'date_filter')[0]
    assert (f.column, f.detail['lo'], f.detail['hi']) == ('CompanySignedDate', '2023-04-01', '2023-04-30')     # "< 2023-05-01" keeps April 30
    assert kinds(right, 'join')[0].detail['how'] == 'left'
    assert kinds(right, 'aggregate')[0].detail == {'func': 'mean', 'by': ['OwnerId']}
    assert kinds(right, 'rank')[0].detail['direction'] == 'asc' and kinds(right, 'rank')[0].detail['limit'] == 1


def test_sql_date_parts_and_boundaries():
    ops = ops_from_sql("select count(distinct x) from t where strftime('%Y-%m', created_at) = '2023-04' and EXTRACT(YEAR FROM signed) = 2023 "
                       "and EXTRACT(MONTH FROM signed) = 4 and d BETWEEN '2023-01-01' AND '2023-03-31' and production_year in (2001, 2002, 2003) "
                       "and ts <= '2023-04-30' and name = 'x'")
    w = {o.column: o.detail for o in kinds(ops, 'date_filter')}
    assert (w['created_at']['lo'], w['created_at']['hi']) == ('2023-04-01', '2023-04-30')
    assert (w['signed']['lo'], w['signed']['hi']) == ('2023-04-01', '2023-04-30')                 # year == 2023 and month == 4
    assert (w['d']['lo'], w['d']['hi'], w['d']['hi_date_literal']) == ('2023-01-01', '2023-03-31', True)
    assert (w['production_year']['lo'], w['production_year']['hi']) == ('2001-01-01', '2003-12-31')
    assert w['ts']['hi_date_literal'] is True and w['ts']['lo'] is None
    assert [o.column for o in kinds(ops, 'filter')] == ['name']
    assert kinds(ops, 'aggregate')[0].detail['func'] == 'count_distinct' and kinds(ops, 'dedup')
    asof = ops_from_sql('select * from (select *, row_number() over (partition by pid order by report_date desc) rn from r '
                        'join g on r.pid = g.pid and r.report_date <= g.grant_date) where rn = 1')
    assert {o.detail['how'] for o in kinds(asof, 'asof')} == {'date-vs-date comparison', 'window function'}
    assert ops_from_sql('this is not sql at all (((') == []


def test_python_ops_pandas():
    ops = ops_from_python('''
import pandas as pd
df = df[df.CreatedDate.str.startswith("2023-04")]
m = df.merge(contracts, left_on="ContractID__c", right_on="Id").groupby("OwnerId")["days"].mean()
best = m.sort_values().head(1)
a = clinical.merge(mut, on="patient_id", how="left")
x = df[(pd.to_datetime(df["signed"]) >= pd.Timestamp("2023-04-01")) & (df["signed"] <= "2023-04-30")]
y = df[(df["d"].dt.year == 2023) & (df["d"].dt.month == 4)]
z = df.query("opened >= '2023-04-01' and opened < '2023-05-01'")
w = df.sort_values("date").groupby("pid").last()
print(df.nlargest(3, "revenue"), df["price"].median(), df.price.idxmin())
''')
    w = {o.column: o.detail for o in kinds(ops, 'date_filter')}
    assert all((w[c]['lo'], w[c]['hi']) == ('2023-04-01', '2023-04-30') for c in ('CreatedDate', 'signed', 'd', 'opened'))
    assert w['signed'].get('hi_date_literal') is True
    joins = kinds(ops, 'join')
    assert [(j.detail['how'], j.detail['default_how']) for j in joins] == [('inner', True), ('left', False)]
    assert {'mean', 'median'} <= {o.detail['func'] for o in kinds(ops, 'aggregate')}
    ranks = {o.detail['via']: o.detail for o in kinds(ops, 'rank')}
    assert ranks['nlargest']['direction'] == 'desc' and ranks['nlargest']['limit'] == 3
    assert ranks['idxmin']['direction'] == 'asc' and ranks['sort_values']['limit'] == 1
    assert any(o.detail['how'] == 'groupby last' for o in kinds(ops, 'asof'))


def test_python_ops_plain_loops_aliases_and_embedded_sql():
    ops = ops_from_python('''
import json
from datetime import datetime
data = json.load(open(var_a))
START = datetime(2023, 4, 1); END = datetime(2023, 5, 1)
for r in data:
    created = r.get('CreatedDate') or ''
    if created[:7] == '2023-04' and r['StageName'].strip() == 'Closed': pass
    sd = datetime.strptime(r['CompanySignedDate'], '%Y-%m-%d')
    if START <= sd < END: pass
    if rep['report_date'] <= grant['grant_date']: pass
latest = max(reports, key=lambda r: r['report_date'])
top = sorted(scores, key=lambda s: s['score'], reverse=True)[:3]
rows = con.execute(f"""SELECT a, COUNT(*) FROM t WHERE filed_date >= '2020-01-01' AND name IN ({ids}) GROUP BY a""").fetchall()
''')
    w = {o.column: o.detail for o in kinds(ops, 'date_filter')}
    assert (w['CreatedDate']['lo'], w['CreatedDate']['hi']) == ('2023-04-01', '2023-04-30')                # alias + slice + month literal
    assert (w['CompanySignedDate']['lo'], w['CompanySignedDate']['hi']) == ('2023-04-01', '2023-04-30')    # chained compare with constants
    assert w['filed_date']['lo'] == '2020-01-01'                                                          # SQL inside an f-string
    assert [o.column for o in kinds(ops, 'filter') if o.lang == 'python'] == ['StageName']
    assert {o.detail['how'] for o in kinds(ops, 'asof')} == {'date-vs-date comparison', 'max() by a date key'}
    assert any(o.detail['via'] == 'sorted' and o.detail['direction'] == 'desc' and o.detail['limit'] == 3 for o in kinds(ops, 'rank'))
    assert ops_from_python('def broken(:\n   ???') == []                                                  # unparseable code is not an error


def test_mongo_ops():
    ops = ops_from_mongo('{"collection": "review", "filter": {"date": {"$gte": "2016-01-01", "$lt": "2016-07-01"}, "stars": {"$gte": 4}}}')
    assert (ops[0].kind, ops[0].column, ops[0].detail['lo'], ops[0].detail['hi']) == ('date_filter', 'date', '2016-01-01', '2016-06-30')
    ops = ops_from_mongo({'collection': 'c', 'pipeline': [{'$match': {'date': {'$regex': '^2018'}}},
                                                          {'$lookup': {'from': 'b', 'localField': 'bid', 'foreignField': 'id', 'as': 'biz'}},
                                                          {'$unwind': '$biz'}, {'$group': {'_id': '$biz.city', 'avg': {'$avg': '$stars'}}},
                                                          {'$sort': {'avg': -1}}, {'$limit': 3}]})
    assert kinds(ops, 'join')[0].detail['how'] == 'inner'                 # $unwind without preserveNullAndEmptyArrays drops unmatched documents
    assert kinds(ops, 'rank')[0].detail == {'direction': 'desc', 'limit': 3, 'by': 'avg', 'via': '$sort + $limit'}
    assert ops_from_mongo('not json') == []


# ---------------------------------------------------------------- the card

def test_normalize_card_from_an_llm_reply():
    card = normalize_card({'population': 'all patients', 'population_unmatched': 'KEEP', 'date_field': 'Contract.CompanySignedDate',
                           'date_field_alternatives': ['Opportunity.CreatedDate', 'Contract.CompanySignedDate'], 'date_field_reason': 'closing',
                           'date_columns': ['Opportunity.CloseDate', 'Opportunity.CreatedDate'],
                           'window': {'start': '2023-04', 'end': '2023-05-01', 'end_inclusive': False}, 'as_of': 'null',
                           'aggregate': {'func': 'Average', 'of': 'days', 'per': 'agent'}, 'rank': {'metric': 'days', 'direction': 'ASC', 'limit': '1'},
                           'forks': [{'field': 'population', 'options': ['a', 'b'], 'chosen': 'a', 'reason': 'r'}, {'bad': 1}]}, question='Q?')
    assert card['population'] == {'text': 'all patients', 'unmatched': 'keep'}
    assert card['date_field'] == {'field': 'Contract.CompanySignedDate', 'alternatives': ['Opportunity.CreatedDate'], 'reason': 'closing',
                                  'columns': ['Contract.CompanySignedDate', 'Opportunity.CreatedDate', 'Opportunity.CloseDate']}
    assert card['window'] == {'start': '2023-04-01', 'end': '2023-04-30', 'basis': 'stated'} and card['as_of'] is None
    assert card['aggregate'] == {'func': 'mean', 'of': 'days', 'per': ['agent']} and card['rank'] == {'by': 'days', 'direction': 'asc', 'limit': 1}
    assert [f['field'] for f in card['forks']] == ['population', 'date_field'] and card['question'] == 'Q?'
    assert normalize_card({'window': {'start': '2023', 'end': '2023', 'basis': 'Relative'}})['window'] == {'start': '2023-01-01', 'end': '2023-12-31', 'basis': 'relative'}
    assert normalize_card({})['window'] == {'start': None, 'end': None, 'basis': None}
    assert normalize_card(card) == card                                    # canonical cards pass through unchanged
    assert normalize_card({})['rank'] == {'by': None, 'direction': None, 'limit': None}
    text = render_card(card)
    assert 'fork: Opportunity.CreatedDate' in text and '2023-04-01 to 2023-04-30 (inclusive)' in text and 'smallest first, top 1' in text


def test_make_card_uses_question_and_description():
    llm = MockLLM(responses=[json.dumps({'population': 'Opportunities with a signed contract', 'date_field': 'Contract.CompanySignedDate',
                                         'window': {'start': '2023-04-01', 'end': '2023-04-30'}})])
    card = make_card(llm, 'Which agent closed fastest in April 2023?', 'TABLE Contract: Id, CompanySignedDate')
    assert card['date_field']['field'] == 'Contract.CompanySignedDate' and card['question'].startswith('Which agent')
    assert 'TABLE Contract' in llm.log[0]['user'] and 'Which agent closed fastest' in llm.log[0]['user'] and llm.log[0]['tag'] == 'stepcheck.card'


# ---------------------------------------------------------------- rules

def test_same_column():
    assert same_column('CreatedDate', 'Opportunity.CreatedDate') and same_column('created_date', 'CreatedDate')
    assert not same_column('CreatedDate', 'Contract.CompanySignedDate')
    assert same_column('CompanySignedDate', 'the contract company signed date') and not same_column('CreatedDate', 'the contract company signed date')


def test_date_field_warning_fires_at_the_step_and_only_once():
    mon = Monitor(CARD)
    assert mon.observe(step(1, 'sql', 'SELECT * FROM Opportunity LIMIT 5')) == []
    w = mon.observe(step(2, 'sql', SQL_WRONG))
    assert [(f.field, f.step) for f in w] == [('date_field', 2)]
    assert w[0].message() == ('Your filter puts the period 2023-04-01 to 2023-04-30 on CreatedDate. The card puts the period on '
                              'Contract.CompanySignedDate ("contracted" fits CompanySignedDate). State why, or compare both results.')
    assert mon.observe(step(3, 'python', 'df = df[df.CreatedDate.str.startswith("2023-04")]')) == []        # same warning is not repeated
    assert mon.finish(4) == []                                                                             # ... nor re-raised as "period never applied"
    clean = Monitor(CARD)
    assert clean.observe(step(1, 'sql', SQL_RIGHT)) == [] and clean.finish(2) == []


def test_date_field_rule_needs_the_period_on_a_known_column():
    # a coarse prefilter or a one-sided bound on the other column is not "the period on another column"
    assert rule_findings(CARD, ops_from_sql("SELECT * FROM Opportunity WHERE CreatedDate >= '2023-01-01' AND CreatedDate <= '2023-12-31'"), State()) == []
    assert rule_findings(CARD, ops_from_sql("SELECT * FROM Opportunity WHERE CreatedDate < '2023-05-01'"), State()) == []
    # a name the card does not know is a derived value, not a column of the database
    assert rule_findings(CARD, ops_from_python('x = [r for r in recs if "2023-04-01" <= r["ts"] <= "2023-04-30"]'), State()) == []
    # ... unless the code shows which column it was built from
    built = 'recs = [{"created": parse(r["CreatedDate"]), "owner": r["OwnerId"]} for r in rows]\nx = [c for c in recs if START <= c["created"] < END]'
    f = rule_findings(CARD, ops_from_python('START = datetime(2023, 4, 1); END = datetime(2023, 5, 1)\n' + built), State())
    assert [x.key for x in f] == ['date_field:createddate']
    assert same_column('created', 'Opportunity.CreatedDate') and not same_column('ts', 'Opportunity.CreatedDate')


def test_fork_notice_when_the_run_and_the_card_take_the_same_branch():
    # the card itself can pick the wrong branch of a fork (Haiku's card for crmarenapro q12 chose CreatedDate)
    forked = normalize_card({'date_field': 'Opportunity.CreatedDate', 'date_field_alternatives': ['Contract.CompanySignedDate'],
                             'window': {'start': '2023-04-01', 'end': '2023-04-30'}})
    assert Monitor(forked).observe(step(1, 'sql', SQL_WRONG)) == []                                        # agrees with the card: silent
    w = Monitor(forked, fork_notices=True).observe(step(1, 'sql', SQL_WRONG))
    assert [(f.kind, f.key) for f in w] == [('fork', 'date_field:fork')] and 'could also apply to Contract.CompanySignedDate' in w[0].message()
    w = Monitor(forked, fork_notices=True).observe(step(1, 'sql', SQL_RIGHT))                               # the other branch: a conflict, as before
    assert [(f.kind, f.key) for f in w] == [('conflict', 'date_field:companysigneddate')]
    assert Monitor(CARD, fork_notices=True).observe(step(1, 'sql', "SELECT * FROM Contract WHERE CompanySignedDate LIKE '2023%'")) == []   # a prefilter is no commitment


def test_relative_periods_and_run_time_bounds():
    rel = normalize_card({'date_field': 'Case.createddate', 'window': {'start': '2022-08-16', 'end': '2023-01-16', 'basis': 'relative'}})
    assert rule_findings(rel, ops_from_sql("SELECT * FROM \"Case\" WHERE createddate >= '2022-09-01' AND createddate <= '2023-01-16'"), State()) == []   # no exact bounds
    assert [f.key for f in finish_findings(rel, State())] == ['window:absent']
    st = State(); rule_findings(rel, ops_from_python('cutoff = today - timedelta(days=150)\nx = [r for r in rows if parse(r["createddate"]) >= cutoff]'), st)
    assert st.card_field_windows == [(None, None, 'createddate')] and finish_findings(rel, st) == []      # the period was applied, bounds unknown
    st = State(); rule_findings(rel, ops_from_python('start, end = "2022-08-16", "2023-01-16"\nfor r in rows:\n    d = (r["createddate"] or "")[:10]\n    if start <= d <= end: n += 1'), st)
    assert st.card_field_windows[0][:2] != (None, None) and finish_findings(rel, st) == []
    # a comparison on the date part of a timestamp has no last-day problem
    st = State(); st.learn_output('[{"CompanySignedDate": "2023-04-30T10:45:30"}]')
    assert rule_findings(CARD, ops_from_sql("SELECT * FROM Contract WHERE DATE(CompanySignedDate) BETWEEN '2023-04-01' AND '2023-04-30'"), st) == []


def test_window_rules():
    cut = rule_findings(CARD, ops_from_sql("SELECT * FROM Contract WHERE CompanySignedDate >= '2023-04-01' AND CompanySignedDate < '2023-04-30'"), State())
    assert [f.field for f in cut] == ['window'] and '2023-04-29' in cut[0].message()
    # a wider prefilter is not a conflict while the run can still narrow it; it is one if the run never does
    st = State(); wide = ops_from_sql("SELECT * FROM Contract WHERE CompanySignedDate LIKE '2023%'")
    assert rule_findings(CARD, wide, st) == []
    assert [f.key for f in finish_findings(CARD, st)] == ['window:wide']
    rule_findings(CARD, ops_from_python('x = [r for r in rows if r["CompanySignedDate"][:7] == "2023-04"]'), st)
    assert finish_findings(CARD, st) == []
    # "<= 'YYYY-MM-DD'" against a column that holds times of day
    st = State(); st.learn_output('[{"Id": "c1", "CompanySignedDate": "2023-04-30T10:45:30.000+0000"}]')
    b = rule_findings(CARD, ops_from_sql("SELECT * FROM Contract WHERE CompanySignedDate BETWEEN '2023-04-01' AND '2023-04-30'"), st)
    assert [f.key for f in b] == ['window:boundary:companysigneddate'] and '< 2023-05-01' in b[0].message()
    st = State(); st.learn_output('[{"CompanySignedDate": "2023-04-30T00:00:00"}]')                         # midnight only: date-like, no warning
    assert rule_findings(CARD, ops_from_sql("SELECT * FROM Contract WHERE CompanySignedDate BETWEEN '2023-04-01' AND '2023-04-30'"), st) == []
    assert [f.key for f in finish_findings(CARD, State())] == ['window:absent']


def test_population_rank_aggregate_and_asof_rules():
    keep = normalize_card({'population': 'all patients', 'population_unmatched': 'keep', 'as_of': 'latest report on or before each grant date',
                           'aggregate': {'func': 'median', 'of': 'survival'}, 'rank': {'by': 'score', 'direction': 'desc', 'limit': 3}})
    f = rule_findings(keep, ops_from_python('m = clinical.merge(mutations, on="patient_id")'), State())
    assert [x.key for x in f] == ['population:inner'] and 'merge (inner by default)' in f[0].message()
    assert rule_findings(keep, ops_from_python('m = clinical.merge(mutations, on="patient_id", how="left")'), State()) == []
    assert rule_findings(CARD, ops_from_python('m = a.merge(b, on="k")'), State()) == []                    # population "drop": an inner join is fine
    assert [x.key for x in rule_findings(keep, ops_from_python('top = df.nsmallest(3, "score")'), State())] == ['rank:direction']
    assert rule_findings(keep, ops_from_python('top = df.nlargest(3, "score")'), State()) == []
    assert rule_findings(keep, ops_from_python('latest = min(reps, key=lambda r: r["report_date"])'), State()) == []   # a dated selection is not the ranking
    assert [x.key for x in rule_findings(keep, ops_from_python('v = df["survival"].mean()'), State())] == ['aggregate:mean']
    assert rule_findings(keep, ops_from_python('v = df["survival"].median(); m = df["survival"].mean()'), State()) == []
    st = State()
    assert [x.key for x in finish_findings(keep, st)] == ['as_of:absent']
    rule_findings(keep, ops_from_python('last = reports.sort_values("report_date").groupby("project").last()'), st)
    assert finish_findings(keep, st) == []
    distinct = normalize_card({'aggregate': {'func': 'count_distinct', 'of': 'recipients'}})
    assert [x.key for x in finish_findings(distinct, State())] == ['aggregate:distinct']
    st = State(); rule_findings(distinct, ops_from_python('n = len(set(r["uei"] for r in rows))'), st)
    assert finish_findings(distinct, st) == []


# ---------------------------------------------------------------- LLM tier and the monitor

def test_llm_tier_is_called_for_steps_with_operations_and_stays_quiet_on_errors():
    reply = json.dumps({'findings': [{'field': 'population', 'kind': 'conflict', 'used': 'keeps every opportunity stage', 'expected': 'only opportunities with a signed contract'},
                                     {'field': 'not_a_field', 'used': 'x', 'expected': 'y'}]})
    llm = MockLLM(handler=lambda u, s, t: reply)
    mon = Monitor(CARD, llm)
    assert mon.observe(step(1, 'sql', 'SELECT name FROM sqlite_master')) == [] and llm.log == []            # nothing to judge: no call
    w = mon.observe(step(2, 'sql', SQL_WRONG, output='[{"Id": "o1"}]'))
    assert [(f.field, f.source) for f in w] == [('date_field', 'rule'), ('population', 'llm')]
    assert 'Intent card' in llm.log[0]['user'] and 'date filter on CreatedDate' in llm.log[0]['user'] and 'CompanySignedDate' in llm.log[0]['user']
    assert mon.observe(step(3, 'sql', SQL_WRONG)) == [] and len(llm.log) == 1                               # same operations: not judged twice
    w = mon.observe(step(4, 'sql', "SELECT * FROM Opportunity WHERE StageName = 'Closed'"))
    assert w == [] and len(llm.log) == 2 and 'Warnings already sent' in llm.log[1]['user']                 # one voice per field
    fork = Monitor(CARD, MockLLM(handler=lambda u, s, t: json.dumps({'findings': [{'field': 'aggregate', 'kind': 'fork', 'used': 'averages per book', 'expected': 'averages per review'}]})))
    f = fork.observe(step(1, 'python', 'm = df.groupby("book")["rating"].mean().mean()'))
    assert [(x.kind, x.source) for x in f] == [('fork', 'llm')] and f[0].message().endswith('Compare both results, or state why this reading is the right one.')
    capped = Monitor(CARD, MockLLM(handler=lambda u, s, t: '{"findings": []}'), max_llm_calls=1)
    capped.observe(step(1, 'sql', SQL_WRONG)); capped.observe(step(2, 'sql', SQL_RIGHT))
    assert capped.llm_calls == 1

    def boom(u, s, t): raise RuntimeError('api down')
    broken = Monitor(CARD, MockLLM(handler=boom))
    assert [f.field for f in broken.observe(step(1, 'sql', SQL_WRONG))] == ['date_field'] and broken.errors
    assert [f.field for f in Monitor(CARD, rules=False).observe(step(1, 'sql', SQL_WRONG))] == []


# ---------------------------------------------------------------- trajectories

def test_shell_blocks():
    assert blocks_from_shell("cd /work && python3 - <<'PY'\nimport pandas as pd\nprint(1)\nPY") == [('python', 'import pandas as pd\nprint(1)')]
    assert blocks_from_shell("cat > run.py <<EOF\nx = 1\nEOF\npython3 run.py") == [('python', 'x = 1')]
    b = blocks_from_shell('sqlite3 data.db "SELECT COUNT(*) FROM t WHERE d >= \'2023-04-01\'" && python3 -c "print(\\"a\\")"')
    assert b == [('python', 'print("a")'), ('sql', "SELECT COUNT(*) FROM t WHERE d >= '2023-04-01'")]
    assert blocks_from_shell('ls -la && cat README.md') == []
    # Codex records bash -lc with the shell's own quoting: '"'"' inside single quotes, "'$x'" inside double quotes
    single = "/bin/bash -lc 'python - <<'\"'\"'PY'\"'\"'\nprint(\"a\")\nPY'"
    assert blocks_from_shell(single) == [('python', 'print("a")')]
    double = '/bin/bash -lc "python - <<\'PY\'\nq = {\'"\'$ne\'"\': None}\nPY"'
    assert blocks_from_shell(double) == [('python', "q = {'$ne': None}")]


def test_replay_over_the_three_trajectory_formats(tmp_path):
    # Claude Code stream-json: a Bash heredoc and a file written then run
    py = 'import pandas as pd\ndf = pd.read_json("o.json")\ndf = df[df.CreatedDate.str.startswith("2023-04")]\nprint(df.groupby("OwnerId").days.mean())'
    claude = [{'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': 't1', 'name': 'Read', 'input': {'file_path': 'db.txt'}}]}},
              {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': 'tables...'}]}},
              {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'filtering'}, {'type': 'tool_use', 'id': 't2', 'name': 'Bash',
                                                                                                    'input': {'command': f"python3 - <<'EOF'\n{py}\nEOF"}}]}},
              {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't2', 'content': [{'type': 'text', 'text': 'OwnerId\n005 12.5'}]}]}},
              {'type': 'result', 'result': '005'}]
    p = tmp_path / 'events.jsonl'; p.write_text('\n'.join(json.dumps(e) for e in claude) + '\nnot json\n')
    steps = steps_from_events(p)
    assert [(s.tool, len(s.blocks)) for s in steps] == [('Read', 0), ('Bash', 1)] and steps[1].output == 'OwnerId\n005 12.5'
    r = replay(steps, CARD)
    assert r['first_warning_step'] == 2 and r['fields'] == ['date_field'] and r['steps_with_ops'] == 1
    # Codex: command_execution items
    escaped = py.replace('"', '\\"')                      # as the shell would need it inside bash -lc "..."
    codex = [{'type': 'item.completed', 'item': {'type': 'command_execution', 'command': f"/bin/bash -lc \"python3 - <<'PY'\n{escaped}\nPY\"", 'aggregated_output': 'x'}},
             {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '005'}}]
    p2 = tmp_path / 'codex.jsonl'; p2.write_text('\n'.join(json.dumps(e) for e in codex))
    assert replay(steps_from_events(p2), CARD)['fields'] == ['date_field']
    # DAB tool calls: the answer step triggers the absence checks
    calls = [{'tool': 'list_db', 'input': {'db_name': 'sales'}, 'output_as_seen': 'Opportunity, Contract'},
             {'tool': 'query_db', 'input': {'db_name': 'sales', 'query': 'SELECT OwnerId, COUNT(*) FROM Opportunity GROUP BY OwnerId'}, 'output_as_seen': '[]'},
             {'tool': 'return_answer', 'input': {'answer': '005'}}]
    r = replay(steps_from_tool_calls(calls), CARD)
    assert [(w['step'], w['key']) for w in r['warnings']] == [(3, 'window:absent')]
    right = [{'tool': 'query_db', 'input': {'db_name': 'sales', 'query': SQL_RIGHT}}, {'tool': 'return_answer', 'input': {'answer': '005'}}]
    assert replay(steps_from_tool_calls(right), CARD)['warnings'] == []
