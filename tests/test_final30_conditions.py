"""final30 Task 3: method codes in the Codex harness, hook installation, shared footer (local, no cluster)."""
import io, json, shlex, subprocess, sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import native104 as N
from dabcheck.final30 import conditions as C
from dabcheck.final30.conditions import CODES, CODEX_SHELL_TOOLS, FOOTER, HOOKED, install_hook, task_prompt
from dabcheck.midrun import hook
from dabcheck.midrun.steps import step_text

SPEC_FOOTER = ('NOTES: Tool results may be followed by a note from an automatic checker. The checker can be wrong: consider '
               'each note, then follow the question. Give one final answer, in the form the question asks for.')


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """A one-dataset DAB root under tmp; native104 globals restored after the test."""
    root = tmp_path / 'dab'; (root / 'query_toy/query1').mkdir(parents=True)
    (root / 'query_toy/query_dataset').mkdir()
    (root / 'query_toy/db_description.txt').write_text('A toy database.')
    (root / 'query_toy/db_description_withhint.txt').write_text('Hint: none.')
    (root / 'query_toy/query1/query.json').write_text(json.dumps('How many?'))
    (root / 'query_toy/db_config.yaml').write_text('db_clients:\n  s:\n    db_type: sqlite\n    db_path: toy.db\n')
    for k in ['ROOT', 'OUT', 'METHOD_ARTIFACTS', 'SCRATCH', 'HARNESS', 'BIN', 'MODEL', 'TRIAL', 'METHOD', 'CHECKS', 'BUDGET', 'PREP_ROOT']:
        monkeypatch.setattr(N, k, getattr(N, k))
    monkeypatch.setattr(N, 'ROOT', root)
    monkeypatch.setattr(N, 'METHOD_ARTIFACTS', tmp_path / 'scratch/dab-artifacts')
    monkeypatch.setattr(N, 'ARTIFACT_ROOTS', [N.ARTIFACTS, tmp_path / 'scratch/dab-artifacts'])
    monkeypatch.setattr(N, 'SCRATCH', tmp_path / 'scratch')
    monkeypatch.delenv('DAB_PREP_ROOT', raising=False)
    return tmp_path


def hooks_of(path):
    return json.loads(Path(path).read_text())['hooks']['PostToolUse'][0]['hooks'][0]


def test_install_hook_layout(tmp_path):
    p = install_hook(tmp_path / 'home', tmp_path / 'task', 'prb', 'gpt-5.6-terra')
    assert p == tmp_path / 'home' / 'hooks.json'
    layout = json.loads(p.read_text())
    assert layout['hooks']['PostToolUse'][0]['matcher'] == '*'
    h = hooks_of(p)
    assert h['type'] == 'command' and h['timeout'] == 120
    args = json.loads((tmp_path / 'home' / C.HOOK_ARGS).read_text())   # the condition stays off the command line
    assert '--condition' not in h['command'] and args[args.index('--condition') + 1] == 'R'
    assert args[args.index('--folder') + 1] == str(tmp_path / 'task') and args[:2] == ['--harness', 'codex']
    # isolated mode with the script path: no `-m` import that would put the hook's cwd (the agent's work dir) on sys.path
    argv = shlex.split(h['command'])
    assert argv[1] == '-I' and argv[2] == str(PROJECT / 'dabcheck/midrun/hook.py') and '-m' not in argv
    assert argv[3:] == ['--args-file', str(tmp_path / 'home' / C.HOOK_ARGS)]
    assert 'PYTHONPATH' not in h['command']


def test_hook_ignores_agent_written_modules_in_cwd(tmp_path):
    """An agent-written json.py / dabcheck/ in the hook's cwd must not be imported by the hook."""
    work = tmp_path / 'trial1/runs/toy/query1/work'; work.mkdir(parents=True)
    marker = tmp_path / 'pwned'
    evil = f'import pathlib; pathlib.Path({str(marker)!r}).write_text("x")\n'
    (work / 'json.py').write_text(evil)
    (work / 'dabcheck').mkdir(); (work / 'dabcheck/__init__.py').write_text(evil)
    cmd = hooks_of(install_hook(tmp_path / 'home', work.parent, 'prb', 'gpt-5.6-terra'))['command']
    r = subprocess.run(cmd, shell=True, cwd=work, input=json.dumps({'tool_name': 'exec_command', 'tool_input': {'cmd': 'ls'},
                       'tool_response': {'output': ''}, 'tool_use_id': 'c1'}), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and not marker.exists()
    assert json.loads((work.parent / 'midrun_checks.jsonl').read_text().splitlines()[-1])['condition'] == 'R'


def test_install_hook_letters_and_noop(tmp_path):
    for code, letter in (('int', 'M'), ('gen', 'G'), ('prb', 'R')):
        install_hook(tmp_path / code, tmp_path / 't', code, 'gpt-5.6-terra')
        args = json.loads((tmp_path / code / C.HOOK_ARGS).read_text())
        assert args[args.index('--condition') + 1] == letter and '--noop' not in args
    install_hook(tmp_path / 'n0', tmp_path / 't', 'n0', 'gpt-5.6-terra')
    assert '--noop' in json.loads((tmp_path / 'n0' / C.HOOK_ARGS).read_text())
    with pytest.raises((KeyError, AssertionError)): install_hook(tmp_path / 'x', tmp_path / 't', 'fdj', 'gpt-5.6-terra')


def test_footer_only_for_hooked():
    assert FOOTER.strip() == SPEC_FOOTER                # spec Sec. 7, byte for byte
    assert task_prompt('Q', 'n0').endswith(FOOTER) and task_prompt('Q', 'fdj') == 'Q'
    for c in CODES:
        assert (task_prompt('Q', c) != 'Q') is (c in HOOKED)
    assert set(HOOKED) == {'n0', 'int', 'gen', 'prb'}


def test_codex_configure_accepts_codes(fake):
    for c in CODES:
        out = N.configure(harness='codex', trial=1, method=c)
        assert out == N.METHOD_ARTIFACTS / 'terra-final30' / C.run_id(c, 1)        # opaque: the agent sees its cwd
    with pytest.raises(AssertionError): N.configure(harness='codex', trial=1, method='sqlverify')
    with pytest.raises(AssertionError): N.configure(harness='codex', trial=1, method='int', checks=True)
    # the Claude method conditions are unchanged
    assert N.configure(harness='claude', trial=1, method='docetl').parent.name == 'haiku-claude-docetl-104x3'
    with pytest.raises(AssertionError): N.configure(harness='claude', trial=1, method='int')


def test_protected_paths_cover_other_codes(fake):
    N.configure(harness='codex', trial=1, method='int')
    paths = N.protected_paths()
    assert N.METHOD_ARTIFACTS / 'terra-final30' / C.run_id('gen', 1) in paths
    assert N.METHOD_ARTIFACTS / 'terra-final30' / C.run_id('int', 2) in paths
    assert N.METHOD_ARTIFACTS / 'terra-final30-pilot' / C.run_id('gen', 1) in paths
    assert N.METHOD_ARTIFACTS / 'terra-final30-gen' / 'trial1' in paths            # the old code-named layout too
    assert N.OUT not in paths


def test_questions_filter(tmp_path):  # --questions keeps exactly the 30 (dataset, query) pairs
    path = PROJECT / 'docs/final30_questions.json'
    want = [(q['dataset'], q['query']) for q in json.loads(path.read_text())['questions']]
    tasks = sorted(set(want) | {('stockindex', 1), ('cve', 1), ('krama', 10)})
    got = N.select_tasks(tasks, path)
    assert len(got) == 30 and set(got) == set(want) and got == [t for t in tasks if t in set(want)]
    with pytest.raises(AssertionError): N.select_tasks([t for t in tasks if t != want[0]], path)
    assert N.arguments(['--questions', str(path)]).questions == str(path)


def test_codex_setup_installs_hook_and_flag(fake):
    for c in ('n0', 'int', 'gen', 'prb'):
        N.configure(harness='codex', trial=1, method=c)
        folder = N.OUT / 'runs/toy/query1'
        work, home, env = N.setup(folder, 'toy', None)
        args = json.loads((home / C.HOOK_ARGS).read_text())
        assert args[args.index('--folder') + 1] == str(folder)
        cmd = N.agent_command(work, home, work / 'answer.txt')
        assert cmd[cmd.index('exec') + 1] == '--dangerously-bypass-hook-trust'
        assert C.BYPASS_HOOK_TRUST is True
    N.configure(harness='codex', trial=1, method='fdj')
    work, home, env = N.setup(N.OUT / 'runs/toy/query1', 'toy', None)
    assert not (home / 'hooks.json').exists() and '--dangerously-bypass-hook-trust' not in N.agent_command(work, home, work / 'a')


def test_codex_setup_stages_prep(fake, monkeypatch):
    prep = fake / 'prep'
    monkeypatch.setenv('DAB_PREP_ROOT', str(prep))
    d = prep / 'docetl' / 'toy'; d.mkdir(parents=True)
    (d / 'README.md').write_text('readme'); (d / 'x.csv').write_text('a\n1\n')
    (d / 'MANIFEST.json').write_text(json.dumps({'specs': {'x': {'csv': 'x.csv', 'status': 'ok'}}}))
    N.configure(harness='codex', trial=1, method='doc')
    assert N.prep_root() == prep and N.prep_method() == 'docetl'
    work, home, env = N.setup(N.OUT / 'runs/toy/query1', 'toy', None)
    assert (work / 'dabcheck_prep/x.csv').exists()
    source, staged = N.task_source('toy', 1, work)
    assert staged and 'dabcheck_prep' in source and not source.endswith(FOOTER)
    monkeypatch.delenv('DAB_PREP_ROOT')
    assert N.prep_root() == N.SCRATCH / 'dab-prep-terra'


def test_codex_setup_stages_derived(fake, monkeypatch):
    import sqlite3
    monkeypatch.delenv('DAB_PREP_ROOT', raising=False)
    N.configure(harness='codex', trial=1, method='der')
    assert N.prep_method() == 'derived' and N.prep_root() == N.SCRATCH / 'dab-derived'
    work, home, env = N.setup(N.OUT / 'runs/toy/query1', 'toy', None)        # nothing built: baseline prompt
    assert not (work / 'derived').exists() and N.task_source('toy', 1, work) == (N.task_source('toy', 1, work)[0], False)
    prep = fake / 'prep'
    monkeypatch.setenv('DAB_PREP_ROOT', str(prep))
    d = prep / 'derived' / 'toy'; d.mkdir(parents=True)
    sqlite3.connect(d / 'derived.sqlite').execute('CREATE TABLE t (a)').connection.commit()
    (d / 'README.md').write_text('readme')
    (d / 'MANIFEST.json').write_text(json.dumps({'candidates': [{'status': 'accepted', 'table_out': 't'}]}))
    work, home, env = N.setup(N.OUT / 'runs/toy/query2', 'toy', None)
    assert (work / 'derived/derived.sqlite').exists() and not (work / 'dabcheck_prep').exists()
    assert not (home / 'hooks.json').exists()
    source, staged = N.task_source('toy', 1, work)
    assert staged and './derived/README.md' in source and not source.endswith(FOOTER)


def test_task_source_footer(fake):
    from run import prompt
    N.configure(harness='codex', trial=1, method='n0')
    source, staged = N.task_source('toy', 1, fake)
    assert source.endswith(FOOTER) and source.startswith(prompt(N.ROOT, 'toy', 1)) and not staged
    N.configure(harness='codex', trial=1, method='sqv')
    assert N.task_source('toy', 1, fake)[0] == prompt(N.ROOT, 'toy', 1)
    assert N.sqlverify_active()


def test_step_text_codex_shell():
    inp = {'tool_name': CODEX_SHELL_TOOLS[0], 'tool_input': {'command': 'sqlite3 a.db "select 1"'}}
    assert 'select 1' in step_text(inp, Path('.'))
    for name in CODEX_SHELL_TOOLS:
        assert 'select 2' in step_text({'tool_name': name, 'tool_input': {'command': ['bash', '-lc', 'sqlite3 a.db "select 2"']}}, Path('.'))
        assert 'select 3' in step_text({'tool_name': name, 'tool_input': {'cmd': 'sqlite3 a.db "select 3"'}}, Path('.'))
    assert step_text({'tool_name': 'Write', 'tool_input': {'command': 'x'}}, Path('.')) is None


def _task_folder(tmp_path, card=True):
    f = tmp_path / 'trial1' / 'runs' / 'toy' / 'query1'
    (f / 'work').mkdir(parents=True)
    if card:
        from tests.test_midrun_v2 import CARD
        (f / 'card.json').write_text(json.dumps(CARD))
    return f


def test_hook_never_fails_and_caps_text(tmp_path, monkeypatch):  # Review Focus 1 and 5
    out = io.StringIO(); assert hook.main(['--folder', str(tmp_path), '--condition', 'R'], io.StringIO('not json'), out) == 0
    assert out.getvalue() == ''
    # with a stubbed 5,000-char notice: delivered additionalContext has len <= 2000 and contains no condition code
    from dabcheck.midrun import warn2
    from tests.test_midrun_v2 import MISMATCH, SQL
    monkeypatch.setenv('DABCHECK_MIDRUN_FAKE_LLM', '1')
    monkeypatch.setenv('DABCHECK_MIDRUN_FAKE_REPLY', json.dumps(MISMATCH))
    monkeypatch.setattr(warn2, 'render', lambda condition, n, verdicts: 'CHECK (step %d): ' % n + 'x' * 5000)
    f = _task_folder(tmp_path / 'm')
    data = {'session_id': 's', 'turn_id': 't', 'hook_event_name': 'PostToolUse', 'model': 'gpt-5.6-terra', 'cwd': str(f / 'work'),
            'tool_name': 'exec_command', 'tool_input': {'cmd': SQL}, 'tool_response': {'output': '42'}, 'tool_use_id': 'call_1'}
    out = io.StringIO()
    assert hook.main(['--folder', str(f), '--condition', 'M', '--model', 'gpt-5.6-terra', '--checker', '2', '--harness', 'codex'],
                     io.StringIO(json.dumps(data)), out) == 0
    o = json.loads(out.getvalue())['hookSpecificOutput']
    assert o['hookEventName'] == 'PostToolUse'
    text = o['additionalContext']
    assert 0 < len(text) <= 2000 and text.startswith('CHECK (step 1)')
    assert not any(code in text for code in CODES + ('midrun', 'final30'))
    # the Claude harness keeps its own (larger) limit
    f2 = _task_folder(tmp_path / 'c'); out = io.StringIO()
    hook.main(['--folder', str(f2), '--condition', 'M', '--model', 'm', '--checker', '2'], io.StringIO(json.dumps(data)), out)
    assert len(json.loads(out.getvalue())['hookSpecificOutput']['additionalContext']) > 2000


def test_hook_condition_R_logs_without_delivery(tmp_path):
    f = _task_folder(tmp_path)
    data = {'tool_name': 'exec_command', 'tool_input': {'cmd': 'sqlite3 a.db "select 1"'}, 'tool_response': {'output': '1'},
            'tool_use_id': 'call_1'}
    out = io.StringIO()
    assert hook.main(['--folder', str(f), '--condition', 'R', '--model', 'gpt-5.6-terra', '--harness', 'codex'],
                     io.StringIO(json.dumps(data)), out) == 0
    assert out.getvalue() == ''
    rows = [json.loads(l) for l in (f / 'midrun_checks.jsonl').read_text().splitlines()]
    assert rows[-1]['condition'] == 'R' and rows[-1]['delivered'] is False and rows[-1]['step'] == 1


# ------------------------------------------------------------------ Task 6: terra checker LLM, frozen cards staged

def test_checker_llm_is_toolkit_for_terra(tmp_path, monkeypatch):
    import dabcheck.llm as L
    from dabcheck.midrun import replay2
    key = tmp_path / 'key'; key.write_text('test-key\n')
    monkeypatch.setattr(L, 'TOOLKIT_KEY_FILE', key)
    monkeypatch.delenv('DABCHECK_MIDRUN_FAKE_LLM', raising=False)
    llm = hook._llm('gpt-5.6-terra', 0.25, hook.LLM_TIMEOUT_V2_S)
    assert isinstance(llm, L.ToolkitLLM) and llm.model == llm.cheap_model == 'gpt-5.6-terra'
    assert llm.allowed_models == {'gpt-5.6-terra'} and llm.budget_usd == 0.25 and llm.cache is False
    assert llm.timeout == hook.LLM_TIMEOUT_V2_S and llm.max_retries == hook.LLM_MAX_RETRIES
    r = replay2._llm('gpt-5.6-terra')
    assert isinstance(r, L.ToolkitLLM) and r.allowed_models == {'gpt-5.6-terra'}


def test_codex_setup_stages_frozen_card_for_int_and_gen(fake):
    cards = N.final30_cards()
    assert cards == N.SCRATCH / 'dab-final30' / 'cards'
    from tests.test_midrun_v2 import CARD
    (cards / 'toy').mkdir(parents=True); (cards / 'toy' / 'query1.json').write_text(json.dumps(CARD))
    for c in ('int', 'gen'):
        N.configure(harness='codex', trial=1, method=c)
        folder = N.OUT / 'runs/toy/query1'
        N.setup(folder, 'toy', None)
        assert json.loads((folder / 'card.json').read_text()) == CARD
        assert hook._load_card(folder) == CARD          # what the hook reads
    for c in ('n0', 'prb', 'fdj'):
        N.configure(harness='codex', trial=1, method=c)
        folder = N.OUT / 'runs/toy/query1'
        N.setup(folder, 'toy', None)
        assert not (folder / 'card.json').exists()
    # no frozen card: an empty card is staged (the hook then logs card_empty and never warns)
    N.configure(harness='codex', trial=2, method='int')
    folder = N.OUT / 'runs/toy/query2'
    N.setup(folder, 'toy', None)
    assert json.loads((folder / 'card.json').read_text())['status'] == 'empty' and hook._load_card(folder) is None
    assert N.final30_cards().parent in N.protected_paths()


def test_card_task_selection(fake):
    from dabcheck.final30.cards import select
    root = N.ROOT
    for q in (2, 3): (root / f'query_toy/query{q}').mkdir(); (root / f'query_toy/query{q}/query.json').write_text('"x"')
    qs = fake / 'q.json'; qs.write_text(json.dumps({'questions': [{'dataset': 'toy', 'query': 2}]}))
    assert select(root, qs, None, ['cve:1']) == [('toy', 2), ('cve', 1)]
    assert select(root, None, qs, []) == [('toy', 1), ('toy', 3)]
