"""Mid-run intent checks, Task 3: check, warn and ledger (synthetic cards only)."""
import json, subprocess, sys
from pathlib import Path

import pytest

from dabcheck.llm import MockLLM, BudgetExceeded
from dabcheck.midrun.steps import Op, extract_ops
from dabcheck.midrun.check import Verdict, check_op, check_ops
from dabcheck.midrun.warn import M_TEMPLATE, G_TEMPLATE, WarnState, render, render_post_run
from dabcheck.midrun.ledger import Ledger

CARD = {
    'status': 'ok', 'population': 'orders', 'filters': [], 'event_date_field': 'orders.shipped_at',
    'time_window': {'start': '2022-01-01', 'end': '2022-06-01', 'end_inclusive': True},
    'as_of_logic': None, 'aggregate': 'count of orders', 'denominator': None, 'group_by': [],
    'ranking': {'metric': 'total', 'direction': 'desc', 'limit': 3}, 'output': ['count'],
    'forks': [{'field': 'event_date_field',
               'options': [{'reading': 'order placed', 'columns': ['orders.created_at']},
                           {'reading': 'order shipped', 'columns': ['orders.Shipped_At']}],
               'preferred': 'order shipped', 'reason': 'the question says shipped'}],
}


def no_llm():
    def boom(u, s, t): raise AssertionError('LLM must not be called')
    return MockLLM(handler=boom)


def date_op(col, bounds):
    return Op('date_filter', 'event_date_field', [col], [b[1] for b in bounds], f'... {col} ...', [list(b) for b in bounds])


def test_rule_date_column_mismatch():
    v = check_op(CARD, date_op('created_at', [['>=', '2022-01-01'], ['<=', '2022-06-01']]), no_llm())
    assert v.verdict == 'mismatch' and v.source == 'rule' and v.field == 'event_date_field'
    assert v.used == 'created_at' and v.preferred == 'order shipped' and v.reason == 'the question says shipped'


def test_rule_window_inclusive_end():
    v = check_op(CARD, date_op('shippedat', [['>=', '2022-01-01'], ['<', '2022-06-01']]), no_llm())
    assert v.verdict == 'mismatch' and v.source == 'rule' and v.field == 'time_window'


def test_rule_window_from_extracted_sql():
    ops = extract_ops("SELECT COUNT(*) FROM orders WHERE shipped_at >= '2022-01-01' AND shipped_at < '2022-06-01'")
    v = check_ops(CARD, ops, no_llm())
    assert [x.verdict for x in v] == ['mismatch']


def test_consistent_needs_no_llm():
    v = check_op(CARD, date_op('shipped_at', [['>=', '2022-01-01'], ['<=', '2022-06-01']]), no_llm())
    assert v.verdict == 'consistent' and v.source == 'rule'
    v = check_op(CARD, date_op('SHIPPED_AT', [['>=', '2022-01-01'], ['<', '2022-06-02']]), no_llm())
    assert v.verdict == 'consistent'


def test_rule_rank_limit_and_as_of():
    v = check_op(CARD, Op('rank', 'ranking', ['total'], ['1'], 'ORDER BY total DESC LIMIT 1'), no_llm())
    assert v.verdict == 'mismatch' and v.source == 'rule' and v.field == 'ranking'
    v = check_op(CARD, Op('rank', 'ranking', ['total'], ['10'], 'ORDER BY total DESC LIMIT 10'), no_llm())
    assert v.source != 'rule' or v.verdict != 'mismatch'   # more rows than asked = inspection; metric goes to the LLM
    card = dict(CARD, as_of_logic='latest status on or before the report date')
    v = check_op(card, Op('join', 'population', ['id', 'order_id'], [], 'JOIN s ON o.id = s.order_id'), no_llm())
    assert v.verdict == 'mismatch' and v.field == 'as_of_logic'


def test_llm_mismatch_path():
    llm = MockLLM(responses=[json.dumps({'verdict': 'mismatch', 'used': 'all regions', 'preferred': 'north only',
                                         'reason': 'the question names one region'})])
    op = Op('filter', 'filters', ['region'], [], "WHERE kind = 'x'")
    v = check_op(CARD, op, llm)
    assert (v.verdict, v.source, v.used, v.preferred, v.field) == ('mismatch', 'llm', 'all regions', 'north only', 'filters')
    assert v.error is None and v.latency_s >= 0
    assert 'JSON' in llm.log[0]['user'] + llm.log[0]['system'] and "WHERE kind = 'x'" in llm.log[0]['user']


def test_llm_bad_reply_and_none():
    op = Op('filter', 'filters', ['region'], [], 'x')
    assert check_op(CARD, op, None).verdict == 'unclear'
    v = check_op(CARD, op, MockLLM(responses=['{"verdict": "maybe"}']))
    assert v.verdict == 'unclear'
    v = check_op(CARD, op, MockLLM(responses=['nope', 'nope']))
    assert v.verdict == 'unclear' and v.error


def test_budget_exhausted_mid_question():
    def raise_budget(u, s, t): raise BudgetExceeded('budget reached')
    ops = [Op('filter', 'filters', ['region'], [], 'x'), date_op('created_at', [['>=', '2022-01-01']]),
           Op('groupby', 'aggregate', ['k'], [], 'y')]
    vs = check_ops(CARD, ops, MockLLM(handler=raise_budget))
    assert [v.error for v in vs] == ['budget', 'budget', 'budget']
    assert all(v.verdict == 'unclear' for v in vs)
    vs = check_ops(CARD, ops[:2], no_llm(), budget_exhausted=True)
    assert [v.error for v in vs] == ['budget', 'budget'] and all(v.verdict != 'mismatch' for v in vs)


V = Verdict(field='event_date_field', kind='date_filter', verdict='mismatch', source='rule', used='created_at',
            preferred='order shipped', reason='the question says shipped')


def test_templates_exact():
    assert render('M', 3, V) == (
        'CHECK (step 3): this step uses created_at for event_date_field. The question reads as order shipped '
        '(the question says shipped). Before answering, either compare both results or explain why created_at is right. '
        'Your final answer must still be a single value, alone on its last line.')
    assert render('G', 3, V) == (
        'CHECK (step 3): re-check that this step matches what the question asks. Before answering, either compare both '
        'results or explain why your choice is right. Your final answer must still be a single value, alone on its last line.')
    assert M_TEMPLATE.count('{') == 6 and '{n}' in G_TEMPLATE


def test_dedup_and_cap(tmp_path):
    st = WarnState(tmp_path / 'midrun_state.json')
    assert st.next_step() == 1 and st.next_step() == 2
    vs = [Verdict(field='filters', kind='filter', verdict='mismatch', source='llm', used=f'u{i}', preferred='p', reason='r') for i in range(4)]
    assert st.should_deliver(vs[0]); st.mark(vs[0])
    assert not st.should_deliver(vs[0])             # repeated key
    for v in vs[1:3]:
        assert st.should_deliver(v); st.mark(v)
    assert not st.should_deliver(vs[3])             # cap of 3
    st2 = WarnState(tmp_path / 'midrun_state.json')  # persisted
    assert st2.next_step() == 3 and not st2.should_deliver(vs[3])
    saved = json.loads((tmp_path / 'midrun_state.json').read_text())
    assert saved['delivered_count'] == 3 and saved['step'] == 3 and len(saved['delivered_keys']) == 3


def test_render_post_run_none_when_empty():
    assert render_post_run([]) is None
    rows = [dict(step=i, field='filters', used=u, preferred='p', reason='r') for i, u in enumerate(['a', 'a', 'b', 'c', 'd'], 1)]
    text = render_post_run(rows)
    assert text.startswith('A checker reviewed the steps of your previous session:')
    assert text.count('CHECK (step') == 3 and 'CHECK (step 1): this step uses a for filters.' in text and 'uses d' not in text


def test_ledger_budget_exhausted(tmp_path):
    led = Ledger(tmp_path / 'midrun-ledger.json')
    assert led.remaining('ds/query1') == pytest.approx(0.15)
    led.charge('ds/query1', 0.10); led.charge('ds/query1', 0.06)
    assert led.remaining('ds/query1') == 0
    assert led.remaining('ds/query2') == pytest.approx(0.15)
    capped = Ledger(tmp_path / 'cap.json', job_cap=0.2)
    capped.charge('a/q', 0.15); assert capped.remaining('b/q') == pytest.approx(0.05)


def test_ledger_concurrent_processes(tmp_path):
    path = tmp_path / 'ledger.json'
    root = str(Path(__file__).resolve().parents[1])
    code = ('import sys; sys.path.insert(0, sys.argv[1]); from dabcheck.midrun.ledger import Ledger\n'
            'l = Ledger(sys.argv[2], per_question=100, job_cap=100)\n'
            'for _ in range(50): l.charge("ds/q1", 0.01)\n')
    procs = [subprocess.Popen([sys.executable, '-c', code, root, str(path)]) for _ in range(2)]
    assert all(p.wait(timeout=60) == 0 for p in procs)
    assert Ledger(path, per_question=100, job_cap=100).remaining('ds/q1') == pytest.approx(99.0)


# ---- deadline, op cap, per-verdict callback
def test_check_ops_deadline():
    import time as _t
    def slow(u, s, t): _t.sleep(0.2); return '{"verdict": "unclear"}'
    ops = [Op('filter', 'filters', [f'c{i}'], [], 'x') for i in range(4)]
    vs = check_ops(CARD, ops, MockLLM(handler=slow), deadline_s=0.1)
    assert vs[0].error is None and [v.error for v in vs[1:]] == ['deadline'] * 3
    assert all(v.verdict == 'unclear' for v in vs)


def test_check_ops_op_cap_and_callback():
    ops = [Op('filter', 'filters', [f'c{i}'], [], 'x') for i in range(15)]
    seen = []
    vs = check_ops(CARD, ops, MockLLM(handler=lambda u, s, t: '{"verdict": "unclear"}'), on_verdict=lambda o, v: seen.append((o, v)))
    assert len(vs) == 15 and [v.error for v in vs[12:]] == ['op_cap'] * 3 and all(v.error is None for v in vs[:12])
    assert [v for _, v in seen] == vs and seen[0][0] is ops[0]


# ---- lock fallback when flock is unavailable
def test_lock_fallback_when_flock_fails(tmp_path, monkeypatch, capsys):
    from dabcheck.midrun import ledger as ledger_mod
    def no_flock(*a, **k): raise OSError(38, 'flock not supported')
    monkeypatch.setattr(ledger_mod.fcntl, 'flock', no_flock)
    monkeypatch.setattr(ledger_mod, 'LOCK_FALLBACK', False)
    led = Ledger(tmp_path / 'l.json')
    led.charge('a/q', 0.05); led.charge('a/q', 0.05)
    assert led.remaining('a/q') == pytest.approx(0.05)
    st = WarnState(tmp_path / 'state.json')
    assert st.next_step() == 1 and st.next_step() == 2
    assert not list(tmp_path.glob('*.lock'))                       # lock files released
    assert ledger_mod.LOCK_FALLBACK is True
    assert capsys.readouterr().err.count('"event": "lock_fallback"') == 1      # logged once


def test_lock_fallback_times_out_on_held_lock(tmp_path, monkeypatch):
    from dabcheck.midrun import ledger as ledger_mod
    monkeypatch.setattr(ledger_mod.fcntl, 'flock', lambda *a, **k: (_ for _ in ()).throw(OSError('no flock')))
    monkeypatch.setattr(ledger_mod, 'LOCK_TIMEOUT_S', 0.3)
    (tmp_path / 'l.json.lock').write_text('held')
    with pytest.raises(TimeoutError):
        Ledger(tmp_path / 'l.json').charge('a/q', 0.01)


def test_check_prompt_has_context_and_positional_guidance():
    llm = MockLLM(responses=['{"verdict": "unclear"}'])
    op = Op('rank', 'ranking', [], [], 'rows.sort(key=lambda r: -r[1])', context="rows = q('SELECT item, SUM(qty) FROM orders')\nrows.sort(key=lambda r: -r[1])")
    card = dict(CARD, ranking={'metric': 'qty', 'direction': 'desc', 'limit': None})
    check_op(card, op, llm)
    u = llm.log[0]['user']
    assert 'SELECT item, SUM(qty) FROM orders' in u and 'positional' in u and 'unclear' in u
