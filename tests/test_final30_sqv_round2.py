"""final30 Task 10 fix: SQV round 2 under the Codex harness (go-no-go item 9).

A recorded Codex event stream with answer-level SQL goes through the real verify_run (SQL extraction from Codex
command_execution items, the answer-level selection with a stub LLM); the verifier itself is a stub that rejects. The
second `codex exec` must be the same command as round 1, fed the existing round-2 prompt (dabcheck.methods.round2_prompt)
on stdin, and its answer must be the graded one.
"""
import json, shutil, sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import native104 as N
from dabcheck.llm import MockLLM
from dabcheck.methods import round2_prompt
from dabcheck.sqlverify.schema import Schema, Table, Column

FIXTURE = PROJECT / 'tests/fixtures/codex_events_sql.jsonl'
ROUND2_EVENTS = [{'type': 'thread.started', 'thread_id': 't2'},
                 {'type': 'item.completed', 'item': {'type': 'command_execution', 'command': "/bin/bash -lc 'ls'",
                                                     'aggregated_output': 'sales.db\n', 'exit_code': 0, 'status': 'completed'}},
                 {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '57'}},
                 {'type': 'turn.completed', 'usage': {'input_tokens': 200, 'cached_input_tokens': 0, 'output_tokens': 7}}]


@pytest.fixture
def sqv(tmp_path, monkeypatch):
    for k in ['ROOT', 'OUT', 'METHOD_ARTIFACTS', 'SCRATCH', 'HARNESS', 'BIN', 'MODEL', 'TRIAL', 'METHOD', 'CHECKS', 'BUDGET']:
        monkeypatch.setattr(N, k, getattr(N, k))
    monkeypatch.setattr(N, 'METHOD_ARTIFACTS', tmp_path / 'scratch/dab-artifacts')
    N.configure('codex', None, 1, method='sqv')
    assert N.sqlverify_active() and N.HARNESS == 'codex'
    return tmp_path


class FakeCodex:
    """subprocess.Popen stand-in for `codex exec`: records argv and stdin, writes the round's events and answer."""
    calls = []

    def __init__(self, cmd, cwd=None, env=None, stdin=None, stdout=None, stderr=None, text=None, start_new_session=None):
        self.cmd, self.stdout, self.returncode = list(cmd), stdout, None
        FakeCodex.calls.append({'cmd': self.cmd, 'cwd': cwd})

    def communicate(self, source, timeout=None):
        FakeCodex.calls[-1]['stdin'] = source
        for e in ROUND2_EVENTS: self.stdout.write(json.dumps(e) + '\n')
        Path(self.cmd[self.cmd.index('--output-last-message') + 1]).write_text('57')
        self.returncode = 0
        return None, None


def test_codex_round_two_runs_on_rejection_and_is_graded(sqv, monkeypatch):
    folder = N.OUT / 'runs/toy/query1'; work = folder / 'work'; home = folder / 'client'
    work.mkdir(parents=True); home.mkdir()
    shutil.copyfile(FIXTURE, folder / 'events.jsonl')                    # round 1 as Codex recorded it
    answer = work / 'answer.txt'; answer.write_text('42')
    cmd = N.agent_command(work, home, answer)
    assert cmd[cmd.index('exec') + 1] == '--json' and '--dangerously-bypass-hook-trust' not in cmd   # sqv is unhooked

    selected = []
    def llm_reply(user, system, tag):
        assert tag == 'sqlverify.select'; selected.append(user); return json.dumps({'answer_query': True})
    schema = Schema(dialect='sqlite'); schema.tables['sales'] = Table('sales', [Column('amount', 'INTEGER'), Column('region', 'TEXT'),
                                                                                 Column('year', 'INTEGER')])
    monkeypatch.setattr(N, 'verifier', lambda ds: (MockLLM(llm_reply), {'s': schema}))
    monkeypatch.setattr(N, 'question_text', lambda ds, q: 'What was the EU sales total in 2023?')
    verified = []
    def reject(llm, question, sql, sc, **kw):
        verified.append(sql)
        return {'accept': False, 'reasons': ['rt: window'], 'methods': {'rt': {'warnings': ['year filter uses the order year, not the ship year']}}}
    monkeypatch.setattr('dabcheck.sqlverify.verify_sql', reject)
    FakeCodex.calls = []
    monkeypatch.setattr(N.subprocess, 'Popen', FakeCodex)
    grades = []
    def grade(root, ds, q, a):
        grades.append(Path(a).read_text()); return {'status': 'scored', 'passed': Path(a).read_text() == '57'}
    monkeypatch.setattr(N, 'official_grade', grade)

    st, commands = N.stats(folder / 'events.jsonl')
    r1_tokens, r1_commands = st['input_tokens'], len(commands)
    record = {}
    st2, cmds, grading = N.sqlverify_round(folder, work, home, {}, cmd, 'ORIGINAL PROMPT', answer, 'sk-test-key', 'toy', 1, record,
                                           st, commands, {'status': 'scored', 'passed': False})
    # the verifier saw the answer-level SQL from the Codex command_execution item, and rejected it
    assert len(verified) == 1 and 'SUM(amount) FROM sales' in verified[0] and selected
    v = json.loads((folder / 'verify.json').read_text())
    assert v['any_rejected'] and v['queries_checked'] == 1
    # the second codex exec: identical argv, the existing round-2 prompt on stdin
    [call] = FakeCodex.calls
    assert call['cmd'] == cmd and call['cwd'] == work
    expected = round2_prompt('ORIGINAL PROMPT', '42', v)
    assert expected and call['stdin'] == expected == (folder / 'prompt_round2.txt').read_text()
    assert 'year filter uses the order year' in expected and 'An earlier session in this same working directory' in expected
    assert (folder / 'events_round2.jsonl').exists() and not (home / 'auth.json').exists()
    # round 2's answer is the graded one; round 1 is kept on the side
    assert grades == ['57'] and grading['passed'] is True and answer.read_text() == '57'
    assert (folder / 'answer_round1.txt').read_text() == '42' and json.loads((folder / 'grading_round1.json').read_text())['passed'] is False
    assert record['round2_ran'] is True and record['round2_status'] == 'completed' and record['round2_passed'] is True
    assert record['round1_passed'] is False and record['verify_rejected'] is True
    assert st2['input_tokens'] == r1_tokens + 200 and len(cmds) == r1_commands + 1      # both rounds counted


def test_codex_no_round_two_without_rejection(sqv, monkeypatch):
    folder = N.OUT / 'runs/toy/query1'; work = folder / 'work'; home = folder / 'client'
    work.mkdir(parents=True); home.mkdir()
    shutil.copyfile(FIXTURE, folder / 'events.jsonl')
    answer = work / 'answer.txt'; answer.write_text('42')
    schema = Schema(dialect='sqlite'); schema.tables['sales'] = Table('sales', [Column('amount', 'INTEGER')])
    monkeypatch.setattr(N, 'verifier', lambda ds: (MockLLM(lambda u, s, t: json.dumps({'answer_query': True})), {'s': schema}))
    monkeypatch.setattr(N, 'question_text', lambda ds, q: 'Q?')
    monkeypatch.setattr('dabcheck.sqlverify.verify_sql', lambda *a, **k: {'accept': True, 'reasons': [], 'methods': {}})
    FakeCodex.calls = []
    monkeypatch.setattr(N.subprocess, 'Popen', FakeCodex)
    record = {}
    N.sqlverify_round(folder, work, home, {}, N.agent_command(work, home, answer), 'P', answer, 'k', 'toy', 1, record,
                      {}, [], {'status': 'scored', 'passed': False})
    assert FakeCodex.calls == [] and record['round2_ran'] is False and not (folder / 'prompt_round2.txt').exists()
