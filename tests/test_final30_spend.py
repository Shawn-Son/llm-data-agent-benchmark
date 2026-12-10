"""final30 scope change 2026-12-04: the spend stop (study spend computed from files on disk, shared by every job)."""
import json, os, sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import native104 as N
import final30 as F
from dabcheck.llm import NOMINAL_PRICE
from tests.test_final30_runner import fake  # noqa: F401  (fixture)

PI, PO = NOMINAL_PRICE['gpt-5.6-terra']


def usd(inp, out): return (inp * PI + out * PO) / 1e6


def _session(folder, turns, result=True, verify=None, events='events.jsonl'):
    folder.mkdir(parents=True, exist_ok=True)
    lines = [{'type': 'thread.started'}] + [{'type': 'turn.completed', 'usage': {'input_tokens': i, 'cached_input_tokens': i // 2,
                                                                               'output_tokens': o}} for i, o in turns]
    with (folder / events).open('a') as f:
        for l in lines: f.write(json.dumps(l) + '\n')
    if verify is not None: (folder / 'verify.json').write_text(json.dumps({'cost_usd': verify}))
    if result: (folder / 'result.json').write_text(json.dumps({'status': 'completed'}))


def test_spend_from_files(fake):
    a = F.out_dir('int', 1); b = F.out_dir('sqv', 1)
    _session(a / 'runs/cve/query6', [(100_000, 2_000), (50_000, 1_000)])            # two turns, cached counted at full price
    _session(b / 'runs/cve/query6', [(200_000, 4_000)], verify=0.03)
    _session(b / 'runs/cve/query6', [(10_000, 500)], result=False, events='events_round2.jsonl')   # round 2 counts too
    _session(a / 'excluded-attempts/x/cve/query8', [(40_000, 1_000)], result=False)  # money spent on an excluded attempt
    (a / 'midrun-ledger.json').write_text(json.dumps({'questions': {'cve/query6': 0.02}, 'total': 0.02,
                                                      'excluded': [{'qkey': 'cve/query8', 'usd': 0.01}]}))
    s = F.spend()
    agent = usd(150_000, 3_000) + usd(210_000, 4_500) + usd(40_000, 1_000)
    assert s['agent_usd'] == pytest.approx(agent) and s['method_usd'] == pytest.approx(0.03 + 0.02 + 0.01)
    assert s['per_code']['int']['usd'] == pytest.approx(usd(150_000, 3_000) + usd(40_000, 1_000) + 0.03)
    assert s['per_code']['sqv']['usd'] == pytest.approx(usd(210_000, 4_500) + 0.03)
    assert s['per_phase']['rerunA'] == pytest.approx(s['per_code']['int']['usd']) and s['per_phase']['sqv'] == pytest.approx(s['per_code']['sqv']['usd'])
    assert s['running'] == 0 and s['reserved_usd'] == 0
    # a running session (folder, no result.json) is reserved at the mean finished-session agent cost
    (a / 'runs/imdb/query8/work').mkdir(parents=True)
    s2 = F.spend()
    assert s2['running'] == 1 and s2['reserved_usd'] == pytest.approx((usd(150_000, 3_000) + usd(210_000, 4_500)) / 2)
    assert s2['total_usd'] == pytest.approx(s['total_usd'] + s2['reserved_usd'])
    assert F.spend(pilot='pilot')['total_usd'] == 0                                  # the pilot root is counted apart


def test_run_plan_gate_stops_new_sessions():
    ran, allowed = [], {'n': 2}
    def gate(item):
        if allowed['n'] <= 0: return False
        allowed['n'] -= 1; return True
    items = [('int', 1, 'a', k) for k in range(5)]
    results, skipped = F.run_plan(items, lambda i: ran.append(i) or 0, workers=1, deadline=10 ** 9, clock=lambda: 0.0, gate=gate)
    assert ran == items[:2] and skipped == items[2:]


def test_block_spend_stop(fake, monkeypatch, capsys):
    monkeypatch.setenv('SLURM_JOB_ID', '9')
    F.mark_remaining_start()                                                          # the remaining-runs scope starts at 0
    _session(F.out_dir('der', 1) / 'runs/cve/query6', [(1_000_000, 10_000)])       # $1.35 nominal
    called = []
    monkeypatch.setattr(F, 'run_checks', lambda *a, **k: called.append(1) or {'passed': False, 'checks': {}})
    assert F.main(['block', '--job', 'a0', '--cap-usd', '1.0']) == 0
    out = capsys.readouterr().out
    line = [l for l in out.splitlines() if l.startswith('SPEND_STOP')][0]
    rec = json.loads(line.split(' ', 1)[1])
    assert rec['cap_usd'] == 1.0 and rec['total_usd'] == pytest.approx(usd(1_000_000, 10_000)) and rec['job'] == 'a0'
    marker = json.loads((F.study_dir() / 'SPEND_STOP.json').read_text())
    assert marker['total_usd'] == rec['total_usd'] and not called                    # no services, no checks, no session
    with pytest.raises(SystemExit): F.main(['block', '--job', 'a0'])                  # a study block needs a cap


def test_spend_command(fake, capsys):
    _session(F.out_dir('fdj', 1) / 'runs/cve/query6', [(100_000, 1_000)])
    F.main(['spend'])
    rec = json.loads(capsys.readouterr().out.split('SPEND', 1)[1])
    assert rec['per_code']['fdj']['usd'] == pytest.approx(usd(100_000, 1_000)) and set(rec['per_phase']) == set(F.STAGES)


def test_pilot_cap_in_spec(fake):
    F.main(['pilot', '--dry-run', '--cap-usd', '3'])
    spec = F.load_pilot_spec(F.pilot_spec_path('pilot'))
    assert spec['cap_usd'] == 3.0 and spec['codes'] == [] and spec['probe'] == 'int' and spec['questions'] == [('cve', 1)]


# ------------------------------------------------------------------ fix round (scope-change review Minors 1, 2)

def test_ledger_read_under_lock_and_never_zero_on_partial(fake, monkeypatch):
    out = F.out_dir('int', 1); out.mkdir(parents=True)
    p = out / 'midrun-ledger.json'
    p.write_text(json.dumps({'questions': {'cve/query6': 0.2}, 'total': 0.2}))
    from dabcheck.midrun import ledger as L
    seen = []
    real = L.locked_json
    def spy(path, default):
        seen.append(Path(path)); return real(path, default)
    monkeypatch.setattr(L, 'locked_json', spy)
    assert F._ledger_usd(p) == pytest.approx(0.2) and seen == [p]           # read under the hook's lock
    assert F._ledger_usd(out / 'none.json') == 0 and not (out / 'none.json').exists()   # absent: 0, never created
    # a half-written file (seen without the lock, e.g. a lock fallback) is retried, not counted as 0
    reads = {'n': 0}
    def flaky(path, default):
        reads['n'] += 1
        if reads['n'] == 1: raise ValueError('partial json')
        return real(path, default)
    monkeypatch.setattr(L, 'locked_json', flaky)
    assert F._ledger_usd(p) == pytest.approx(0.2) and reads['n'] == 2
    monkeypatch.setattr(L, 'locked_json', lambda path, default: (_ for _ in ()).throw(ValueError('still partial')))
    with pytest.raises(F.SpendUnreadable): F._ledger_usd(p)


def test_files_vanishing_mid_read_are_skipped(fake, monkeypatch):
    f = F.out_dir('der', 1) / 'runs/cve/query6'
    _session(f, [(100_000, 1_000)])
    real = Path.read_text
    def gone(self, *a, **k):
        if self.name == 'events.jsonl': raise FileNotFoundError(self)
        return real(self, *a, **k)
    monkeypatch.setattr(Path, 'read_text', gone)
    assert F._jsonl(f / 'events.jsonl') == []                                 # moved by another job: skipped
    assert F.spend()['agent_usd'] == 0


def test_gate_retries_then_refuses_without_raising(fake, monkeypatch, capsys):
    calls = {'n': 0}
    good = F.spend
    def flaky(pilot=False):
        calls['n'] += 1
        if calls['n'] == 1: raise OSError('moved')
        return good(pilot)
    monkeypatch.setattr(F, 'spend', flaky)
    assert F.spend_checked(False)['total_usd'] == 0 and calls['n'] == 2       # retried once
    monkeypatch.setattr(F, 'spend', lambda pilot=False: (_ for _ in ()).throw(OSError('gone')))
    monkeypatch.setattr(F.time, 'sleep', lambda s: None)
    assert F.spend_checked(False) is None                                     # unreadable: the caller refuses to start


def test_block_gate_refuses_when_spend_unreadable(fake, monkeypatch, capsys):
    monkeypatch.setenv('SLURM_JOB_ID', '11')
    monkeypatch.setattr(F, 'spend_checked', lambda pilot=False: None)
    monkeypatch.setattr(F, 'run_checks', lambda *a, **k: pytest.fail('must not start'))
    assert F.main(['block', '--job', 'c0', '--cap-usd', '50']) == 0
    out = capsys.readouterr().out
    assert 'SPEND_STOP' in out and json.loads((F.study_dir() / 'SPEND_STOP.json').read_text())['reason'] == 'spend unreadable'


def test_spend_stop_marker_written_atomically(fake, monkeypatch):
    seen = []
    real = os.replace
    monkeypatch.setattr(F.os, 'replace', lambda a, b: seen.append((str(a), str(b))) or real(a, b))
    F.spend_stop('a0', '1', 1.0, F.spend(), False, None)
    [(tmp, dest)] = [x for x in seen if x[1].endswith('SPEND_STOP.json')]
    assert str(os.getpid()) in tmp and json.loads(Path(dest).read_text())['cap_usd'] == 1.0


def test_isolation_session_is_not_running(fake):
    f = F.probe_folder('int', 'cve', 1)
    _session(f, [(100_000, 1_000)], result=False)
    (f / 'probe.json').write_text(json.dumps({'passed': True}))                # the probe writes probe.json, not result.json
    s = F.spend(pilot='pilot')
    assert s['running'] == 0 and s['reserved_usd'] == 0 and s['agent_usd'] == pytest.approx(usd(100_000, 1_000))
