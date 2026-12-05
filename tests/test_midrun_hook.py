"""Mid-run intent checks, Task 4: hook contract and replay (synthetic cards and events only)."""
import io, json, os, subprocess, sys
from pathlib import Path

from dabcheck.llm import MockLLM
from dabcheck.midrun.replay import replay_events

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'dabcheck' / 'midrun' / 'hook.py'
MODEL = 'claude-haiku-5-5'
CARD = {
    'status': 'ok', 'population': 'orders', 'filters': [], 'event_date_field': 'orders.shipped_at',
    'time_window': {'start': '2022-01-01', 'end': '2022-06-30', 'end_inclusive': True},
    'as_of_logic': None, 'aggregate': 'count of orders', 'denominator': None, 'group_by': [],
    'ranking': {'metric': None, 'direction': None, 'limit': None}, 'output': ['count'],
    'forks': [{'field': 'event_date_field',
               'options': [{'reading': 'order placed', 'columns': ['orders.created_at']},
                           {'reading': 'order shipped', 'columns': ['orders.shipped_at']}],
               'preferred': 'order shipped', 'reason': 'the question says shipped'}],
}
WRONG = "sqlite3 shop.db \"SELECT COUNT(*) FROM orders WHERE created_at >= '2022-01-01' AND created_at <= '2022-06-30'\""


def folder(tmp_path, card=CARD, ds='toy', q=1):
    f = tmp_path / 'trial1' / 'runs' / ds / f'query{q}'
    (f / 'work').mkdir(parents=True)
    if card is not None: (f / 'card.json').write_text(json.dumps(card))
    return f


def bash(cmd, i=1):
    return {'session_id': 's', 'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_input': {'command': cmd},
            'tool_response': {'stdout': '42', 'stderr': '', 'interrupted': False}, 'tool_use_id': f'toolu_{i}'}


def run_hook(args, stdin, env_extra=None):
    env = dict(os.environ, DABCHECK_MIDRUN_FAKE_LLM='1', **(env_extra or {}))
    env.pop('ANTHROPIC_API_KEY', None)
    return subprocess.run([sys.executable, '-I', str(HOOK)] + args, input=stdin, capture_output=True, text=True,
                          env=env, timeout=60, cwd='/')


def log(f): return [json.loads(l) for l in (f / 'midrun_checks.jsonl').read_text().splitlines()]


def test_hook_exit0_on_bad_args(tmp_path):
    for args in ([], ['--folder'], ['--nonsense', 'x'], ['--folder', str(tmp_path), '--condition', 'Z', '--model', MODEL]):
        r = run_hook(args, '{}')
        assert r.returncode == 0 and r.stdout == ''


def test_hook_exit0_on_garbage_stdin(tmp_path):
    f = folder(tmp_path)
    for stdin in ('', 'not json', '[1, 2]', '\x00\x01', '{"tool_name": 5}'):
        r = run_hook(['--folder', str(f), '--condition', 'M', '--model', MODEL], stdin)
        assert r.returncode == 0 and r.stdout == ''


def test_hook_unknown_tool_logs_no_output(tmp_path):
    f = folder(tmp_path)
    ev = {'tool_name': 'SomeNewTool', 'tool_input': {'x': 1}, 'tool_response': {}, 'tool_use_id': 'toolu_9'}
    r = run_hook(['--folder', str(f), '--condition', 'M', '--model', MODEL], json.dumps(ev))
    assert r.returncode == 0 and r.stdout == ''
    rows = log(f)
    assert rows[-1]['tool_name'] == 'SomeNewTool' and rows[-1]['unchecked'] == 'not_checked_tool' and rows[-1]['step'] == 1
    ev = bash(WRONG); ev.pop('tool_response')
    r = run_hook(['--folder', str(f), '--condition', 'M', '--model', MODEL], json.dumps(ev))
    assert r.returncode == 0 and r.stdout == '' and log(f)[-1]['unchecked'] == 'no_tool_response'


def test_hook_missing_card_logs_card_empty(tmp_path):
    for card in (None, {}, {'status': 'empty', 'reason': 'x'}):
        f = folder(tmp_path / str(len(str(card))), card=card)
        if card == {}: (f / 'card.json').write_text('')
        r = run_hook(['--folder', str(f), '--condition', 'M', '--model', MODEL], json.dumps(bash(WRONG)))
        assert r.returncode == 0 and r.stdout == ''
        assert log(f)[-1]['unchecked'] == 'card_empty'


def test_hook_delivers_in_M_not_in_B(tmp_path):
    fm = folder(tmp_path / 'm')
    r = run_hook(['--folder', str(fm), '--condition', 'M', '--model', MODEL], json.dumps(bash(WRONG)))
    assert r.returncode == 0
    out = json.loads(r.stdout)
    ctx = out['hookSpecificOutput']['additionalContext']
    assert out['hookSpecificOutput']['hookEventName'] == 'PostToolUse'
    assert ctx.startswith('CHECK (step 1):') and 'created_at' in ctx and 'order shipped' in ctx
    rows = log(fm)
    assert any(x['would_warn'] and x['delivered'] for x in rows)
    row = [x for x in rows if x['would_warn']][0]
    assert row['condition'] == 'M' and row['round'] == 1 and row['tool_use_id'] == 'toolu_1' and row['op']['kind'] == 'date_filter'
    for k in ('step', 'tool_name', 'verdict', 'source', 'used', 'preferred', 'cost_usd', 'latency_s', 'error', 'ts'):
        assert k in row
    # the same key is not delivered twice
    r = run_hook(['--folder', str(fm), '--condition', 'M', '--model', MODEL], json.dumps(bash(WRONG, 2)))
    assert r.returncode == 0 and r.stdout == '' and log(fm)[-1]['would_warn'] and not log(fm)[-1]['delivered']

    fb = folder(tmp_path / 'b')
    r = run_hook(['--folder', str(fb), '--condition', 'B', '--model', MODEL], json.dumps(bash(WRONG)), {'MIDRUN_ROUND': '2'})
    assert r.returncode == 0 and r.stdout == ''
    rows = log(fb)
    assert any(x['would_warn'] for x in rows) and not any(x['delivered'] for x in rows) and rows[0]['round'] == 2
    assert (tmp_path / 'b' / 'trial1' / 'midrun-ledger.json').exists()


def test_hook_G_text_generic(tmp_path):
    f = folder(tmp_path)
    r = run_hook(['--folder', str(f), '--condition', 'G', '--model', MODEL], json.dumps(bash(WRONG)))
    ctx = json.loads(r.stdout)['hookSpecificOutput']['additionalContext']
    assert ctx.startswith('CHECK (step 1): re-check that this step matches what the question asks.')
    assert 'created_at' not in ctx


def test_hook_noop(tmp_path):
    f = folder(tmp_path)
    r = run_hook(['--folder', str(f), '--condition', 'B', '--model', MODEL, '--noop'], json.dumps(bash(WRONG)))
    assert r.returncode == 0 and r.stdout == ''
    assert log(f) == [{'step': 1, 'tool_use_id': 'toolu_1', 'tool_name': 'Bash', 'noop': True}]


def test_hook_budget_exhausted_delivers_nothing(tmp_path):
    f = folder(tmp_path)
    (tmp_path / 'trial1' / 'midrun-ledger.json').write_text(json.dumps({'questions': {'toy/query1': 1.0}, 'total': 1.0}))
    r = run_hook(['--folder', str(f), '--condition', 'M', '--model', MODEL], json.dumps(bash(WRONG)))
    assert r.returncode == 0 and r.stdout == ''
    assert all(x['error'] == 'budget' and not x['delivered'] for x in log(f))


def test_hook_main_in_process(tmp_path, monkeypatch):
    from dabcheck.midrun import hook
    monkeypatch.setenv('DABCHECK_MIDRUN_FAKE_LLM', '1')
    f = folder(tmp_path)
    out = io.StringIO()
    assert hook.main(['--folder', str(f), '--condition', 'M', '--model', MODEL], io.StringIO(json.dumps(bash(WRONG))), out) == 0
    assert 'CHECK (step 1)' in out.getvalue()
    out = io.StringIO()
    assert hook.main(['--bad'], io.StringIO('x'), out) == 0 and out.getvalue() == ''


def _events(path: Path):
    lines = [
        {'type': 'system', 'subtype': 'init'},
        {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': 'toolu_a', 'name': 'Write', 'input': {
            'file_path': '/somewhere/work/a.py', 'content': "import pandas as pd\nx = df[df['created_at'] >= '2022-01-01']\n"}}]}},
        {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 'toolu_a', 'content': 'ok'}]}},
        {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'running'},
                                                      {'type': 'tool_use', 'id': 'toolu_b', 'name': 'Bash', 'input': {'command': 'python3 a.py'}}]}},
        {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': 'toolu_c', 'name': 'Edit', 'input': {
            'file_path': '/somewhere/work/a.py', 'old_string': 'created_at', 'new_string': 'shipped_at'}}]}},
        {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': 'toolu_d', 'name': 'Bash', 'input': {'command': 'python3 a.py'}}]}},
        'not json',
    ]
    path.write_text('\n'.join(json.dumps(l) if isinstance(l, dict) else l for l in lines) + '\n')


def test_replay_on_fixture_events(tmp_path):
    ev = tmp_path / 'events.jsonl'; _events(ev)
    rows = replay_events(ev, CARD, MockLLM(handler=lambda u, s, t: '{"verdict": "unclear"}'))
    checked = [r for r in rows if 'verdict' in r]
    assert [r['step'] for r in checked] == [2, 4]
    assert checked[0]['tool_use_id'] == 'toolu_b' and checked[0]['verdict'] == 'mismatch' and checked[0]['would_warn']
    assert checked[1]['verdict'] == 'consistent' and not checked[1]['would_warn']
    assert {r['tool_name'] for r in rows} == {'Write', 'Bash', 'Edit'}


def test_replay_cli(tmp_path):
    runs = tmp_path / 'runs' / 'toy' / 'query1'; runs.mkdir(parents=True)
    _events(runs / 'events.jsonl')
    cards = tmp_path / 'cards' / 'toy'; cards.mkdir(parents=True)
    (cards / 'query1.json').write_text(json.dumps(CARD))
    out = tmp_path / 'out.jsonl'
    env = dict(os.environ, DABCHECK_MIDRUN_FAKE_LLM='1')
    r = subprocess.run([sys.executable, '-m', 'dabcheck.midrun.replay', '--cards', str(tmp_path / 'cards'), '--runs', str(tmp_path / 'runs'),
                        '--datasets', 'toy', '--out', str(out)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    rows = [json.loads(l) for l in out.read_text().splitlines()]
    assert rows and all(x['dataset'] == 'toy' and x['query'] == 1 for x in rows)
    assert sum(1 for x in rows if x.get('would_warn')) == 1


def test_hook_round_argument(tmp_path):
    f = folder(tmp_path)
    run_hook(['--folder', str(f), '--condition', 'B', '--model', MODEL, '--round', '2'], json.dumps(bash(WRONG)), {'MIDRUN_ROUND': '7'})
    assert {r['round'] for r in log(f)} == {2}
    f2 = folder(tmp_path / 'env')
    run_hook(['--folder', str(f2), '--condition', 'B', '--model', MODEL], json.dumps(bash(WRONG)), {'MIDRUN_ROUND': '3'})
    assert {r['round'] for r in log(f2)} == {3}                    # env var kept as a fallback


def test_hook_llm_short_timeout(monkeypatch):
    from dabcheck.midrun import hook
    monkeypatch.delenv('DABCHECK_MIDRUN_FAKE_LLM', raising=False)
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-placeholder')
    llm = hook._llm(MODEL, 0.15)
    assert llm._client.max_retries == 1 and float(llm._client.timeout) == 15.0
    assert llm.cache is False and llm.budget_usd == 0.15 and llm.allowed_models == {MODEL}


def test_hook_rows_appended_as_produced(tmp_path, monkeypatch):
    """A kill mid-step (here: an interrupt on the second LLM call) keeps the rows already produced."""
    from dabcheck.midrun import hook
    calls = []
    def handler(u, s, t):
        calls.append(1)
        if len(calls) == 2: raise KeyboardInterrupt
        return '{"verdict": "unclear"}'
    monkeypatch.setattr(hook, '_llm', lambda model, budget: MockLLM(handler=handler))
    f = folder(tmp_path)
    cmd = "sqlite3 x.db \"SELECT region, SUM(total) FROM orders WHERE kind = 'a' GROUP BY region\""
    out = io.StringIO()
    assert hook.main(['--folder', str(f), '--condition', 'M', '--model', MODEL], io.StringIO(json.dumps(bash(cmd))), out) == 0
    rows = log(f)
    assert out.getvalue() == ''
    assert sum(1 for r in rows if 'verdict' in r) == 1 and any('KeyboardInterrupt' in str(r.get('error')) for r in rows)


# ---- regression: hook lifecycle events must not change stats() or the SQL that verify_run sees
def _cc_events(with_hooks: bool):
    ev = [{'type': 'system', 'subtype': 'init', 'model': MODEL}]
    sql = "SELECT region, COUNT(*) FROM orders WHERE shipped_at >= '2022-01-01' GROUP BY region"
    for i, cmd in enumerate([f'sqlite3 x.db "{sql}"', 'ls -la'], 1):
        ev.append({'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': f't{i}', 'name': 'Bash', 'input': {'command': cmd}}],
                                                    'usage': {'input_tokens': 10, 'output_tokens': 5}}})
        if with_hooks:
            ev.append({'type': 'system', 'subtype': 'hook_started', 'hook_name': 'PostToolUse:Bash', 'hook_event': 'PostToolUse'})
            ev.append({'type': 'system', 'subtype': 'hook_response', 'hook_name': 'PostToolUse:Bash', 'hook_event': 'PostToolUse',
                       'output': '{"hookSpecificOutput": {"additionalContext": "CHECK (step 1): SELECT x FROM y"}}', 'exit_code': 0})
        ev.append({'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': f't{i}', 'content': '3', 'is_error': False}]}})
    ev.append({'type': 'result', 'subtype': 'success', 'usage': {'input_tokens': 20, 'output_tokens': 10, 'cache_read_input_tokens': 4},
               'total_cost_usd': 0.01, 'num_turns': 3})
    return ev


def test_stats_and_sql_extraction_ignore_hook_events(tmp_path):
    from dabcheck.harness import sql_from_events
    sys.path.insert(0, str(ROOT / 'codex104'))
    try:
        import run as codex_run
    finally:
        sys.path.pop(0)
    paths = {}
    for k in (False, True):
        p = tmp_path / f'events_{k}.jsonl'
        p.write_text('\n'.join(json.dumps(e) for e in _cc_events(k)) + '\n'); paths[k] = p
    assert codex_run.stats(paths[False]) == codex_run.stats(paths[True])
    assert codex_run.stats(paths[True])[0]['tool_calls'] == 2
    assert sql_from_events(paths[False]) == sql_from_events(paths[True]) and len(sql_from_events(paths[True])) == 1
