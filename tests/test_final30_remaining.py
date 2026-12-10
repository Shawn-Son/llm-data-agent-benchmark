"""final30 remaining runs (docs/final30/remaining-runs.md): plugin cleanup, base run, SQV post-step, reach sets, stages."""
import json, os, shutil, sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import native104 as N
import final30 as F
from dabcheck.final30 import conditions as C
from dabcheck.methods import round2_prompt
from dabcheck.llm import MockLLM, NOMINAL_PRICE
from dabcheck.sqlverify.schema import Schema, Table, Column
from tests.test_final30_isolation import fake, leaks  # noqa: F401  (fixture: toy DAB root, toy prep for fdj/doc/der)

QS = [(q['dataset'], int(q['query'])) for q in json.loads((PROJECT / 'docs/final30_questions.json').read_text())['questions']]
FIXTURE = PROJECT / 'tests/fixtures/codex_events_sql.jsonl'
PI, PO = NOMINAL_PRICE['gpt-5.6-terra']


def usd(i, o): return (i * PI + o * PO) / 1e6


# ------------------------------------------------------------------ 1. plugin cache

class FakeCodex:
    calls = []
    rc = 0

    def __init__(self, cmd, cwd=None, env=None, stdin=None, stdout=None, stderr=None, text=None, start_new_session=None):
        self.cmd, self.stdout, self.env, self.returncode = list(cmd), stdout, env or {}, None
        FakeCodex.calls.append({'cmd': self.cmd, 'cwd': Path(cwd), 'env': dict(env or {})})

    def communicate(self, source, timeout=None):
        FakeCodex.calls[-1]['stdin'] = source
        home = Path(self.env.get('CODEX_HOME') or FakeCodex.calls[-1]['cwd'].parent / 'client')
        plug = home / '.tmp/plugins/cache'; plug.mkdir(parents=True, exist_ok=True)
        for k in range(20): (plug / f'f{k}.json').write_text('{}')
        for e in [{'type': 'turn.completed', 'usage': {'input_tokens': 300, 'cached_input_tokens': 0, 'output_tokens': 9}}]:
            self.stdout.write(json.dumps(e) + '\n')
        if FakeCodex.rc == 0: Path(self.cmd[self.cmd.index('--output-last-message') + 1]).write_text('57')
        self.returncode = FakeCodex.rc
        return None, None


def test_session_end_deletes_plugin_cache(fake, monkeypatch):
    F.configure('base', 1)
    folder = N.OUT / 'runs/toy/query1'
    work, home, env = N.setup(folder, 'toy', None)
    FakeCodex.calls = []
    monkeypatch.setattr(N.subprocess, 'Popen', FakeCodex)
    status, rc, reason = N.run_session(folder, work, home, env, N.agent_command(work, home, work / 'answer.txt'), 'P',
                                       'events.jsonl', 'stderr.log', work / 'answer.txt', 'sk-x')
    assert status == 'completed' and not (home / '.tmp/plugins').exists() and (home / 'config.toml').exists()


def test_clean_plugins_command(fake, capsys):
    keep = fake / 'elsewhere/client/.tmp/plugins'; keep.mkdir(parents=True)
    hits = []
    for root, rid in (('terra-final30', 'r-00000001'), ('terra-final30-pilot', 'r-00000002')):
        for sub in ('runs/cve/query1', 'excluded-attempts/x/cve/query2'):
            p = N.METHOD_ARTIFACTS / root / rid / sub / 'client/.tmp/plugins/a'; p.mkdir(parents=True); (p / 'f').write_text('x'); hits.append(p.parent)
    F.main(['clean-plugins', '--dry-run'])
    assert all(h.exists() for h in hits) and 'CLEAN_PLUGINS' in capsys.readouterr().out
    F.main(['clean-plugins'])
    rec = json.loads(capsys.readouterr().out.split('CLEAN_PLUGINS', 1)[1])
    assert rec['folders'] == 4 and rec['files'] == 4 and not any(h.exists() for h in hits) and keep.exists()


# ------------------------------------------------------------------ 2. base run

def test_base_run_kind(fake):
    from run import prompt
    assert 'base' in C.CODES and 'base' not in C.HOOKED and 'base' not in C.PREP_METHOD
    F.configure('base', 1)
    folder = N.OUT / 'runs/toy/query1'
    work, home, env = N.setup(folder, 'toy', None)
    source, staged = N.task_source('toy', 1, work)
    assert source == prompt(N.ROOT, 'toy', 1) and not staged and not N.sqlverify_active()
    assert not (home / 'hooks.json').exists() and not (work / 'dabcheck_prep').exists() and not (work / 'derived').exists()
    assert N.OUT == N.METHOD_ARTIFACTS / 'terra-final30' / C.run_id('base', 1) and F.resolve_run(C.run_id('base', 1)) == ('base', 1)


# ------------------------------------------------------------------ 3. SQV post-step

def _base_session(fake, passed=False, answer='42'):
    F.configure('base', 1)
    folder = N.OUT / 'runs/toy/query1'
    work, home, env = N.setup(folder, 'toy', None)
    source, _ = N.task_source('toy', 1, work)
    (folder / 'prompt.txt').write_text(source)
    shutil.copyfile(FIXTURE, folder / 'events.jsonl')
    (work / 'answer.txt').write_text(answer); (work / 'analysis.py').write_text('print(42)\n')
    (folder / 'grading.json').write_text(json.dumps({'status': 'scored', 'passed': passed}))
    st, commands = N.stats(folder / 'events.jsonl')
    rec = {'model': N.MODEL, 'dataset': 'toy', 'query': 1, 'trial': 1, 'condition': N.condition(), 'method': 'base', 'status': 'completed',
           'grading_status': 'scored', 'passed': passed, 'answer': answer, **st}
    (folder / 'result.json').write_text(json.dumps(rec))
    return folder


def _verifier(fake, monkeypatch, accept):
    schema = Schema(dialect='sqlite'); schema.tables['sales'] = Table('sales', [Column('amount', 'INTEGER'), Column('region', 'TEXT'), Column('year', 'INTEGER')])
    monkeypatch.setattr(N, 'verifier', lambda ds: (MockLLM(lambda u, s, t: json.dumps({'answer_query': True})), {'s': schema}))
    monkeypatch.setattr(N, 'question_text', lambda ds, q: 'What was the EU sales total in 2023?')
    monkeypatch.setattr('dabcheck.sqlverify.verify_sql', lambda *a, **k: {'accept': accept, 'reasons': [] if accept else ['rt: window'],
                        'methods': {} if accept else {'rt': {'warnings': ['year filter uses the order year']}}})
    monkeypatch.setattr(F, 'prepare_verifier', lambda: None)
    monkeypatch.setattr(N, 'official_grade', lambda root, ds, q, a: {'status': 'scored', 'passed': Path(a).read_text() == '57'})
    key = fake / 'key'; key.write_text('sk-test\n'); monkeypatch.setitem(N.KEYS, 'codex', key)
    FakeCodex.calls = []; FakeCodex.rc = 0
    monkeypatch.setattr(N.subprocess, 'Popen', FakeCodex)


FROZEN = ('result.json', 'grading.json', 'prompt.txt', 'events.jsonl')


def test_sqv_post_step_round_two_in_place(fake, monkeypatch):
    base = _base_session(fake)
    frozen = {n: (base / n).read_bytes() for n in FROZEN}
    round1_fields = F.run_fields(base, 'base', json.loads((base / 'result.json').read_text()))
    _verifier(fake, monkeypatch, accept=False)
    F.configure('sqv', 1)
    rec = F.sqv_post('toy', 1, None, {'binary_sha256': 'b8a11fedf24b'})
    folder = N.OUT / 'runs/toy/query1'
    assert folder != base and C.run_id('sqv', 1) in str(folder)
    [call] = FakeCodex.calls
    assert call['cwd'] == base / 'work'                                                       # in place, as in November
    v = json.loads((base / 'verify.json').read_text())
    assert call['stdin'] == round2_prompt(frozen['prompt.txt'].decode(), '42', v) == (base / 'prompt_round2.txt').read_text()
    # isolation: no method word in the round-2 prompt, command line or the environment the agent gets
    changed = {k: v for k, v in call['env'].items() if os.environ.get(k) != v}
    assert leaks(call['stdin']) == [] and leaks(' '.join(call['cmd']).replace(str(fake), '')) == []
    assert leaks(' '.join(f'{k}={v}' for k, v in changed.items()).replace(str(fake), '')) == [] and 'SLURM_JOB_NAME' not in call['env']
    # the base run stays frozen; round 2 has its own files in the base folder
    assert {n: (base / n).read_bytes() for n in FROZEN} == frozen
    assert (base / 'work/answer.txt').read_text() == '' and (base / 'answer_round1.txt').read_text() == '42'   # emptied as in November
    assert (base / 'answer_round2.txt').read_text() == '57' and json.loads((base / 'grading_round2.json').read_text())['passed'] is True
    assert (base / 'events_round2.jsonl').exists() and not (base / 'client/.tmp/plugins').exists()
    # the sqv record: own opaque folder, pointing to the base folder, with the final answer and grading
    assert rec['source'] == 'round2' and rec['passed'] is True and rec['answer'] == '57' and rec['round1_passed'] is False
    assert rec['round2_ran'] is True and not rec.get('round2_failed') and rec['base_folder'] == str(base)
    assert json.loads((folder / 'result.json').read_text())['source'] == 'round2' and json.loads((folder / 'grading.json').read_text())['passed'] is True
    assert not (folder / 'work').exists() and not (folder / 'events.jsonl').exists()
    # base row (noise figure) and FDJ/DOC fills read the frozen base result and round 1 only
    assert F.run_fields(base, 'base', json.loads((base / 'result.json').read_text())) == round1_fields
    monkeypatch.setattr(F, 'questions', lambda: [('toy', 1)]); monkeypatch.setattr(F, 'REACH', {'fdj': [], 'doc': []})
    F.fill_from_base('fdj')
    filled = json.loads((F.out_dir('fdj', 1) / 'runs/toy/query1/result.json').read_text())
    assert filled['answer'] == '42' and filled['passed'] is False
    # sqv funnel reads both rounds from the base folder
    sq = F.run_fields(F._fields_folder(folder, rec), 'sqv', rec)
    assert sq['command_events'] >= round1_fields['command_events']
    # spend: every session once; round 2 and the verifier are attributed to sqv
    sp = F.spend()
    base_agent = F._session_cost(base)[0] - usd(300, 9)
    assert sp['agent_usd'] == pytest.approx(base_agent + usd(300, 9))
    assert sp['per_code']['sqv']['agent_usd'] == pytest.approx(usd(300, 9)) and sp['per_code']['base']['agent_usd'] == pytest.approx(base_agent)


def test_sqv_round_two_failure_keeps_round_one(fake, monkeypatch):
    base = _base_session(fake)
    frozen = {n: (base / n).read_bytes() for n in FROZEN}
    _verifier(fake, monkeypatch, accept=False); FakeCodex.rc = 1
    F.configure('sqv', 1)
    rec = F.sqv_post('toy', 1, None, {'binary_sha256': 'b8a11fedf24b'})
    assert rec['status'] == 'completed' and rec['round2_ran'] is True and rec['round2_failed'] is True
    assert rec['answer'] == '42' and rec['passed'] is False and rec['source'] == 'base' and rec['round2_fallback']
    assert {n: (base / n).read_bytes() for n in FROZEN} == frozen


def test_sqv_rerun_keeps_spend_of_an_interrupted_round_two(fake, monkeypatch):
    base = _base_session(fake)
    (base / 'events_round2.jsonl').write_text(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 1000, 'output_tokens': 0}}) + '\n')
    (base / 'verify.json').write_text(json.dumps({'cost_usd': 0.01}))
    before = F.spend()
    _verifier(fake, monkeypatch, accept=True)
    F.configure('sqv', 1)
    F.sqv_post('toy', 1, None, {'binary_sha256': 'b8a11fedf24b'})
    after = F.spend()
    assert after['agent_usd'] == pytest.approx(before['agent_usd']) and after['method_usd'] >= before['method_usd']
    assert list(base.glob('excluded-round2/*/events_round2.jsonl'))


def test_sqv_post_step_without_rejection_is_the_base_run(fake, monkeypatch):
    _base_session(fake, passed=True)
    _verifier(fake, monkeypatch, accept=True)
    F.configure('sqv', 1)
    rec = F.sqv_post('toy', 1, None, {'binary_sha256': 'b8a11fedf24b'})
    assert FakeCodex.calls == [] and rec['source'] == 'base' and rec['passed'] is True and rec['round2_ran'] is False
    assert rec['status'] == 'completed' and rec['method'] == 'sqv'


def test_sqv_post_step_waits_for_base(fake, monkeypatch):
    _verifier(fake, monkeypatch, accept=True)
    F.configure('sqv', 1)
    with pytest.raises(SystemExit): F.sqv_post('toy', 1, None, {})
    assert not (N.OUT / 'runs/toy/query1').exists()


# ------------------------------------------------------------------ 4/5. reach sets, preflight, fill

def test_reach_constants():
    assert F.REACH['fdj'] == [('civic_unstructured', q) for q in (2, 4, 6, 10)] + [('usaspending', q) for q in (2, 4, 5, 8)]
    assert F.REACH['doc'] == [('DEPS_DEV_V1', 2)] + [('usaspending', q) for q in (2, 4, 5, 8)] + [('cve', q) for q in (6, 7, 9, 10)]
    assert all(x in QS for c in F.REACH for x in F.REACH[c])


def _plain_dataset(fake):
    root = N.ROOT
    (root / 'query_plain/query1').mkdir(parents=True); (root / 'query_plain/query_dataset').mkdir()
    (root / 'query_plain/db_description.txt').write_text('Plain.'); (root / 'query_plain/db_description_withhint.txt').write_text('Hint.')
    (root / 'query_plain/query1/query.json').write_text(json.dumps('How many?'))
    (root / 'query_plain/db_config.yaml').write_text('db_clients:\n  s:\n    db_type: sqlite\n    db_path: p.db\n')


def test_preflight_reach_check(fake, monkeypatch):
    _plain_dataset(fake)
    qs = [('toy', 1), ('plain', 1)]
    monkeypatch.setattr(F, 'REACH', {'fdj': [('toy', 1)], 'doc': [('toy', 1)]})
    r = F.check_reach(qs)
    assert r['ok'], r
    assert r['fdj']['outside_equal_base'] == ['plain:1'] and r['doc']['reach'] == ['toy:1']
    monkeypatch.setattr(F, 'REACH', {'fdj': [], 'doc': [('toy', 1)]})                    # constants disagree with the MANIFEST
    r = F.check_reach(qs)
    assert not r['ok'] and r['fdj']['manifest_reach'] == ['toy:1'] and 'toy:1' in r['fdj']['prompt_differs']


def test_finalize_fills_from_base_and_marks_source(fake, monkeypatch):
    monkeypatch.setattr(F, 'RESULTS', fake / 'results')
    monkeypatch.setattr(F, 'questions', lambda: [('toy', 1), ('plain', 1)])
    monkeypatch.setattr(F, 'REACH', {'fdj': [('toy', 1)], 'doc': [('toy', 1)]})
    from tests.test_final30_runner import _result
    for code in ('base',): _result(F.out_dir(code, 1), 'plain', 1, code, 1, True); _result(F.out_dir(code, 1), 'toy', 1, code, 1, False)
    _result(F.out_dir('fdj', 1), 'toy', 1, 'fdj', 1, True, method_inputs_staged=True)
    stale = F.out_dir('fdj', 1) / 'runs/plain/query1'; stale.mkdir(parents=True)                  # partial folder from sweep 1
    F.fill_from_base('fdj')
    filled = json.loads((F.out_dir('fdj', 1) / 'runs/plain/query1/result.json').read_text())
    assert filled['source'] == 'base' and filled['method'] == 'fdj' and filled['passed'] is True and filled['base_run'] == C.run_id('base', 1)
    assert list((F.out_dir('fdj', 1)).glob('excluded-attempts/*/plain/query1'))
    assert 'source' not in json.loads((F.out_dir('fdj', 1) / 'runs/toy/query1/result.json').read_text())   # own run untouched
    with pytest.raises(AssertionError): F.fill_from_base('int')
    table = F.per_question(['fdj'], [('toy', 1), ('plain', 1)])
    assert {(r['dataset'], r['source']) for r in table} == {('toy', 'own'), ('plain', 'base')}


# ------------------------------------------------------------------ 6. stages and spend scope

def test_stage_job_items():
    a = [i for k in range(5) for i in F.job_items(f'a{k}', QS)]
    assert len(a) == 90 and {c for c, *_ in a} == {'int', 'prb', 'der'}
    assert sorted(F.job_items('c0', QS)) == sorted(('base', 1, d, q) for d, q in QS)   # one import job
    assert sorted(F.job_items('d0', QS)) == sorted(('sqv', 1, d, q) for d, q in QS)
    e = F.job_items('e0', QS)
    assert sorted(e) == sorted([('fdj', 1, d, q) for d, q in F.REACH['fdj']] + [('doc', 1, d, q) for d, q in F.REACH['doc']]) and len(e) == 17
    for bad in ('b0', 'd1', 'e1', 'c1'):
        with pytest.raises(AssertionError): F.job_items(bad, QS)
    assert F.need_s(('sqv', 1, 'cve', 1)) == F.SESSION_CAP_S + F.MARGIN_S          # the post-step runs at most one session


def test_stage_chain(fake, capsys):
    jobs = F.plan_jobs(cap=35)
    names = [j['name'] for j in jobs if j['job'] != 'watch']
    blocks = {j['job']: j for j in jobs if j['part'] == 1 and j['job'] not in ('watch', 'finalize')}
    last = {}
    for j in jobs:
        if j['job'] not in ('watch', 'finalize'): last[j['job']] = j['name']
    a_last = [last[f'a{k}'] for k in range(5)]
    assert all(['afterany', n] in blocks['c0']['deps'] for n in a_last) and 'c1' not in blocks
    assert ['afterany', last['c0']] in blocks['d0']['deps']
    assert ['afterany', last['d0']] in blocks['e0']['deps']
    fin = [j for j in jobs if j['job'] == 'finalize'][0]
    assert ['afterany', last['e0']] in fin['deps']
    assert '--rerun-infra' in blocks['a0']['body'] and '--rerun-infra' in blocks['d0']['body'] and '--rerun-infra' in blocks['e0']['body']
    assert all('--cap-usd 35.0' in j['body'] for j in jobs if j['job'][:1] in 'acde' and j['job'][1:].isdigit())
    only = F.plan_jobs(cap=35, stages=['sqv'])
    assert [j['job'] for j in only if j['job'] not in ('watch',)] == ['d0', 'd0', 'finalize'] and only[0]['deps'] == []
    with pytest.raises(SystemExit): F.main(['submit', '--dry-run', '--cap-usd', '35', '--stage', 'bogus'])


def test_remaining_spend_scope(fake, monkeypatch):
    from tests.test_final30_spend import _session
    _session(F.out_dir('int', 1) / 'runs/cve/query6', [(10_000_000, 0)])                     # sweep 1: $12.50
    assert F.spend('remaining') is None                                                     # no start recorded yet
    F.mark_remaining_start()
    F.mark_remaining_start()                                                                # idempotent: first start wins
    assert json.loads(F.remaining_start_path().read_text())['agent_method_usd'] == pytest.approx(12.5)
    assert F.spend('remaining')['total_usd'] == pytest.approx(0)
    _session(F.out_dir('base', 1) / 'runs/cve/query6', [(1_000_000, 0)])                    # new: $1.25
    _session(F.out_dir('base', 1, pilot='pilot-bs') / 'runs/cve/query1', [(800_000, 0)])    # mini pilot: $1.00
    sp = F.spend('remaining')
    assert sp['total_usd'] == pytest.approx(2.25) and sp['study_since_start_usd'] == pytest.approx(1.25)
    # a stale partial folder (sweep 1, hours old) is not a running session
    old = F.out_dir('fdj', 1) / 'runs/cve/query6'; old.mkdir(parents=True)
    t = __import__('time').time() - 6 * 3600; os.utime(old, (t, t))
    assert F.spend()['running'] == 0
    new = F.out_dir('doc', 1) / 'runs/cve/query6'; new.mkdir(parents=True)
    assert F.spend()['running'] == 1


def test_study_block_uses_remaining_scope(fake, monkeypatch, capsys):
    monkeypatch.setenv('SLURM_JOB_ID', '5')
    monkeypatch.setattr(F, 'run_checks', lambda *a, **k: pytest.fail('must not start'))
    assert F.main(['block', '--job', 'c0', '--cap-usd', '35']) == 0                         # no start recorded: refuse
    assert json.loads((F.study_dir() / 'SPEND_STOP.json').read_text())['reason'] == 'spend unreadable'


# ------------------------------------------------------------------ 7. mini pilot

def test_base_sqv_pilot(fake):
    F.main(['pilot', '--dry-run', '--base-sqv', 'music_brainz_20k:3', '--cap-usd', '2'])
    spec = F.load_pilot_spec(F.pilot_spec_path('pilot-bs'))
    assert spec['questions'] == [('music_brainz_20k', 3)] and spec['codes'] == ['base'] and spec['post'] == ['sqv']
    assert spec['probe'] == 'none' and spec['cap_usd'] == 2.0 and spec['label'] == 'pilot-bs'
    body = (F.SLURM_DIR / 'f30-pilot-bs.sbatch').read_text()
    assert leaks(body.replace(str(fake), '')) == [] and '--spec' in body
    assert F.job_items('pilot', [], pilot_qs=spec['questions'], codes=spec['codes']) == [('base', 1, 'music_brainz_20k', 3)]
    assert ('music_brainz_20k', 3) not in QS


def test_run_map_file_from_sweep_one_gains_base(fake, monkeypatch):
    p = F.study_dir() / 'run-map.json'; p.parent.mkdir(parents=True, exist_ok=True)
    old = {k: v for k, v in C.run_map().items() if v['code'] != 'base'}
    p.write_text(json.dumps({'runs': old}))
    monkeypatch.setattr(F, '_RUN_MAP', None)
    assert F.resolve_run(C.run_id('base', 1)) == ('base', 1) and json.loads(p.read_text())['runs'] == C.run_map()
    bad = dict(old); k = next(iter(bad)); bad[k] = {'code': 'int', 'trial': 99}
    p.write_text(json.dumps({'runs': bad})); monkeypatch.setattr(F, '_RUN_MAP', None)
    with pytest.raises(AssertionError): F.run_map()


def test_stage_scripts_are_neutral(fake):
    tmp = str(fake)
    for stages in (None, ['rerunA'], ['base'], ['sqv'], ['fdjdoc']):
        for j in F.plan_jobs(cap=35, stages=stages):
            assert leaks(j['body'].replace(tmp, '')) == [] and leaks(j['name']) == [], (stages, j['name'])
    assert all(leaks(t) == [] for t in ('f30-c0', 'f30-d0', 'f30-e0', 'f30-pilot-bs', 'BLOCK_FAILED_e0'))
    argv = F.task_args(('base', 1, 'cve', 1), '/s', 1, '/p', False, True) + F.task_args(('sqv', 1, 'cve', 1), '/s', 1, '/p', 'pilot-bs')
    assert leaks(' '.join(map(str, argv)).replace(tmp, '')) == []


def test_base_fill_funnel_reads_round_one_only(fake, monkeypatch):
    base = _base_session(fake)
    rec = json.loads((base / 'result.json').read_text())
    want = F.run_fields(base, 'base', rec)
    shutil.copyfile(FIXTURE, base / 'events_round2.jsonl')                       # an sqv round 2 in the base folder
    for code in ('fdj', 'doc'):
        fill = {**rec, 'method': code, 'source': 'base', 'base_folder': str(base)}
        got = F.run_fields(F._fields_folder(fake / 'x', fill), code, fill)
        assert {k: got[k] for k in want if k in got and k != 'reach'} == {k: v for k, v in want.items() if k != 'reach'}
    sq = {**rec, 'method': 'sqv', 'base_folder': str(base)}
    assert F.run_fields(base, 'sqv', sq)['command_events'] == 2 * want['command_events']


def test_record_only_folders_are_not_finished_sessions(fake):
    from tests.test_final30_spend import _session
    _session(F.out_dir('base', 1) / 'runs/cve/query6', [(1_000_000, 0)])           # $1.25
    for code in ('sqv', 'fdj'):
        f = F.out_dir(code, 1) / 'runs/cve/query6'; f.mkdir(parents=True)
        (f / 'result.json').write_text(json.dumps({'status': 'completed', 'source': 'base'}))
    (F.out_dir('int', 1) / 'runs/cve/query7').mkdir(parents=True)                   # one running session
    sp = F.spend()
    assert sp['finished'] == 1 and sp['reserve_each_usd'] == pytest.approx(1.25)


def test_is_done_refuses_foreign_results(fake, monkeypatch):
    monkeypatch.setattr(F, 'REACH', {'fdj': [('cve', 6)], 'doc': []})
    F.mark_remaining_start()
    old = F.folder_of('sqv', 1, 'cve', 6); old.mkdir(parents=True)
    (old / 'result.json').write_text(json.dumps({'status': 'completed', 'started_at': '2026-12-04T10:00:00+00:00'}))   # sweep-1 style
    assert not F.is_done(('sqv', 1, 'cve', 6)) and F.stale_result(('sqv', 1, 'cve', 6))
    new = F.folder_of('sqv', 1, 'cve', 7); new.mkdir(parents=True)
    (new / 'result.json').write_text(json.dumps({'status': 'completed', 'base_folder': '/x'}))
    assert F.is_done(('sqv', 1, 'cve', 7))
    f1 = F.folder_of('fdj', 1, 'cve', 6); f1.mkdir(parents=True)
    (f1 / 'result.json').write_text(json.dumps({'status': 'completed', 'started_at': '2026-12-04T10:00:00+00:00'}))
    assert not F.is_done(('fdj', 1, 'cve', 6))                                     # in reach, before the remaining runs
    (f1 / 'result.json').write_text(json.dumps({'status': 'completed', 'started_at': '2099-01-01T00:00:00+00:00'}))
    assert F.is_done(('fdj', 1, 'cve', 6))
    a = F.folder_of('int', 1, 'cve', 6); a.mkdir(parents=True)
    (a / 'result.json').write_text(json.dumps({'status': 'completed', 'started_at': '2026-12-04T10:00:00+00:00'}))
    assert F.is_done(('int', 1, 'cve', 6))                                         # phase A keeps its sweep-1 results
    # the task moves a foreign result to excluded-attempts before running
    F.configure('sqv', 1)
    pf = fake / 'pf.json'; pf.write_text(json.dumps({'passed': True, 'binary_sha256': 'b8a11fedf24b'}))
    monkeypatch.setattr(F, 'sqv_post', lambda *a, **k: 'ran')
    assert F.main(['task', '--run', C.run_id('sqv', 1), '--task', 'cve:6', '--preflight', str(pf)]) == 'ran'
    assert not old.exists() and list(F.out_dir('sqv', 1).glob('excluded-attempts/*/cve/query6/excluded.json'))


# ------------------------------------------------------------------ 8. base from November (remaining-runs.md Sec. 6)

def _november(fake, monkeypatch, passed=False, answer='42', qs=(('toy', 1),)):
    """A November baseline run tree (BASE_SOURCE) with one finished session per question."""
    src_root = fake / 'nov/trial1/runs'
    monkeypatch.setattr(F, 'BASE_SOURCE', src_root)
    N.configure('codex', None, 1, method='base')
    for d, q in qs:
        src = src_root / d / f'query{q}'; work = src / 'work'; work.mkdir(parents=True)
        (src / 'prompt.txt').write_text(N.task_source(d, q, work)[0])
        shutil.copyfile(FIXTURE, src / 'events.jsonl')
        (work / 'answer.txt').write_text(answer); (work / 'analysis.py').write_text('print(42)\n')
        (work / 'query_dataset').symlink_to(N.ROOT / f'query_{d}/query_dataset', target_is_directory=True)
        (src / 'client/sessions').mkdir(parents=True); (src / 'client/sessions/s.jsonl').write_text('{}')
        (src / 'grading.json').write_text(json.dumps({'status': 'scored', 'passed': passed}))
        st, _ = N.stats(src / 'events.jsonl')
        (src / 'result.json').write_text(json.dumps({'model': N.MODEL, 'dataset': d, 'query': q, 'trial': 1, 'condition': N.condition(),
                                                     'status': 'completed', 'grading_status': 'scored', 'passed': passed, 'answer': answer, **st}))
    return src_root


def test_import_base_copies_november_without_client(fake, monkeypatch):
    src_root = _november(fake, monkeypatch)
    src = src_root / 'toy/query1'
    F.configure('base', 1)
    rec = F.import_base('toy', 1)
    dest = F.folder_of('base', 1, 'toy', 1)
    assert rec['answer'] == '42' and C.run_id('base', 1) in str(dest)
    for n in ('result.json', 'grading.json', 'events.jsonl', 'prompt.txt', 'work/answer.txt', 'work/analysis.py'):
        assert (dest / n).read_bytes() == (src / n).read_bytes(), n
    assert (dest / 'work/query_dataset').is_symlink() and not (dest / 'client').exists()
    imp = json.loads((dest / 'imported.json').read_text())
    assert imp['source'] == str(src) and set(imp['sha256']) == set(F.BASE_IMPORT_CHECKED)
    assert F.is_done(('base', 1, 'toy', 1)) and not list(dest.parent.glob('.query1.import-*'))
    assert F.import_base('toy', 1) == rec                                              # idempotent
    assert (src / 'client/sessions/s.jsonl').exists()                                  # the source is untouched


def test_import_base_refuses_unscored_source(fake, monkeypatch):
    src_root = _november(fake, monkeypatch)
    r = json.loads((src_root / 'toy/query1/result.json').read_text()); r['grading_status'] = 'error'
    (src_root / 'toy/query1/result.json').write_text(json.dumps(r))
    F.configure('base', 1)
    with pytest.raises(AssertionError): F.import_base('toy', 1)
    assert not F.folder_of('base', 1, 'toy', 1).exists()


def test_base_session_result_is_not_an_import(fake, monkeypatch):
    _base_session(fake)                                                                # a base folder that ran a session
    assert F.stale_result(('base', 1, 'toy', 1)) and not F.is_done(('base', 1, 'toy', 1))
    _november(fake, monkeypatch)
    F.configure('base', 1)
    F.import_base('toy', 1)                                                            # replaced by the import
    assert F.is_done(('base', 1, 'toy', 1)) and list(F.out_dir('base', 1).glob('excluded-attempts/*/toy/query1'))


def test_sqv_post_step_on_imported_base(fake, monkeypatch):
    _november(fake, monkeypatch)
    F.configure('base', 1); F.import_base('toy', 1)
    base = F.folder_of('base', 1, 'toy', 1)
    frozen = {n: (base / n).read_bytes() for n in FROZEN}
    F.mark_remaining_start()
    assert F.spend()['agent_usd'] == 0 and F.spend()['finished'] == 0                 # November tokens: not study spend
    _verifier(fake, monkeypatch, accept=False)
    F.configure('sqv', 1)
    rec = F.sqv_post('toy', 1, None, {'binary_sha256': 'b8a11fedf24b'})
    [call] = FakeCodex.calls
    assert call['cwd'] == base / 'work' and (base / 'work/analysis.py').exists()      # round 2 in place on the November work/
    assert rec['source'] == 'round2' and rec['answer'] == '57' and rec['round1_passed'] is False
    assert {n: (base / n).read_bytes() for n in FROZEN} == frozen
    sp = F.spend()
    assert sp['agent_usd'] == pytest.approx(usd(300, 9)) and sp['per_code']['base']['agent_usd'] == 0
    assert sp['per_code']['sqv']['agent_usd'] == pytest.approx(usd(300, 9)) and sp['finished'] == 0
    assert F.spend('remaining')['total_usd'] == pytest.approx(usd(300, 9))
    monkeypatch.setattr(F, 'questions', lambda: [('toy', 1)]); monkeypatch.setattr(F, 'REACH', {'fdj': [], 'doc': []})
    F.fill_from_base('doc')                                                            # fills read the November round 1
    filled = json.loads((F.out_dir('doc', 1) / 'runs/toy/query1/result.json').read_text())
    assert filled['answer'] == '42' and filled['source'] == 'base' and filled['base_folder'] == str(base)


def test_check_base_source(fake, monkeypatch):
    src_root = _november(fake, monkeypatch)
    assert F.check_base_source([('toy', 1)])['ok']
    (src_root / 'toy/query1/prompt.txt').write_text('another prompt')
    r = F.check_base_source([('toy', 1)])
    assert not r['ok'] and r['bad'] == [{'task': 'toy:1', 'why': ['prompt differs']}]
    assert not F.check_base_source([('plain', 1)])['ok']                               # no November run: refused


def test_base_block_imports_without_services(fake, monkeypatch, capsys):
    _november(fake, monkeypatch)
    monkeypatch.setenv('SLURM_JOB_ID', '7')
    monkeypatch.setattr(F, 'questions', lambda: [('toy', 1)])
    monkeypatch.setattr(F, 'run_checks', lambda *a, **k: pytest.fail('no preflight for imports'))
    import midrun104 as MR
    monkeypatch.setattr(MR, 'services_port', lambda *a, **k: pytest.fail('no services for imports'))
    F.mark_remaining_start()
    assert F.main(['block', '--job', 'c0', '--cap-usd', '35']) == 0
    assert F.is_done(('base', 1, 'toy', 1)) and 'JOB_FINISHED c0 imports 1' in capsys.readouterr().out
    assert json.loads((F.job_root() / '7/summary.json').read_text())['imported'] == 1


def test_reserve_mean_ignores_sessions_without_tokens(fake):
    from tests.test_final30_spend import _session
    _session(F.out_dir('int', 1) / 'runs/cve/query6', [(1_000_000, 0)])            # $1.25
    _session(F.out_dir('prb', 1) / 'runs/cve/query6', [])                           # ended on HTTP 412: no tokens
    (F.out_dir('der', 1) / 'runs/cve/query7').mkdir(parents=True)                   # one running session
    sp = F.spend()
    assert sp['finished'] == 1 and sp['reserve_each_usd'] == pytest.approx(1.25)


def test_base_source_check_only_for_codes_that_read_base(fake, monkeypatch):
    seen = []
    monkeypatch.setattr(F, 'check_base_source', lambda qs: seen.append(1) or F._ok(True))
    monkeypatch.setattr(F, 'check_binary', lambda: 'x'); monkeypatch.setattr(F, 'check_reach', lambda qs: {'ok': True})
    F.run_checks(['int'], qs=[]); assert seen == []
    for codes in (['base'], ['sqv'], ['fdj'], ['doc']): F.run_checks(codes, qs=[])
    assert len(seen) == 4
