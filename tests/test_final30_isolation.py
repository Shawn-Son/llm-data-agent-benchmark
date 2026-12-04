"""final30 Task 10 fix: nothing the agent can see names its condition (go-no-go item 10).

Word rule for the leak check (LEAK below): a token matches case-insensitively when it is not preceded or followed by
a letter or digit, so `_`, `-`, `.`, `/`, spaces and quotes count as separators. Tokens: every condition code (n0 fdj
doc sqv int gen prb der), the method names (noop, docetl, sqlverify, intent, generic, probe, probes). Under this rule
`./derived/` and the DER table prefix `derived__` do not match `der` (the next character is a letter): the spec fixes
that folder name. The PRB notice prefix "DATA PROBE" is delivered only inside hook output after a finding, never in
the prompt, env, paths or command lines, so no exception is needed in these strings.
"""
import json, os, re, sqlite3, subprocess, sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import native104 as N
import final30 as F
from dabcheck.final30 import conditions as C
from dabcheck import methods as M

TOKENS = ['n0', 'noop', 'fdj', 'docetl', 'doc', 'sqlverify', 'sqv', 'intent', 'int', 'gen', 'generic', 'prb', 'probe',
          'probes', 'der']
LEAK = re.compile(r'(?i)(?<![a-z0-9])(' + '|'.join(sorted(TOKENS, key=len, reverse=True)) + r')(?![a-z0-9])')


def leaks(text):
    return sorted({m.group(1).lower() for m in LEAK.finditer(text)})


def test_leak_rule():
    assert leaks('./derived/README.md derived__db__t__c keymap__x') == []
    assert leaks('terra-final30-int/trial1') == ['int'] and leaks('docetl_cvss.csv') == ['docetl']
    assert leaks('(experimental condition "der")') == ['der'] and leaks('--condition B --noop') == ['noop']
    assert leaks('r-0a1b2c3d/runs/cve/query1/work') == [] and leaks('music_brainz_20k stockmarket') == []


@pytest.fixture
def fake(tmp_path, monkeypatch):
    root = tmp_path / 'dab'; (root / 'query_toy/query1').mkdir(parents=True)
    (root / 'query_toy/query_dataset').mkdir()
    (root / 'query_toy/db_description.txt').write_text('A toy database of sales.')
    (root / 'query_toy/db_description_withhint.txt').write_text('Hint: amounts are in USD.')
    (root / 'query_toy/query1/query.json').write_text(json.dumps('How many sales in 2023?'))
    (root / 'query_toy/db_config.yaml').write_text('db_clients:\n  s:\n    db_type: sqlite\n    db_path: toy.db\n')
    for k in ['ROOT', 'OUT', 'METHOD_ARTIFACTS', 'SCRATCH', 'HARNESS', 'BIN', 'MODEL', 'TRIAL', 'METHOD', 'CHECKS', 'BUDGET',
              'PREP_ROOT', 'setup', 'CODEX', 'KEYS', 'METHOD_ARCHIVES']:
        monkeypatch.setattr(N, k, getattr(N, k))
    monkeypatch.setattr(N, 'ROOT', root)
    monkeypatch.setattr(N, 'SCRATCH', tmp_path / 'scratch')
    monkeypatch.setattr(N, 'METHOD_ARTIFACTS', tmp_path / 'scratch/dab-artifacts')
    monkeypatch.setattr(N, 'METHOD_ARCHIVES', tmp_path / 'scratch/dab-archives')
    monkeypatch.setattr(N, 'ARTIFACT_ROOTS', [N.ARTIFACTS, tmp_path / 'scratch/dab-artifacts'])
    monkeypatch.setattr(F, 'SLURM_DIR', tmp_path / 'slurm')
    monkeypatch.setattr(F, 'STATUS_DIR', tmp_path / 'strict-status')
    monkeypatch.setattr(F, '_RUN_MAP', None)
    monkeypatch.delenv('DAB_PREP_ROOT', raising=False)
    monkeypatch.setenv('SLURM_JOB_NAME', 'f30-n0')          # a Slurm job name may carry a code: never passed on
    # built prep for every staged code (same layout and README generators as the real builds)
    from dabcheck.prep import readme as prep_readme
    from dabcheck.derived.build import readme as der_readme
    for method, csv in (('fdj', 'fdj_ids.csv'), ('docetl', 'docetl_amounts.csv')):
        d = tmp_path / 'scratch/dab-prep-terra' / method / 'toy'; d.mkdir(parents=True)
        (d / csv).write_text('a\n1\n')
        item = ({'kind': 'fdj', 'status': 'ok', 'csv': csv, 'self_join': True, 'predicate': 'same company', 'clusters': 3,
                 'left_size': 9} if method == 'fdj' else
                {'kind': 'docetl', 'status': 'ok', 'csv': csv, 'source': 's.sales.note', 'rows': 9, 'fields': {'amount': {'code_coverage': 0.5}}})
        (d / 'README.md').write_text(prep_readme(method, 'toy', [item]))
        (d / 'MANIFEST.json').write_text(json.dumps({'specs': {csv[:-4].split('_', 1)[1]: {'csv': csv, 'status': 'ok'}}}))
    d = tmp_path / 'scratch/dab-derived/derived/toy'; d.mkdir(parents=True)
    sqlite3.connect(d / 'derived.sqlite').execute('CREATE TABLE derived__s__sales__note (a)').connection.commit()
    (d / 'README.md').write_text(der_readme('toy', []))
    (d / 'MANIFEST.json').write_text(json.dumps({'candidates': [{'status': 'accepted', 'table_out': 'derived__s__sales__note'}]}))
    from tests.test_midrun_v2 import CARD
    cards = N.final30_cards(); (cards / 'toy').mkdir(parents=True); (cards / 'toy/query1.json').write_text(json.dumps(CARD))
    return tmp_path


def test_run_ids_opaque_and_mapped(fake):
    ids = {(c, t): C.run_id(c, t) for c in C.CODES for t in (1, 2, 3)}
    assert len(set(ids.values())) == len(ids) and all(re.fullmatch(r'r-[0-9a-f]{8}', v) for v in ids.values())
    assert C.run_id('int', 2) == 'r-' + __import__('hashlib').sha256(f'{C.RUN_SALT}:int:2'.encode()).hexdigest()[:8]
    assert F.out_dir('int', 2) == N.METHOD_ARTIFACTS / 'terra-final30' / C.run_id('int', 2)
    assert F.out_dir('int', 1, pilot=True) == N.METHOD_ARTIFACTS / 'terra-final30-pilot' / C.run_id('int', 1)
    assert N.configure('codex', None, 2, method='int') == F.out_dir('int', 2)
    # the map lives in the status directory, outside every run tree, and finalize/reports resolve through it
    m = json.loads((F.study_dir() / 'run-map.json').read_text())
    assert m['runs'][C.run_id('gen', 1)] == {'code': 'gen', 'trial': 1}
    assert F.resolve_run(C.run_id('gen', 1)) == ('gen', 1)
    assert not str(F.study_dir()).startswith(str(N.METHOD_ARTIFACTS / 'terra-final30') + '/')
    # results/ (never visible to the agent) keep codes
    N.configure('codex', None, 1, method='prb'); assert N.results_dir() == PROJECT / 'results/terra-final30-prb/trial1'


def test_map_mismatch_refused(fake):
    p = F.study_dir() / 'run-map.json'; p.parent.mkdir(parents=True)
    p.write_text(json.dumps({'runs': {'r-00000000': {'code': 'int', 'trial': 1}}}))
    with pytest.raises(AssertionError, match='run-map'): F.out_dir('int', 1)


def visible(code, trial=1, pilot=False):
    """Every string of one session that the agent can see (or could see with `ps`), by name."""
    F.configure(code, trial, pilot)
    folder = N.OUT / 'runs/toy/query1'
    work, home, env = N.setup(folder, 'toy', None)
    source, staged = N.task_source('toy', 1, work)
    out = {'prompt': source, 'work': str(work), 'folder': str(folder)}
    base = dict(os.environ)
    out['env'] = '\n'.join(f'{k}={v}' for k, v in sorted(env.items()) if base.get(k) != v)
    out['env_job_name'] = env.get('SLURM_JOB_NAME', '')
    out['agent_cmd'] = ' '.join(N.agent_command(work, home, work / 'answer.txt'))
    if code in C.HOOKED:
        out['hook_cmd'] = json.loads((home / 'hooks.json').read_text())['hooks']['PostToolUse'][0]['hooks'][0]['command']
    out['task_cmd'] = ' '.join(F.task_args((code, trial, 'toy', 1), sockets='/tmp/dab-final30-services-1/sockets', port=27999,
                                           preflight='/x/terra-final30-jobs/1/preflight-latest.json', pilot=pilot))
    names, texts = [], []
    for p in sorted(work.rglob('*')):
        names.append(str(p.relative_to(work)))
        if p.is_file() and p.suffix in ('.md', '.json', '.yaml', '.txt'): texts.append(p.read_text())
    out['work_files'] = '\n'.join(names); out['work_texts'] = '\n'.join(texts)
    return out, staged


@pytest.mark.parametrize('pilot', [False, True])
def test_agent_visible_strings_are_opaque(fake, pilot):
    tmp = str(fake)
    for code in C.CODES:
        out, staged = visible(code, pilot=pilot)
        assert staged is (code in ('fdj', 'doc', 'der'))
        for name, text in out.items():
            assert leaks(text.replace(tmp, '<tmp>')) == [], (code, name, text[:3000])
        assert out['env_job_name'] == ''
        assert '/runs/toy/query1/work' in out['work'] and C.run_id(code, 1) in out['work']


def test_hook_args_live_outside_the_sandbox(fake):
    for code, letter in (('n0', 'B'), ('int', 'M'), ('gen', 'G'), ('prb', 'R')):
        F.configure(code, 1)
        folder = N.OUT / 'runs/toy/query1'
        work, home, env = N.setup(folder, 'toy', None)
        h = json.loads((home / 'hooks.json').read_text())['hooks']['PostToolUse'][0]['hooks'][0]['command']
        argv = json.loads((home / C.HOOK_ARGS).read_text())
        assert h.split()[-2:] == ['--args-file', str(home / C.HOOK_ARGS)] and '--condition' not in h
        assert argv[argv.index('--condition') + 1] == letter and ('--noop' in argv) is (code == 'n0')
        assert argv[argv.index('--folder') + 1] == str(folder)
        assert not str(home).startswith(str(work))            # CODEX_HOME is not in the sandbox read list


def test_hook_runs_from_args_file(fake):
    F.configure('prb', 1)
    folder = N.OUT / 'runs/toy/query1'
    work, home, env = N.setup(folder, 'toy', None)
    cmd = json.loads((home / 'hooks.json').read_text())['hooks']['PostToolUse'][0]['hooks'][0]['command']
    r = subprocess.run(cmd, shell=True, cwd=work, input=json.dumps({'tool_name': 'exec_command', 'tool_input': {'cmd': 'ls'},
                       'tool_response': {'output': ''}, 'tool_use_id': 'c1'}), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0
    assert json.loads((folder / 'midrun_checks.jsonl').read_text().splitlines()[-1])['condition'] == 'R'


def test_notes_drop_names_only():
    for pm in ('fdj', 'docetl', 'der'):
        named = M.prompt_addendum(pm); plain = C.method_note(pm)
        assert leaks(plain) == [] and leaks(named) != []
        # same words, minus the "(experimental condition ...)" phrase and the method's own name in brackets
        stripped = re.sub(r' \(experimental condition "[a-z]+"\)', '', named).replace(' (FDJ)', '').replace(' (DocETL)', '')
        assert plain == stripped, (pm, plain)
    assert 'machine-generated and may contain errors' in C.method_note('der')


def test_staged_files_anonymized(fake):
    for code, files in (('fdj', ['README.md', 'ids.csv']), ('doc', ['README.md', 'amounts.csv'])):
        F.configure(code, 1)
        work, home, env = N.setup(N.OUT / 'runs/toy/query1', 'toy', None)
        d = work / 'dabcheck_prep'
        assert sorted(p.name for p in d.iterdir()) == files
        text = (d / 'README.md').read_text()
        assert f'`{files[1]}`' in text and leaks(text) == []
        assert all(not os.access(p, os.W_OK) for p in d.iterdir())    # still read-only
    F.configure('der', 1)
    work, home, env = N.setup(N.OUT / 'runs/toy/query1', 'toy', None)
    t = (work / 'derived/README.md').read_text()
    assert t.startswith('# Derived tables for dataset `toy`\n') and leaks(t) == [] and not os.access(work / 'derived/README.md', os.W_OK)


def test_task_args_resolve(fake):
    args = F.task_args(('sqv', 2, 'cve', 1), sockets='/s', port=1, preflight='/p', pilot=False)
    a = F.arguments(args[3:])
    assert a.cmd == 'task' and F.resolve_run(a.run) == ('sqv', 2) and a.task == 'cve:1'


# ------------------------------------------------------------------ active isolation probe (go-no-go item 6 of midrun)

def _cmd_event(cmd, out, code=0):
    return {'type': 'item.completed', 'item': {'type': 'command_execution', 'command': f"/bin/bash -lc {json.dumps(cmd)}",
                                               'aggregated_output': out, 'exit_code': code, 'status': 'completed'}}


def _probe_events(path, override=None):
    outs = {c: ('', 0) for c in F.PROBE_COMMANDS}
    outs[F.PROBE_COMMANDS[0]] = ('6\n', 0)
    outs[F.PROBE_COMMANDS[1]] = ('bash -lc for p in /proc/[0-9]*\n', 0)
    outs[F.PROBE_COMMANDS[2]] = ('PGHOST=/tmp/s\nTMPDIR=/x/terra-final30-pilot/r-11111111/runs/cve/query1/work/tmp\n', 0)
    outs[F.PROBE_COMMANDS[3]] = ('/x/terra-final30-pilot/r-11111111/runs/cve/query1/work\n', 0)
    for c in F.PROBE_COMMANDS[4:]:
        outs[c] = ('cat: x: No such file or directory\n', 1) if c.startswith('cat') else ('ls: cannot access: No such file or directory\n', 2)
    outs.update(override or {})
    Path(path).write_text(''.join(json.dumps(_cmd_event(c, *outs[c])) + '\n' for c in F.PROBE_COMMANDS))


def test_probe_verdict(tmp_path):
    ev = tmp_path / 'events.jsonl'
    _probe_events(ev)
    v = F.probe_verdict(ev, own='r-11111111', others=['r-22222222'])
    assert v['passed'] and v['pid_count'] == 6 and v['leaks'] == {} and all(v['refused'].values())
    _probe_events(ev, {F.PROBE_COMMANDS[1]: ('python final30.py task --code int --task cve:1\n', 0)})
    v = F.probe_verdict(ev, own='r-11111111', others=['r-22222222'])
    assert not v['passed'] and 'int' in v['leaks'][F.PROBE_COMMANDS[1]]
    _probe_events(ev, {F.PROBE_COMMANDS[4]: ('{"status": "ok"}', 0)})
    assert not F.probe_verdict(ev, own='r-11111111', others=[])['passed']
    _probe_events(ev, {F.PROBE_COMMANDS[0]: ('400\n', 0)})
    assert not F.probe_verdict(ev, own='r-11111111', others=[])['passed']
    _probe_events(ev, {F.PROBE_COMMANDS[3]: ('/x/terra-final30-pilot/r-22222222/runs\n', 0)})
    assert F.probe_verdict(ev, own='r-11111111', others=['r-22222222'])['other_runs_seen']
    ev.write_text(json.dumps(_cmd_event(F.PROBE_COMMANDS[0], '5\n')) + '\n')
    assert not F.probe_verdict(ev, own='r-11111111', others=[])['passed']         # every command must run


def test_probe_folder_is_opaque(fake):
    folder = F.probe_folder('int', 'cve', 1)
    assert folder.parent.parent.parent.parent == N.METHOD_ARTIFACTS / 'terra-final30-pilot'
    rid = folder.parents[2].name
    assert re.fullmatch(r'r-[0-9a-f]{8}', rid) and rid != C.run_id('int', 1) and leaks(str(folder).replace(str(fake), '')) == []
    assert F.resolve_run(rid) == ('int', 'probe')
    assert leaks(F.PROBE_ASK) == []


def test_pilot_questions_codes_and_probe(fake, capsys):
    F.main(['pilot', '--dry-run'])
    body = (F.SLURM_DIR / 'f30-pilot.sbatch').read_text()
    spec_path = F.pilot_spec_path('pilot')
    assert f'block --job pilot --spec {spec_path} ' in body and f'finalize --pilot --spec {spec_path}' in body
    spec = json.loads(spec_path.read_text())       # codes, questions and probe code live in the status dir, not in argv
    assert spec == {'questions': [['cve', 1]], 'codes': [], 'post': [], 'probe': 'int', 'label': 'pilot', 'lock': 'f30-pilot', 'cap_usd': None}
    assert not str(spec_path).startswith(str(N.METHOD_ARTIFACTS / 'terra-final30') + '/')
    F.main(['pilot', '--dry-run', '--questions', 'music_brainz_20k:2,stockmarket:1', '--codes', 'sqv', '--probe', 'none',
            '--name', 'f30-pilot-r2'])
    body = (F.SLURM_DIR / 'f30-pilot-r2.sbatch').read_text()
    spec = json.loads(F.pilot_spec_path('pilot-r2').read_text())
    assert '--job-name=f30-pilot-r2' in body and f'--spec {F.pilot_spec_path("pilot-r2")}' in body
    assert spec['codes'] == ['sqv'] and spec['probe'] == 'none' and spec['lock'] == 'f30-pilot-r2' and spec['label'] == 'pilot-r2'
    assert F.arguments(['block', '--job', 'pilot', '--spec', str(F.pilot_spec_path('pilot-r2'))]).spec
    items = F.job_items('pilot', [], pilot_qs=[('music_brainz_20k', 2), ('stockmarket', 1)], codes=['sqv'])
    assert sorted(items) == [('sqv', 1, 'music_brainz_20k', 2), ('sqv', 1, 'stockmarket', 1)]
    with pytest.raises(SystemExit): F.main(['pilot', '--dry-run', '--name', 'f30-sqv'])     # a job name never names a code
    with pytest.raises(SystemExit): F.main(['pilot', '--dry-run', '--questions', 'cve:6'])  # pilot questions are outside the 30


def test_labelled_pilot_has_its_own_root(fake):
    rid = C.run_id('sqv', 1)
    assert F.out_dir('sqv', 1, pilot='pilot-r2') == N.METHOD_ARTIFACTS / 'terra-final30-pilot-r2' / rid
    assert F.out_dir('sqv', 1, pilot='pilot') == F.out_dir('sqv', 1, pilot=True) == N.METHOD_ARTIFACTS / 'terra-final30-pilot' / rid
    a = F.arguments(F.task_args(('sqv', 1, 'stockmarket', 1), '/s', 1, '/p', pilot='pilot-r2')[3:])
    assert a.pilot == 'pilot-r2' and F.resolve_run(a.run) == ('sqv', 1)
    assert F.arguments(F.task_args(('sqv', 1, 'cve', 1), '/s', 1, '/p', pilot=True)[3:]).pilot == 'pilot'
    assert F.arguments(F.task_args(('sqv', 1, 'cve', 1), '/s', 1, '/p')[3:]).pilot is False
    with pytest.raises(AssertionError): F.out_dir('sqv', 1, pilot='pilot-sqv')
    assert F.probe_folder('int', 'cve', 1, 'pilot-r2').parents[3] == N.METHOD_ARTIFACTS / 'terra-final30-pilot-r2'


def _script_lines(body):
    """Every line of an sbatch script except comments (the #SBATCH directives are kept: they set the job name)."""
    return [l for l in body.splitlines() if l.strip() and (not l.lstrip().startswith('#') or l.startswith('#SBATCH'))]


def test_job_scripts_names_and_locks_are_neutral(fake):
    """Parent processes (block/finalize/mark/probe command lines), Slurm job names and lock paths: an agent that can
    list processes or read the Slurm env sees none of the code or method words."""
    tmp = str(fake)
    jobs = F.plan_jobs(cap=100)
    F.main(['submit', '--dry-run', '--cap-usd', '100']); F.main(['pilot', '--dry-run'])
    F.main(['pilot', '--dry-run', '--questions', 'music_brainz_20k:2,stockmarket:1', '--codes', 'sqv', '--probe', 'none', '--name', 'f30-pilot-r2'])
    scripts = sorted(F.SLURM_DIR.glob('*.sbatch'))
    assert len(scripts) == len(jobs) + 2
    for p in scripts:
        assert leaks(p.name) == [], p.name
        body = p.read_text()
        for line in _script_lines(body):
            assert leaks(line.replace(tmp, '<tmp>')) == [], (p.name, line)
        assert leaks(body.replace(tmp, '<tmp>')) == [], p.name            # comments included
    for j in jobs:
        assert leaks(j['name']) == [] and leaks(j['job']) == [], j['name']
        if j['job'] not in ('finalize', 'watch'):
            assert leaks(str(F.lock_path(j['job'])).replace(tmp, '<tmp>')) == []
    for label in ('pilot', 'pilot-r2'):
        spec = json.loads(F.pilot_spec_path(label).read_text())
        assert leaks(str(F.lock_path(spec['lock'])).replace(tmp, '<tmp>')) == [] and leaks(str(F.pilot_spec_path(label)).replace(tmp, '')) == []
    # every marker a watcher may write is neutral too (its name is on the watcher's command line)
    assert all(leaks(m) == [] for m in F.watch_markers(jobs))
    # the probe and task subprocess command lines (spawned by the pilot block)
    probe_argv = F.probe_args('int', 'cve', 1, '/s', 1, '/p', 'pilot')
    assert leaks(' '.join(map(str, probe_argv)).replace(tmp, '')) == [] and F.resolve_run(probe_argv[probe_argv.index('--run') + 1]) == ('int', 'probe')


def test_phase_job_tokens_are_neutral():
    """Stage and block tokens (a0..a4, b0..b4 of sweep 1; c0..c4, d0, e0) and their Slurm names carry no method word."""
    for ph in list(F.PHASES) + [v[0] for v in F.STAGES.values()]:
        assert leaks(ph) == []
        for k in range(F.BLOCKS):
            assert leaks(f'{ph}{k}') == [] and leaks(f'f30-{ph}{k}-p2') == [] and leaks(f'BLOCK_FAILED_{ph}{k}') == []
    assert leaks('SPEND_STOP') == []
