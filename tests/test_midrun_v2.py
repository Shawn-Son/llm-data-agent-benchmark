"""Checker v2 (design 2026-12-02): step judgement, delivery state, hook path, replay, footer. Synthetic data only."""
import json, os, subprocess, sys
from pathlib import Path

from dabcheck.llm import MockLLM
from dabcheck.midrun import check2, warn2
from dabcheck.midrun.check2 import Verdict2, check_step, parse_reply, step_prompt
from dabcheck.midrun.replay2 import replay_run
from dabcheck.midrun.steps import extract_ops

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / 'dabcheck' / 'midrun' / 'hook.py'
MODEL = 'claude-haiku-5-5'
CARD = {
    'status': 'ok', 'population': 'orders', 'filters': ['order is shipped', 'region is EU'], 'event_date_field': 'orders.shipped_at',
    'time_window': {'start': '2022-01-01', 'end': '2022-06-30', 'end_inclusive': True},
    'as_of_logic': None, 'aggregate': 'count of orders', 'denominator': None, 'group_by': [],
    'ranking': {'metric': None, 'direction': None, 'limit': None}, 'output': ['count'],
    'forks': [{'field': 'event_date_field',
               'options': [{'reading': 'order placed', 'columns': ['orders.created_at']},
                           {'reading': 'order shipped', 'columns': ['orders.shipped_at']}],
               'preferred': 'order shipped', 'reason': 'the question says shipped'}],
}
SQL = "sqlite3 shop.db \"SELECT COUNT(*) FROM orders WHERE status = 'created' AND region = 'EU'\""
DATED = "sqlite3 shop.db \"SELECT COUNT(*) FROM orders WHERE created_at >= '2022-01-01' AND created_at <= '2022-06-30'\""
MISMATCH = {'role': 'answer', 'verdicts': [{'field': 'filters', 'item': 0, 'verdict': 'mismatch', 'used': 'status = created',
                                            'preferred': 'order is shipped', 'reason': 'the question says shipped'}]}


def mock(reply): return MockLLM(handler=lambda u, s, t: json.dumps(reply))


def test_prompt_has_description_output_and_numbered_filters():
    p = step_prompt(CARD, SQL, extract_ops(SQL), 'Count shipped EU orders', 'count\n42')
    assert 'Count shipped EU orders' in p and '42' in p and '0: order is shipped' in p and '1: region is EU' in p


def test_prompt_truncates_long_inputs():
    p = step_prompt(CARD, 'x' * 20000, [], 'd', 'y' * 20000)
    assert p.count('x') <= check2.STEP_CHARS + 50 and p.count('y') <= check2.OUTPUT_CHARS + 50 and '(truncated)' in p


def test_answer_step_mismatch_warns():
    r = check_step(CARD, SQL, extract_ops(SQL), 'Count shipped EU orders', '42', mock(MISMATCH))
    assert r.role == 'answer' and [v.field for v in r.would_warns()] == ['filters'] and r.would_warns()[0].item == 0


def test_explore_step_never_warns_even_with_a_mismatch():
    r = check_step(CARD, SQL, extract_ops(SQL), 'Check status values', 'created|10', mock(dict(MISMATCH, role='explore')))
    assert r.role == 'explore' and r.would_warns() == []


def test_rule_mismatch_needs_a_non_explore_role():
    ops = extract_ops(DATED)
    explore = check_step(CARD, DATED, ops, 'Peek', '1', mock({'role': 'explore', 'verdicts': []}))
    answer = check_step(CARD, DATED, ops, 'Count', '1', mock({'role': 'answer', 'verdicts': []}))
    assert any(v.source == 'rule' and v.verdict == 'mismatch' for v in explore.verdicts) and explore.would_warns() == []
    assert [v.source for v in answer.would_warns()] == ['rule']


def test_rule_verdict_wins_for_its_field():
    llm = mock({'role': 'answer', 'verdicts': [{'field': 'event_date_field', 'item': None, 'verdict': 'consistent', 'used': 'a', 'preferred': 'b', 'reason': 'c'}]})
    r = check_step(CARD, DATED, extract_ops(DATED), 'Count', '1', llm)
    assert [(v.field, v.source, v.verdict) for v in r.verdicts] == [('event_date_field', 'rule', 'mismatch')]


def test_bad_reply_and_errors_fail_open():
    for reply in ('not json at all', json.dumps({'role': 'nonsense'}), json.dumps([1, 2])):
        r = check_step(CARD, SQL, extract_ops(SQL), 'd', 'o', MockLLM(handler=lambda u, s, t, x=reply: x))
        assert r.role == 'unknown' and r.would_warns() == [] and r.error

    def boom(u, s, t): raise RuntimeError('api down')
    r = check_step(CARD, SQL, extract_ops(SQL), 'd', 'o', MockLLM(handler=boom))
    assert r.role == 'unknown' and r.would_warns() == [] and 'RuntimeError' in r.error
    assert check_step(CARD, SQL, extract_ops(SQL), 'd', 'o', None).error == 'no_llm'
    assert check_step(CARD, SQL, extract_ops(SQL), 'd', 'o', mock(MISMATCH), budget_exhausted=True).error == 'budget'


def test_parse_drops_incomplete_and_unknown_verdicts():
    out = {'role': 'build', 'verdicts': [{'field': 'filters', 'item': 9, 'verdict': 'mismatch', 'used': 'a', 'preferred': 'b'},
                                         {'field': 'filters', 'verdict': 'mismatch', 'used': '', 'preferred': 'b'},
                                         {'field': 'nonsense', 'verdict': 'mismatch', 'used': 'a', 'preferred': 'b'},
                                         {'field': 'ranking', 'verdict': 'unclear'}]}
    r = parse_reply(out, CARD)
    assert [(v.field, v.item) for v in r.verdicts] == [('filters', None)]     # item 9 is out of range -> None


def V(field, item=None): return Verdict2(field, item, 'mismatch', 'llm', 'used', 'pref', 'why')


def test_state_one_message_per_step_keys_and_cap(tmp_path):
    s = warn2.WarnState2(tmp_path / 'state.json')
    first = s.select([V('filters', 0), V('population'), V('ranking')])
    assert [warn2.key(v) for v in first] == [['filters', '0'], ['population', '']]      # at most two fields per message
    s.mark(first)
    assert s.select([V('filters', 0), V('population')]) == []                            # both keys already delivered
    assert [warn2.key(v) for v in s.select([V('filters', 1)])] == [['filters', '1']]     # another card item is new
    s.mark([V('filters', 1)]); s.mark([V('ranking')])
    assert s.select([V('aggregate')]) == []                                              # three messages delivered
    assert json.loads((tmp_path / 'state.json').read_text())['delivered_count'] == 3


def test_simulate_matches_state_rules():
    got = warn2.simulate([[V('filters', 0), V('filters', 0)], [V('filters', 0)], [V('ranking')], [V('aggregate')], [V('population')]])
    assert [len(x) for x in got] == [1, 0, 1, 1, 0]


def test_texts_carry_no_answer_format_instruction():
    m = warn2.render('M', 4, [V('filters', 0), V('ranking')]); g = warn2.render('G', 4, [V('filters', 0)])
    for t in (m, g): assert 'single value' not in t and 'last line' not in t and t.startswith('CHECK (step 4)')
    assert 'filters' in m and 'ranking' in m and 'filters' not in g
    assert 'checker can be wrong' in warn2.FOOTER and 'one final answer' in warn2.FOOTER


def test_no_benchmark_names_in_prompt_and_texts():
    names = ['imdb', 'yelp', 'crmarenapro', 'usaspending', 'PATENTS', 'PANCANCER', 'stockmarket', 'googlelocal', 'civic', 'cve',
             'agnews', 'krama', 'music_brainz', 'stockindex', 'bookreview', 'GITHUB_REPOS', 'DEPS_DEV']
    text = (check2.SYSTEM + check2.EXAMPLE + step_prompt({'status': 'ok'}, '', [], '', '') + warn2.M_FIRST + warn2.M_MORE + warn2.G_TEXT + warn2.FOOTER).lower()
    assert not [n for n in names if n.lower() in text]


# ------------------------------------------------------------------ hook

def folder(tmp_path):
    f = tmp_path / 'trial1' / 'runs' / 'toy' / 'query1'
    (f / 'work').mkdir(parents=True); (f / 'card.json').write_text(json.dumps(CARD))
    return f


def bash(cmd, i=1, description='Count shipped EU orders'):
    return json.dumps({'session_id': 's', 'hook_event_name': 'PostToolUse', 'tool_name': 'Bash',
                       'tool_input': {'command': cmd, 'description': description},
                       'tool_response': {'stdout': '42', 'stderr': '', 'interrupted': False}, 'tool_use_id': f'toolu_{i}'})


def run_hook(f, condition, stdin, reply=None, extra=()):
    env = dict(os.environ, DABCHECK_MIDRUN_FAKE_LLM='1')
    env.pop('ANTHROPIC_API_KEY', None)
    if reply is not None: env['DABCHECK_MIDRUN_FAKE_REPLY'] = json.dumps(reply)
    return subprocess.run([sys.executable, '-I', str(HOOK), '--folder', str(f), '--condition', condition, '--model', MODEL, *extra],
                          input=stdin, capture_output=True, text=True, env=env, timeout=60, cwd='/')


def log(f): return [json.loads(l) for l in (f / 'midrun_checks.jsonl').read_text().splitlines()]


def test_hook_v2_delivers_one_message_in_M_and_none_in_B(tmp_path):
    for cond, expect in (('M', True), ('G', True), ('B', False)):
        f = folder(tmp_path / cond)
        r = run_hook(f, cond, bash(SQL), MISMATCH, ['--checker', '2'])
        assert r.returncode == 0
        rows = log(f)
        assert rows[-1]['checker_version'] == 2 and rows[-1]['role'] == 'answer' and rows[-1]['would_warn'] is True
        assert rows[-1]['delivered'] is expect and bool(r.stdout.strip()) is expect
        if expect:
            text = json.loads(r.stdout)['hookSpecificOutput']['additionalContext']
            assert text.startswith('CHECK (step 1)') and 'single value' not in text
            assert ('status = created' in text) is (cond == 'M')


def test_hook_v2_same_key_is_not_delivered_twice(tmp_path):
    f = folder(tmp_path)
    assert run_hook(f, 'M', bash(SQL, 1), MISMATCH, ['--checker', '2']).stdout.strip()
    assert run_hook(f, 'M', bash(SQL, 2), MISMATCH, ['--checker', '2']).stdout.strip() == ''
    rows = log(f)
    assert [r['would_warn'] for r in rows] == [True, True] and [r['delivered'] for r in rows] == [True, False]


def test_hook_v2_explore_and_bad_reply_are_silent_and_exit_0(tmp_path):
    for i, reply in enumerate((dict(MISMATCH, role='explore'), {'verdict': 'unclear'}, None)):
        f = folder(tmp_path / str(i))
        r = run_hook(f, 'M', bash(SQL), reply, ['--checker', '2'])
        assert r.returncode == 0 and r.stdout == '' and log(f)[-1]['would_warn'] is False


def test_hook_default_checker_is_v1(tmp_path):
    f = folder(tmp_path)
    r = run_hook(f, 'M', bash(SQL), None)
    assert r.returncode == 0 and all('checker_version' not in row for row in log(f))


# ------------------------------------------------------------------ replay

def test_replay_uses_description_and_output_and_simulates_delivery(tmp_path):
    ev = tmp_path / 'events.jsonl'
    lines = []
    for i in (1, 2):
        lines.append({'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': f't{i}', 'name': 'Bash',
                                                                    'input': {'command': SQL, 'description': f'Step {i} description'}}]}})
        lines.append({'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': f't{i}', 'content': f'OUTPUT-{i}'}]}})
    ev.write_text('\n'.join(json.dumps(x) for x in lines))
    llm = mock(MISMATCH)
    rows = replay_run(ev, CARD, llm)
    assert [r['would_warn'] for r in rows] == [True, True] and [r['delivered'] for r in rows] == [True, False]
    assert 'Step 1 description' in llm.log[0]['user'] and 'OUTPUT-1' in llm.log[0]['user'] and 'OUTPUT-2' in llm.log[1]['user']
    assert replay_run(ev, {'status': 'failed'}, llm)[0]['unchecked'] == 'card_empty'
