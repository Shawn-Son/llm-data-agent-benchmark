"""final30 Task 9: final30.py block runner (local, no cluster)."""
import csv, json, os, sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import native104 as N
import final30 as F

QS = [(q['dataset'], int(q['query'])) for q in json.loads((PROJECT / 'docs/final30_questions.json').read_text())['questions']]


@pytest.fixture
def fake(tmp_path, monkeypatch):
    for k in ['ROOT', 'OUT', 'METHOD_ARTIFACTS', 'SCRATCH', 'HARNESS', 'BIN', 'MODEL', 'TRIAL', 'METHOD', 'CHECKS', 'BUDGET',
              'setup', 'CODEX', 'KEYS', 'METHOD_ARCHIVES']:
        monkeypatch.setattr(N, k, getattr(N, k))
    monkeypatch.setattr(N, 'METHOD_ARTIFACTS', tmp_path / 'scratch/dab-artifacts')
    monkeypatch.setattr(N, 'METHOD_ARCHIVES', tmp_path / 'scratch/dab-archives')
    monkeypatch.setattr(N, 'SCRATCH', tmp_path / 'scratch')
    monkeypatch.setattr(F, 'SLURM_DIR', tmp_path / 'slurm')
    monkeypatch.setattr(F, 'STATUS_DIR', tmp_path / 'strict-status')
    monkeypatch.setattr(F, '_RUN_MAP', None)              # run-map.json is written per tmp study dir
    return tmp_path


def test_plan_constant():
    # scope change 2026-12-04: 6 methods x 1 trial, N0/GEN dropped; remaining runs: phase A reruns, base, sqv post-step, fdj/doc
    assert F.PHASES == {'a': ('int', 'prb', 'der'), 'b': ('fdj', 'doc', 'sqv')}      # sweep 1, kept for the record
    assert list(F.STAGES) == ['rerunA', 'base', 'sqv', 'fdjdoc']
    assert F.PLAN == [(c, 1) for c in ('int', 'prb', 'der', 'base', 'sqv', 'fdj', 'doc')]
    assert set(F.PILOT_QUESTIONS).isdisjoint(QS) and len(QS) == 30


def test_block_plan_partition_and_determinism():
    blocks = [F.block_plan(QS, block=k, blocks=5, seed=0) for k in range(5)]
    assert all(len(b) == 6 for b in blocks)
    flat = [x for b in blocks for x in b]
    assert sorted(flat) == sorted(QS) and len(set(flat)) == 30
    assert blocks == [F.block_plan(QS, block=k, blocks=5, seed=0) for k in range(5)]
    assert blocks == [F.block_plan(list(reversed(QS)), block=k, blocks=5, seed=0) for k in range(5)]   # input order irrelevant
    assert blocks != [F.block_plan(QS, block=k, blocks=5, seed=1) for k in range(5)]


def test_job_items():
    items = F.job_items('a2', QS)
    assert len(items) == 3 * 6 and len(set(items)) == 18
    assert {(c, t) for c, t, d, q in items} == {(c, 1) for c in ('int', 'prb', 'der')}
    assert {(d, q) for c, t, d, q in items} == set(F.block_plan(QS, block=2))
    assert items == F.job_items('a2', QS) and items != sorted(items)           # seeded random order, not grouped by code
    assert {(d, q) for c, t, d, q in F.job_items('c0', QS)} == set(QS)                  # base: one import job
    allq = [i for j in [f'a{k}' for k in range(5)] + ['c0', 'd0', 'e0'] for i in F.job_items(j, QS)]
    assert len(allq) == 90 + 30 + 30 + 17 and len(set(allq)) == len(allq)
    for bad in ('first', 'n0', 'b0', 'a5', 'c1', 'd1'):
        with pytest.raises(AssertionError): F.job_items(bad, QS)
    pilot = F.job_items('pilot', QS)                                            # default pilot: the isolation probe only
    assert pilot == []
    assert sorted(F.job_items('pilot', QS, pilot_qs=[('cve', 1)], codes=['sqv'])) == [('sqv', 1, 'cve', 1)]


def test_out_dirs(fake):
    rid = F.F30.run_id
    assert F.out_dir('int', 2) == N.METHOD_ARTIFACTS / 'terra-final30' / rid('int', 2) == N.configure('codex', None, 2, method='int')
    assert F.out_dir('int', 1, pilot=True) == N.METHOD_ARTIFACTS / 'terra-final30-pilot' / rid('int', 1)


def test_submit_dry_run(fake, capsys):
    with pytest.raises(SystemExit): F.main(['submit', '--dry-run'])           # a spend cap is required
    F.main(['submit', '--dry-run', '--cap-usd', '120'])
    out = capsys.readouterr().out
    jobs = json.loads(out.split('DRY_RUN', 1)[1])
    firsts = {ph: [j for j in jobs if j['job'].startswith(ph) and j['job'][1:].isdigit() and j['part'] == 1] for ph in 'acde'}
    fin = [j for j in jobs if j['job'] == 'finalize']
    assert [len(firsts[x]) for x in 'acde'] == [5, 1, 1, 1] and len(fin) == 1
    assert jobs[0]['job'] == 'a0' and jobs[0]['deps'] == [] and jobs[1]['job'] in ('a0', 'a1')
    a_last = {j['job']: j['name'] for j in jobs if j['job'].startswith('a')}
    # the base stage starts only after every phase-A job has ended (afterany: a failed block is flagged by its watcher,
    # it does not stall the chain)
    for b in firsts['c']:
        assert all(['afterany', n] in b['deps'] for n in a_last.values()), b['name']
    e_last = [j['name'] for j in jobs if j['job'] == 'e0'][-1]
    assert fin[0]['deps'] == [['afterany', e_last]]
    for j in jobs:
        p = Path(j['script']); assert p.exists() and p.parent == F.SLURM_DIR
        body = p.read_text()
        assert '#SBATCH --account=cse584f26_class' in body and '#SBATCH --time=08:00:00' in body or j['job'] in ('finalize', 'watch')
        assert 'DAB_PREP_ROOT' in body                 # unset: der and fdj/doc use different prep roots
        if j['job'][:1] in 'acde' and j['job'][1:].isdigit(): assert '--cap-usd 120.0' in body
    assert 'final30.py block --job c0' in Path(firsts['c'][0]['script']).read_text()
    assert 'SUBMITTED' not in out


def test_parallel_chain(fake):
    jobs = F.plan_jobs(parallel=2, parts=1, cap=10)
    b = {j['job']: j for j in jobs if j['job'][:1] in 'ac' and j['job'][1:].isdigit()}
    assert ['afterany', b['a0']['name']] in b['a2']['deps'] and not b['a1']['deps']
    assert all(['afterany', b[f'a{k}']['name']] in b['c0']['deps'] for k in (3, 4)) and 'c1' not in b
    jobs2 = F.plan_jobs(parallel=2, parts=2, cap=10)
    conts = [j for j in jobs2 if j['job'] == 'a0' and j['part'] == 2]
    assert len(conts) == 1 and conts[0]['deps'] == [['afterany', 'f30-a0']]


def test_preflight_aborts_on_binary_hash(fake, monkeypatch):
    fake_bin = fake / 'codex'; fake_bin.write_text('#!/bin/sh\necho codex-cli 0.166.0\n')
    monkeypatch.setattr(N, 'CODEX', fake_bin)
    with pytest.raises(SystemExit) as e: F.main(['preflight'])
    assert 'b8a11fedf24b' in str(e.value)


def test_run_plan_deadline_guard():
    clock = {'t': 0.0}
    ran = []
    def run(item): ran.append(item); clock['t'] += 100; return 0
    items = [('fdj', 1, 'a', 1), ('sqv', 1, 'a', 2), ('int', 1, 'a', 3)]
    # 5750 s left: a 5400 s session + 300 s margin fits once (then 5650 s left: nothing else fits)
    results, skipped = F.run_plan(items, run, workers=1, deadline=5750, clock=lambda: clock["t"], margin=300)
    assert ran == [('fdj', 1, 'a', 1)] and set(skipped) == {('sqv', 1, 'a', 2), ('int', 1, 'a', 3)}
    results, skipped = F.run_plan(items, lambda i: 0, workers=3, deadline=10 ** 9, clock=lambda: 0.0)
    assert skipped == [] and set(results) == set(items)


def test_clean_partial(fake, monkeypatch):
    key = fake / 'key'; key.write_text('sk-secret-123\n'); monkeypatch.setitem(N.KEYS, 'codex', key)
    out = fake / 'out'; folder = out / 'runs/toy/query1'
    (folder / 'client').mkdir(parents=True); (folder / 'client/auth.json').write_text('{"OPENAI_API_KEY": "sk-secret-123"}')
    (folder / 'events.jsonl').write_text('{"x": "sk-secret-123"}\n')
    assert F.prepare_folder(folder, out) == 'cleaned'
    assert not folder.exists()
    [moved] = list(out.glob('excluded-attempts/*/toy/query1'))
    assert not (moved / 'client/auth.json').exists() and 'sk-secret-123' not in (moved / 'events.jsonl').read_text()
    assert json.loads((moved / 'excluded.json').read_text())['reason'].startswith('partial')
    folder.mkdir(parents=True); (folder / 'result.json').write_text(json.dumps({'status': 'completed'}))
    assert F.prepare_folder(folder, out) == 'done'
    (folder / 'result.json').write_text(json.dumps({'status': 'runtime_error'}))
    assert F.prepare_folder(folder, out) == 'done'                       # never rerun a recorded attempt by default
    assert F.prepare_folder(folder, out, rerun_infra=True) == 'cleaned' and not folder.exists()


def _events(path, commands, item_errors=2, top_errors=0):
    lines = [{'type': 'item.completed', 'item': {'type': 'error', 'message': 'hook trust bypassed'}} for _ in range(item_errors)]
    lines += [{'type': 'error', 'message': 'x'} for _ in range(top_errors)]
    lines += [{'type': 'item.completed', 'item': {'type': 'command_execution', 'command': c, 'exit_code': 0, 'aggregated_output': ''}} for c in commands]
    lines += [{'type': 'turn.completed', 'usage': {'input_tokens': 10, 'output_tokens': 1}}]
    Path(path).write_text(''.join(json.dumps(l) + '\n' for l in lines))


def test_run_fields_hooks_and_errors(tmp_path):
    f = tmp_path / 'q'; f.mkdir()
    _events(f / 'events.jsonl', ['ls', 'python q.py'])
    rows = [{'step': 1, 'tool_use_id': 'a', 'probe': 'P1', 'would_notice': True, 'delivered': True, 'round': 1},
            {'step': 1, 'tool_use_id': 'a', 'probe': 'P2', 'would_notice': True, 'delivered': False, 'duplicate': False, 'round': 1},
            {'step': 2, 'tool_use_id': 'b', 'would_notice': False, 'delivered': False, 'duplicate': True, 'round': 1},
            {'step': 3, 'error': 'bad_input'}]
    (f / 'midrun_checks.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    (f / 'probe_state.json').write_text(json.dumps({'delivered_keys': ['k'], 'delivered_count': 1}))
    v = F.run_fields(f, 'prb', {'status': 'completed', 'api_errors': 0})
    assert v['hook_fires'] == 3 and v['hook_rows'] == 4 and v['delivered'] == 1 and v['delivered_steps'] == 1
    assert v['would_notice'] == 2 and v['duplicates'] == 1 and v['hook_errors'] == 1 and v['probe_delivered_count'] == 1
    assert v['item_error_events'] == 2 and v['api_errors_top_level'] == 0 and v['reach'] is True
    assert v['command_events'] == 2


def test_api_errors_only_top_level(tmp_path):
    from run import stats
    _events(tmp_path / 'e.jsonl', ['ls'], item_errors=2, top_errors=0)
    assert stats(tmp_path / 'e.jsonl')[0]['api_errors'] == 0
    _events(tmp_path / 'e.jsonl', ['ls'], item_errors=2, top_errors=1)
    assert stats(tmp_path / 'e.jsonl')[0]['api_errors'] == 1
    assert F.run_fields(tmp_path, 'n0', {})['api_errors_top_level'] == 0      # no events.jsonl in tmp_path itself


def test_run_fields_staged_reads(tmp_path):
    f = tmp_path / 'q'; f.mkdir()
    _events(f / 'events.jsonl', ['ls', "bash -lc 'sqlite3 derived/derived.sqlite \".tables\"'", 'cat ./derived/README.md',
                                 'python -c "select * from x as derived"'])
    v = F.run_fields(f, 'der', {'method_inputs_staged': True})
    assert v['staged_read_commands'] == 2 and v['staged_read'] and v['staged_readme_read'] and v['reach'] is True
    _events(f / 'events.jsonl', ['ls'])
    _events(f / 'events_round2.jsonl', ['cat dabcheck_prep/README.md'])
    v = F.run_fields(f, 'fdj', {'method_inputs_staged': False})
    assert v['staged_read_commands'] == 1 and v['reach'] is False
    v = F.run_fields(f, 'sqv', {'verify_rejected': True, 'round2_ran': True, 'round2_passed': False})
    assert v['reach'] is True and 'staged_read' not in v


def _result(out, ds, q, code, trial, passed, **kw):
    f = out / 'runs' / ds / f'query{q}'; f.mkdir(parents=True)
    _events(f / 'events.jsonl', ['ls'])
    (f / 'grading.json').write_text(json.dumps({'passed': passed, 'status': 'scored'}))
    (f / 'commands.json').write_text('[]')
    r = {'model': 'gpt-5.6-terra', 'dataset': ds, 'query': q, 'trial': trial, 'condition': 'x', 'method': code, 'status': 'completed',
         'grading_status': 'scored', 'passed': passed, 'duration_s': 10.0, 'estimated_cost_usd': None, 'answer': 'a', **kw}
    (f / 'result.json').write_text(json.dumps(r))


def test_finalize_pilot_and_per_question(fake, monkeypatch):
    monkeypatch.setattr(F, 'RESULTS', fake / 'results')
    for code in ('der',):
        out = F.out_dir(code, 1, pilot=True)
        _result(out, 'cve', 1, code, 1, True, method_inputs_staged=True)
        _result(out, 'krama', 10, code, 1, False, method_inputs_staged=False)
        rep = F.finalize_one(code, 1, pilot=True)
        assert rep['finished'] == 2 and rep['correct'] == 1
        rows = list(csv.DictReader((out / 'reports/method_runs.csv').open()))
        assert {r['dataset'] for r in rows} == {'cve', 'krama'} and 'staged_read' in rows[0] and 'hook_fires' in rows[0]
        assert (out / 'reports/runs.csv').exists()
    # per-question s_m(q) over the trials of a code
    out = F.out_dir('prb', 1)                                   # one trial per method: s_m(q) in {0, 1}
    for (ds, q), p in zip([('cve', 6), ('imdb', 8)], (True, False)): _result(out, ds, q, 'prb', 1, p)
    _result(F.out_dir('prb', 2), 'cve', 6, 'prb', 2, True)       # a trial outside PLAN is never counted
    table = F.per_question(['prb'], [('cve', 6), ('imdb', 8)])
    by = {(r['dataset'], r['query']): r for r in table}
    assert by[('cve', 6)]['s'] == 1 and by[('imdb', 8)]['s'] == 0 and by[('cve', 6)]['trials'] == 1


def test_finalize_refuses_incomplete(fake):
    out = F.out_dir('prb', 1)
    _result(out, 'cve', 6, 'prb', 1, True)
    with pytest.raises(AssertionError, match='Coverage'): F.finalize_one('prb', 1)


# ------------------------------------------------------------------ fix round 1

def test_clean_partial_resets_checker_ledger(fake):
    from dabcheck.midrun.ledger import Ledger
    out = F.out_dir('int', 1); folder = out / 'runs/cve/query6'; (folder / 'work').mkdir(parents=True)
    led = Ledger(out / 'midrun-ledger.json')
    led.charge('cve/query6', 0.15); led.charge('imdb/query8', 0.05)
    assert led.remaining('cve/query6') == 0.0
    assert F.prepare_folder(folder, out) == 'cleaned'
    assert led.remaining('cve/query6') == pytest.approx(0.15)            # the rerun gets the full per-question budget
    assert led.remaining('imdb/query8') == pytest.approx(0.10)           # other questions untouched
    d = json.loads((out / 'midrun-ledger.json').read_text())
    assert d['total'] == pytest.approx(0.05) and d['excluded'][0]['qkey'] == 'cve/query6'
    [ex] = list(out.glob('excluded-attempts/*/cve/query6/excluded.json'))
    assert json.loads(ex.read_text())['ledger_reset'] == {'qkey': 'cve/query6', 'usd': pytest.approx(0.15)}


def test_clean_partial_without_ledger(fake):
    out = F.out_dir('fdj', 1); folder = out / 'runs/cve/query6'; folder.mkdir(parents=True)
    assert F.prepare_folder(folder, out) == 'cleaned'
    [ex] = list(out.glob('excluded-attempts/*/cve/query6/excluded.json'))
    assert json.loads(ex.read_text())['ledger_reset'] is None and not (out / 'midrun-ledger.json').exists()


def test_failure_watchers_and_kill_on_invalid_dep(fake):
    jobs = F.plan_jobs(parallel=2, parts=2, cap=10)
    by = {j['name']: j for j in jobs}
    for j in jobs:
        if j['deps']: assert '#SBATCH --kill-on-invalid-dep=yes' in j['body'], j['name']
    watch = [j for j in jobs if j['job'] == 'watch']
    want = {('afternotok', f'f30-a{k}-p2') for k in range(5)} | {('afternotok', f'f30-{j}-p2') for j in ('c0', 'd0', 'e0')} \
        | {('afternotok', 'f30-finalize')}
    assert {tuple(j['deps'][0]) for j in watch} == want
    assert 'final30.py mark --marker BLOCK_FAILED_a3' in [j for j in watch if j['deps'] == [['afternotok', 'f30-a3-p2']]][0]['body']
    assert all(j['job'] == 'watch' for j in jobs[jobs.index(by['f30-finalize']) + 1:])


def test_mark_writes_marker(fake, monkeypatch):
    monkeypatch.setenv('SLURM_JOB_ID', '42')
    F.main(['mark', '--marker', 'BLOCK_FAILED_a1', '--job', 'f30-a1-p2'])
    m = json.loads((F.study_dir() / 'BLOCK_FAILED_a1.json').read_text())
    assert m['marker'] == 'BLOCK_FAILED_a1' and m['failed_job'] == 'f30-a1-p2' and 'recovery' in m


def test_finalize_filter_does_not_overwrite_study_outputs(fake, monkeypatch):
    monkeypatch.setattr(F, 'RESULTS', fake / 'results')
    dest = fake / 'results/terra-final30'; dest.mkdir(parents=True)
    (dest / 'per_question.csv').write_text('full\n'); (dest / 'funnel.json').write_text('{"complete": true}')
    with pytest.raises(SystemExit): F.main(['finalize', '--code', 'prb', '--trial', '1'])     # incomplete: exit 1
    assert (dest / 'per_question.csv').read_text() == 'full\n' and json.loads((dest / 'funnel.json').read_text()) == {'complete': True}
    f = json.loads((dest / 'funnel.prb-t1.json').read_text())
    assert f['complete'] is False and f['filter'] == {'code': 'prb', 'trial': 1, 'label': None, 'stage': None}
    assert (dest / 'per_question.prb-t1.csv').exists()


def test_block_lock(fake, monkeypatch, capsys):
    monkeypatch.setenv('SLURM_JOB_ID', '7')
    held = F.block_lock('b1')
    assert held is not None
    assert F.block_lock('b1') is None                                    # a second holder is refused
    assert F.main(['block', '--job', 'b1', '--cap-usd', '5']) == 0
    assert 'JOB_LOCKED b1' in capsys.readouterr().out
    other = F.block_lock('b2'); assert other is not None                 # other blocks are independent
    held.close(); other.close()
    again = F.block_lock('b1'); assert again is not None; again.close()
