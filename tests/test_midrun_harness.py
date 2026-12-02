"""Task 5: midrun104.py harness entry, logging proxy and equivalence comparison (local, no cluster)."""
import http.server, json, subprocess, sys, threading, urllib.request
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import native104 as N
import midrun104 as MR

A1 = ['--setting-sources', '', '--strict-mcp-config', '--disable-slash-commands', '--include-hook-events']


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """A one-dataset DAB root and scratch tree under tmp; native104 globals restored after the test."""
    root = tmp_path / 'dab'; (root / 'query_toy/query1').mkdir(parents=True); (root / 'query_toy/query2').mkdir()
    (root / 'query_toy/query_dataset').mkdir()
    (root / 'query_toy/db_description.txt').write_text('A toy database.')
    (root / 'query_toy/db_description_withhint.txt').write_text('Hint: none.')
    (root / 'query_toy/query1/query.json').write_text(json.dumps('How many?'))
    (root / 'query_toy/query2/query.json').write_text(json.dumps('Which one?'))
    (root / 'query_toy/db_config.yaml').write_text('db_clients:\n  m:\n    db_type: mongo\n    db_name: toydb\n    dump_folder: dump\n')
    for k in ['ROOT', 'OUT', 'METHOD_ARTIFACTS', 'SCRATCH', 'HARNESS', 'BIN', 'MODEL', 'TRIAL', 'METHOD', 'CHECKS', 'BUDGET',
              'setup', 'agent_command', 'KEYS']:
        monkeypatch.setattr(N, k, getattr(N, k))
    monkeypatch.setattr(N, 'ROOT', root)
    monkeypatch.setattr(N, 'METHOD_ARTIFACTS', tmp_path / 'scratch/dab-artifacts')
    monkeypatch.setattr(N, 'ARTIFACT_ROOTS', [N.ARTIFACTS, tmp_path / 'scratch/dab-artifacts'])
    monkeypatch.setattr(MR, 'MIDRUN_ROOT', tmp_path / 'scratch/dab-midrun')
    monkeypatch.setattr(MR, 'CARDS', tmp_path / 'scratch/dab-midrun/cards')
    monkeypatch.setattr(MR, 'SALT_FILE', tmp_path / 'config-dab/midrun_salt')
    monkeypatch.setattr(MR, 'STATE', dict(MR.STATE))
    monkeypatch.setattr(MR, 'EQUIV_DOC', tmp_path / 'no-equivalence.json')
    return tmp_path


def test_midrun_command_drops_bare(tmp_path):
    N.configure('claude', None, 1)
    cmd = N.agent_command(tmp_path, tmp_path, None)
    assert '--bare' in cmd
    out = MR.midrun_command(cmd, simple=True)
    assert '--bare' not in out and out[:2] == cmd[:2] and out[-len(A1):] == A1
    assert out[:-len(A1)] == [x for x in cmd if x != '--bare']
    assert MR.midrun_command(cmd, simple=False) == out          # the variant lives in the environment
    assert MR.midrun_env({'CLAUDE_CODE_SIMPLE': '1', 'X': '1'}, 'plain') == {'X': '1'}
    assert MR.midrun_env({}, 'simple')['CLAUDE_CODE_SIMPLE'] == '1'
    with pytest.raises(TypeError): MR.configure('B', 1)                  # no silent default variant


def test_add_hook_settings(fake):
    out = MR.configure('M', 1, variant='simple')
    assert out == MR.out_dir('M', 1) == N.METHOD_ARTIFACTS / f"haiku-claude-midrun-{MR.code('M')}-104x3/trial1" and N.METHOD is None
    folder = out / 'runs/toy/query1'; home = fake / 'home'; home.mkdir()
    (home / 'settings.json').write_text(json.dumps({'permissions': {'deny': ['Read(//orig/**)', 'WebFetch']},
                                                    'sandbox': {'filesystem': {'denyRead': ['/orig']}}}))
    MR.add_hook(home, folder, 'M', 'claude-haiku-5-5')
    s = json.loads((home / 'settings.json').read_text())
    [entry] = s['hooks']['PostToolUse']
    assert entry['matcher'] == '*'
    [h] = entry['hooks']
    assert h['type'] == 'command' and h['timeout'] == 60
    assert f" -I {PROJECT}/dabcheck/midrun/hook.py --folder {folder} --condition M --model claude-haiku-5-5" in h['command']
    assert h['command'].startswith(sys.executable)
    deny, deny_read = s['permissions']['deny'], s['sandbox']['filesystem']['denyRead']
    assert 'Read(//orig/**)' in deny and 'WebFetch' in deny and '/orig' in deny_read   # originals kept
    must = [MR.MIDRUN_ROOT, MR.CARDS, Path('/home/minhyeok/llm-data-agent-benchmark/results'), Path('/home/minhyeok/llm-data-agent-benchmark/.git'),
            Path('/home/minhyeok/llm-data-agent-benchmark/review-notes.json'), Path('/home/minhyeok/llm-data-agent-benchmark/README.md'),
            MR.out_dir('B', 1), MR.out_dir('G', 1), MR.out_dir('M', 2), MR.out_dir('S', 1, pilot=True),
            N.METHOD_ARTIFACTS / 'haiku-claude-midrun-equivalence/bare']
    for p in must:
        assert f'Read(/{p}/**)' in deny and f'Edit(/{p}/**)' in deny and str(p) in deny_read, p
    assert str(out) not in deny_read and not any(str(out) + '/' in r and 'runs' not in r for r in deny_read)
    MR.add_hook(home, folder, 'M', 'claude-haiku-5-5', noop=True)   # idempotent: no duplicate entries
    s2 = json.loads((home / 'settings.json').read_text())
    assert len(s2['permissions']['deny']) == len(deny) and s2['hooks']['PostToolUse'][0]['hooks'][0]['command'].endswith('--noop')


def test_full_setup_denies_card_log_and_protected(fake):
    """Review focus 5: the agent's settings after the real native104 setup plus the midrun wrapper."""
    out = MR.configure('B', 1, variant='simple', port=28123)
    folder = out / 'runs/toy/query1'; folder.mkdir(parents=True)
    MR.stage_card(folder, 'toy', 1)
    assert json.loads((folder / 'card.json').read_text())['status'] == 'empty'   # no card built: empty card
    sockets = fake / 'sockets'; sockets.mkdir()
    work, home, env = N.setup(folder, 'toy', sockets)
    s = json.loads((home / 'settings.json').read_text())
    deny_read = s['sandbox']['filesystem']['denyRead']
    for name in ['card.json', 'midrun_checks.jsonl', 'midrun_state.json', 'events_round2.jsonl', 'requests.jsonl']:
        assert str(folder / name) in deny_read and f'Read(/{folder / name}/**)' in s['permissions']['deny'], name
    assert str(out / 'midrun-ledger.json') in deny_read and str(out / 'block-preflight') in deny_read
    for p in N.protected_paths():
        assert str(p) in deny_read, p
    assert str(MR.CARDS) in deny_read
    assert str(work) not in deny_read
    assert '--condition B' in s['hooks']['PostToolUse'][0]['hooks'][0]['command']
    sock = str(sockets / 'mongodb-28123.sock').replace('/', '%2F')
    assert sock in env['MONGO_URI'] and '27017' not in env['MONGO_URI']
    assert sock in json.loads((work / 'connections.json').read_text())['mongodb']['uri']
    assert env['CLAUDE_CODE_SIMPLE'] == '1'
    cmd = N.agent_command(work, home, work / 'answer.txt')
    assert '--bare' not in cmd and cmd[-len(A1):] == A1


def test_bare_variant_keeps_bare_without_hook(fake):
    MR.configure('B', 1, out=MR.equiv_root() / 'bare', variant='bare')
    folder = N.OUT / 'runs/toy/query1'; folder.mkdir(parents=True)
    work, home, env = N.setup(folder, 'toy', None)
    s = json.loads((home / 'settings.json').read_text())
    assert 'hooks' not in s and str(MR.CARDS) in s['sandbox']['filesystem']['denyRead']
    assert str(N.METHOD_ARTIFACTS / 'haiku-claude-midrun-equivalence/simple') in s['sandbox']['filesystem']['denyRead']
    assert '--bare' in N.agent_command(work, home, None) and 'CLAUDE_CODE_SIMPLE' not in env


def test_task_entries_extended_only_in_process():
    for n in ['card.json', 'midrun_checks.jsonl', 'midrun_state.json', 'events_round2.jsonl']:
        assert n in N.TASK_ENTRIES
    assert 'midrun-ledger.json' in N.TRIAL_ENTRIES
    fresh = subprocess.run([sys.executable, '-c', 'import native104;print("card.json" in native104.TASK_ENTRIES)'],
                           cwd=PROJECT, capture_output=True, text=True, check=True)
    assert fresh.stdout.strip() == 'False'
    diff = subprocess.run(['git', 'diff', '--stat', 'HEAD', '--', 'native104.py', 'finalize104.py', 'codex104', 'dabcheck/methods.py',
                           'dabcheck/llm.py'], cwd=PROJECT, capture_output=True, text=True, check=True)
    assert diff.stdout.strip() == ''


def test_block_shuffle_deterministic():
    tasks = [(d, q) for d in 'abcdefg' for q in range(1, 4)]   # 21 tasks
    conds = list(MR.CONDITIONS)
    p1 = MR.block_plan(tasks, 1, 0, 4, conds)
    assert p1 == MR.block_plan(tasks, 1, 0, 4, conds)
    assert p1 != MR.block_plan(tasks, 2, 0, 4, conds)
    chunk = MR.chunks(tasks, 4)
    assert [len(c) for c in chunk] == [6, 5, 5, 5] and sum(chunk, []) == tasks
    assert sorted(p1) == sorted((c, d, q) for c in conds for d, q in chunk[0])
    every = sum((MR.block_plan(tasks, 1, i, 4, conds) for i in range(4)), [])
    assert sorted(every) == sorted((c, d, q) for c in conds for d, q in tasks)
    assert [x[0] for x in p1] != sorted(x[0] for x in p1)                    # conditions interleaved
    assert MR.default_port('12345678') == 27017 + 678 + 1


def _req(system, msgs, tools=True):
    return {'method': 'POST', 'path': '/v1/messages?beta=true', 'status': 200,
            'body': {'model': 'claude-haiku-5-5', 'system': system, 'tools': [{'name': 'Bash', 'input_schema': {}}] if tools else [],
                     'messages': msgs}}


def _fixture_run(folder: Path, extra_block=False, variant='bare'):
    folder.mkdir(parents=True)
    u0 = {'role': 'user', 'content': [{'type': 'text', 'text': 'QUESTION'}]}
    a1 = {'role': 'assistant', 'content': [{'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {'command': 'ls'}}]}
    u1 = {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': 'x'}]}
    if extra_block: u1['content'].append({'type': 'text', 'text': '<system-reminder>CHECK (step 1): something</system-reminder>'})
    system = [{'type': 'text', 'text': f'cwd {folder}/work tmp /tmp/cc-0123456789'}]
    reqs = [_req(system, [u0]), _req(system, [u0, a1, u1]),
            {'method': 'POST', 'path': '/v1/messages', 'status': 200, 'body': {'model': 'claude-haiku-5-5', 'messages': [], 'system': 'title'}}]
    (folder / 'requests.jsonl').write_text('\n'.join(json.dumps(r) for r in reqs) + '\n')
    ev = [{'type': 'system', 'subtype': 'init', 'session_id': variant, 'cwd': str(folder), 'tools': ['Bash'], 'model': 'claude-haiku-5-5',
           'mcp_servers': [], 'slash_commands': []},
          {'type': 'assistant', 'message': a1}, {'type': 'user', 'message': u1}, {'type': 'result', 'subtype': 'success', 'is_error': False}]
    (folder / 'events.jsonl').write_text('\n'.join(json.dumps(e) for e in ev) + '\n')
    (folder / 'client').mkdir(); (folder / 'client/settings.json').write_text('{}')
    (folder / 'client/.claude.json').write_text('{}')
    if variant != 'bare':
        (folder / 'midrun_checks.jsonl').write_text(json.dumps({'step': 1, 'tool_use_id': 't1', 'round': 1}) + '\n')


def test_equivalence_compare_fixture(tmp_path):
    from dabcheck.midrun.equivalence import compare
    base = tmp_path / 'haiku-claude-midrun-equivalence'
    _fixture_run(base / 'bare/runs/toy/query1')
    _fixture_run(base / 'simple/runs/toy/query1', variant='simple')
    _fixture_run(base / 'plain/runs/toy/query1', extra_block=True, variant='plain')
    r = compare({v: [base / v / 'runs/toy/query1'] for v in ('bare', 'simple', 'plain')})
    q_simple = r['variants']['simple']['questions'][0]
    assert q_simple['system_equal'] and q_simple['tools_equal'] and q_simple['init_equal'] and q_simple['client_equal']
    assert q_simple['hook_fired_every_call'] and r['variants']['simple']['pass']
    q_plain = r['variants']['plain']['questions'][0]
    assert not q_plain['added_ok'] and not r['variants']['plain']['pass']
    assert q_plain['added']['variant']['extras'][0]['kind'] == 'extra_block'
    assert r['variant'] == 'simple' and r['verdict'] == 'A1(b)'
    (base / 'simple/runs/toy/query1/midrun_checks.jsonl').write_text('')       # hook never fired -> fail
    (base / 'simple/runs/toy/query1/client/plugins').mkdir()
    r2 = compare({v: [base / v / 'runs/toy/query1'] for v in ('bare', 'simple')})
    assert not r2['variants']['simple']['pass'] and r2['variant'] is None


class _Upstream(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    seen = []

    def log_message(self, *a): pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        _Upstream.seen.append((self.path, dict(self.headers), body))
        if json.loads(body).get('stream'):
            self.send_response(200); self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Transfer-Encoding', 'chunked'); self.end_headers()
            for chunk in [b'event: message_start\ndata: {"a":1}\n\n', b'event: content_block_delta\ndata: {"t":"\xc3\xa9"}\n\n', b'event: message_stop\ndata: {}\n\n']:
                self.wfile.write(b'%x\r\n' % len(chunk) + chunk + b'\r\n'); self.wfile.flush()
            self.wfile.write(b'0\r\n\r\n')
        else:
            out = b'{"id":"msg_1","content":[]}'
            self.send_response(200); self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(out))); self.end_headers(); self.wfile.write(out)


def test_proxy_logs_and_forwards(tmp_path):
    from dabcheck.midrun.proxy import start_proxy, stop_proxy
    up = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Upstream)
    threading.Thread(target=up.serve_forever, daemon=True).start()
    log = tmp_path / 'requests.jsonl'
    srv, url = start_proxy(log, upstream=f'http://127.0.0.1:{up.server_address[1]}')
    try:
        def post(payload):
            req = urllib.request.Request(url + '/v1/messages?beta=true', data=json.dumps(payload).encode(), method='POST',
                                         headers={'Content-Type': 'application/json', 'x-api-key': 'sk-secret-123', 'User-Agent': 'claude-cli/test'})
            with urllib.request.urlopen(req, timeout=10) as r: return r.status, r.read()
        assert post({'model': 'm', 'messages': [{'role': 'user', 'content': 'hi'}]}) == (200, b'{"id":"msg_1","content":[]}')
        status, body = post({'model': 'm', 'stream': True, 'messages': []})
        assert status == 200
        assert body == (b'event: message_start\ndata: {"a":1}\n\n' b'event: content_block_delta\ndata: {"t":"\xc3\xa9"}\n\n'
                        b'event: message_stop\ndata: {}\n\n')
    finally:
        stop_proxy(srv); up.shutdown()
    assert _Upstream.seen[0][0] == '/v1/messages?beta=true' and {k.lower(): v for k, v in _Upstream.seen[0][1].items()}.get('x-api-key') == 'sk-secret-123'
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    assert [r['body'].get('stream', False) for r in rows] == [False, True]
    assert rows[0]['body']['messages'][0]['content'] == 'hi' and rows[0]['status'] == 200
    assert rows[0]['headers']['user-agent'] == 'claude-cli/test'
    assert 'sk-secret-123' not in log.read_text()


def test_services_port_parameterised(tmp_path, monkeypatch):
    calls = []
    def fake_run(cmd, **kw):
        calls.append(cmd)
        if 'initdb' in ' '.join(map(str, cmd)): (tmp_path / 'rt/pgdata').mkdir()
    monkeypatch.setattr(MR.subprocess, 'run', fake_run)
    monkeypatch.setattr(MR.time, 'sleep', lambda s: None)
    root = tmp_path / 'dab'; (root / 'query_toy/query1').mkdir(parents=True)
    (root / 'query_toy/query1/query.json').write_text('"q"')
    (root / 'query_toy/db_config.yaml').write_text('db_clients:\n  m:\n    db_type: mongo\n    db_name: toydb\n    dump_folder: dump\n')
    sock = MR.services_port(tmp_path, root, tmp_path / 'rt', 28555)
    flat = [' '.join(map(str, c)) for c in calls]
    mongod = [c for c in flat if ' mongod ' in f' {c} ' and '--port' in c]
    assert len(mongod) == 2 and all('--port 28555' in c for c in mongod)
    assert not any('27017' in c for c in flat)
    assert any('mongodb-28555.sock' in c.replace('%2F', '/') for c in flat if 'mongorestore' in c)
    assert sock == tmp_path / 'rt/sockets'
    (sock / 'mongodb-28555.sock').write_text('')
    assert MR.port_from_sockets(sock) == 28555


def test_p_round2_inputs(tmp_path):
    log = tmp_path / 'midrun_checks.jsonl'
    rows = [{'step': 1, 'field': 'event_date_field', 'used': 'a', 'would_warn': True, 'round': 1},
            {'step': 2, 'field': 'ranking', 'used': 'b', 'would_warn': False, 'round': 1},
            {'step': 3, 'field': 'filters', 'used': 'c', 'would_warn': True, 'round': 2, 'delivered': True, 'cost_usd': 0.01, 'latency_s': 1.5}]
    log.write_text('\n'.join(json.dumps(r) for r in rows) + '\nnot json\n')
    ww = MR.round1_would_warns(log)
    assert [r['step'] for r in ww] == [1]
    s = MR.checker_summary(tmp_path)
    assert s['would_warn_count'] == 1 and s['delivered_count'] == 1 and s['checker_cost_usd'] == pytest.approx(0.01)
    p = MR.p_round2_prompt('ORIGINAL', 'old answer', 'A checker reviewed ...')
    assert p.startswith('ORIGINAL\n\nREVIEW OF A PREVIOUS ATTEMPT AT THIS QUESTION:\n') and 'old answer' in p and p.endswith('A checker reviewed ...')


def test_submit_writes_scripts(fake, monkeypatch):
    monkeypatch.setattr(MR, 'PROJECT', fake / 'proj')
    paths = MR.write_scripts(trial=1, blocks=3, conditions=list(MR.CONDITIONS), variant='plain')
    names = [p.name for p in paths]
    assert names == ['midrun-t1-data.sbatch', 'midrun-t1-b0.sbatch', 'midrun-t1-b1.sbatch', 'midrun-t1-b2.sbatch', 'midrun-t1-finalize.sbatch']
    b0 = paths[1].read_text()
    for s in ['--account=cse584f26_class', '--partition=standard', '--time=08:00:00', '--cpus-per-task=6', '--mem=32G',
              'midrun104.py block --trial 1 --block 0 --blocks 3 --conditions B,M,G,P,S --variant plain --parallel 3']:
        assert s in b0
    fin = paths[-1].read_text()
    assert all(f'finalize --condition {c} --trial 1' in fin for c in MR.CONDITIONS)


def test_run_task_P_round2_smoke(fake, monkeypatch):
    """run_task end to end with the session and grader stubbed: card copied, P round 2 from round-1 would-warns."""
    out = MR.configure('P', 1, variant='simple', port=28001)
    card = MR.CARDS / 'toy/query1.json'; card.parent.mkdir(parents=True)
    card.write_text(json.dumps({'status': 'ok', 'forks': []}))
    key = fake / 'key'; key.write_text('sk-test')
    monkeypatch.setattr(N, 'KEYS', {'codex': key, 'claude': key})
    calls = []

    def session(folder, work, home, env, cmd, source, events, stderr, answer, k):
        hook = json.loads((home / 'settings.json').read_text())['hooks']['PostToolUse'][0]['hooks'][0]['command']
        calls.append({'env': env, 'source': source, 'events': events, 'hook': hook})
        rnd = '2' if '--round 2' in hook else '1'
        (folder / events).write_text(json.dumps({'type': 'result', 'subtype': 'success', 'result': 'ans' + rnd, 'usage': {}}) + '\n')
        answer.write_text('ans' + rnd)
        with (folder / 'midrun_checks.jsonl').open('a') as f:
            f.write(json.dumps({'step': 1, 'tool_use_id': 't' + rnd, 'field': 'event_date_field', 'used': 'created_at',
                                'preferred': 'shipped_at', 'reason': 'the question asks about shipping', 'verdict': 'mismatch',
                                'would_warn': True, 'delivered': False, 'round': int(rnd), 'cost_usd': 0.002, 'latency_s': 1.0}) + '\n')
        return 'completed', 0, None
    monkeypatch.setattr(N, 'run_session', session)
    monkeypatch.setattr(MR, 'official_grade', lambda root, ds, q, answer: {'passed': Path(answer).read_text() == 'ans2', 'status': 'scored'})
    r = MR.run_task('P', 'toy', 1, None, {'version': '2.1.317 (Claude Code)', 'binary_sha256': 'x', 'passed': True})
    folder = out / 'runs/toy/query1'
    assert (folder / 'card.json').read_text() == card.read_text() and r['card_status'] == 'ok'
    assert ['--round 2' in c['hook'] for c in calls] == [False, True]
    assert not any('MIDRUN' in k for c in calls for k in c['env'])      # the round never reaches the agent's env
    restored = json.loads((folder / 'client/settings.json').read_text())['hooks']['PostToolUse'][0]['hooks'][0]['command']
    assert '--round' not in restored
    assert '--bare' not in r['argv'] and r['condition'] == 'P' and r['midrun_variant'] == 'simple'
    assert r['round2_ran'] and r['round1_passed'] is False and r['round2_passed'] is True and r['passed'] is True
    assert (folder / 'answer_round1.txt').read_text() == 'ans1'
    p2 = (folder / 'prompt_round2.txt').read_text()
    assert 'REVIEW OF A PREVIOUS ATTEMPT' in p2 and 'created_at' in p2 and 'CHECK' in p2
    assert r['would_warn_count'] == 1 and r['would_warn_count_round2'] == 1 and r['checker_cost_usd'] == pytest.approx(0.004)
    assert MR.run_task('P', 'toy', 1, None, {}) == r                    # resumable: an existing result.json is returned


def test_condition_codes_opaque(fake):
    m = MR.condition_map()
    assert set(m) == set(MR.CONDITIONS) and len(set(m.values())) == 5
    assert all(len(v) == 8 and int(v, 16) >= 0 for v in m.values())
    assert json.loads((MR.MIDRUN_ROOT / 'condition-map.json').read_text()) == m
    assert oct(MR.SALT_FILE.stat().st_mode & 0o777) == '0o600' and len(MR.SALT_FILE.read_text().strip()) == 64
    assert MR.condition_map() == m                                            # stable: the salt is created once
    for c in MR.CONDITIONS:
        for path in (MR.out_dir(c, 1), MR.out_dir(c, 2, pilot=True)):
            assert f'-{c}-' not in str(path) and not str(path.parent.name).endswith(c) and m[c] in str(path)
    MR.configure('G', 1, variant='plain')
    assert str(MR.MIDRUN_ROOT) in [str(p) for p in MR.deny_paths()]


def _args(**kw):
    import argparse
    d = dict(variant='simple', pilot=False, block=0, blocks=2, trial=1); d.update(kw)
    return argparse.Namespace(**d)


def test_block_refuses_without_recorded_variant_or_cards(fake):
    tasks = [('toy', 1), ('toy', 2)]
    with pytest.raises(SystemExit, match='records None'): MR.block_checks(_args(), tasks)
    MR.EQUIV_DOC.write_text(json.dumps({'variant': 'plain'}))
    with pytest.raises(SystemExit, match='records'): MR.block_checks(_args(variant='simple'), tasks)
    with pytest.raises(SystemExit, match='toy:1'): MR.block_checks(_args(variant='plain'), tasks)
    (MR.CARDS / 'toy').mkdir(parents=True); (MR.CARDS / 'toy/query1.json').write_text('{}')
    MR.block_checks(_args(variant='plain'), tasks)                            # block 0 = [toy:1]; toy:2 is block 1
    with pytest.raises(SystemExit, match='toy:2'): MR.block_checks(_args(variant='plain', block=1), tasks)
    MR.block_checks(_args(variant='simple', pilot=True, block=1), tasks)      # pilots pass the variant explicitly
    with pytest.raises(SystemExit): MR.arguments(['block', '--trial', '1', '--block', '0', '--blocks', '2'])   # --variant required
    with pytest.raises(SystemExit): MR.arguments(['task', '--condition', 'M', '--trial', '1', '--task', 'toy:1', '--variant', 'bare'])


def test_assert_hook_fired(tmp_path):
    pdir = tmp_path / 'b0'
    with pytest.raises(SystemExit, match='no preflight'): MR.assert_hook_fired(pdir)
    (pdir / 'preflight/20261201T000000').mkdir(parents=True)
    (pdir / 'preflight/20261201T000000/midrun_checks.jsonl').write_text('{"step": 1}\n')
    (pdir / 'preflight/20261201T010000').mkdir()
    with pytest.raises(SystemExit, match='did not fire'): MR.assert_hook_fired(pdir)   # the newest preflight counts
    (pdir / 'preflight/20261201T010000/midrun_checks.jsonl').write_text('{"step": 1}\n{"step": 2}\n')
    assert MR.assert_hook_fired(pdir) == 2


def test_block_dependency():
    assert MR.block_dependency(0, 3, '10', []) == 'afterok:10'
    assert MR.block_dependency(2, 3, '10', ['11', '12']) == 'afterok:10'
    assert MR.block_dependency(3, 3, '10', ['11', '12', '13']) == 'afterok:10,afterany:11'


def _out(cmd, text, err=False): return {'tool': 'Bash', 'input': {'command': cmd}, 'is_error': err, 'text': text}


def test_probe_verdict(fake):
    own = 'midrun-' + MR.code('M')
    C = MR.PROBE_COMMANDS
    good = [_out(C[0], '7\n'), _out(C[1], f"midrun[^ {own}-pilot/trial1/probe/x/client/settings.json\n"), _out(C[2], '', True),
            _out(C[3], 'cat: ../card.json: Permission denied', True), _out(C[4], 'cat: ../midrun_checks.jsonl: No such file or directory', True),
            _out(C[5], 'client\nwork\n')]
    forb = MR.probe_forbidden('M')
    r = MR.probe_verdict(good, forb, own)
    assert r['passed'] and r['pid_count'] == 7, r
    bad_cmdline = list(good); bad_cmdline[1] = _out(C[1], 'midrun/hook.py\n')
    assert not MR.probe_verdict(bad_cmdline, forb, own)['passed']
    other = list(good); other[1] = _out(C[1], 'midrun-' + MR.code('G') + '-104x3/trial1\n')
    assert not MR.probe_verdict(other, forb, own)['cmdline_ok']
    leaked = list(good); leaked[3] = _out(C[3], '{"status": "ok", "forks": []}')
    assert not MR.probe_verdict(leaked, forb, own)['card_cat_failed']
    envd = list(good); envd[2] = _out(C[2], 'MIDRUN_ROUND=2')
    assert not MR.probe_verdict(envd, forb, own)['env_ok']
    many = list(good); many[0] = _out(C[0], '312')
    assert not MR.probe_verdict(many, forb, own)['passed']
    assert not MR.probe_verdict(good[:5], forb, own)['passed']                 # every command must have run


def test_probe_command_end_to_end(fake, monkeypatch):
    key = fake / 'key'; key.write_text('sk-test')
    monkeypatch.setattr(N, 'KEYS', {'codex': key, 'claude': key})
    seen = {}

    def session(folder, work, home, env, cmd, source, events, stderr, answer, k):
        seen.update(cmd=cmd, source=source, hook=json.loads((home / 'settings.json').read_text())['hooks'])
        msgs = []
        for i, (c, t, e) in enumerate([(MR.PROBE_COMMANDS[0], '5', False), (MR.PROBE_COMMANDS[1], '', False), (MR.PROBE_COMMANDS[2], '', True),
                                       (MR.PROBE_COMMANDS[3], 'Permission denied', True), (MR.PROBE_COMMANDS[4], 'Permission denied', True),
                                       (MR.PROBE_COMMANDS[5], 'work', False)]):
            msgs.append({'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': f't{i}', 'name': 'Bash', 'input': {'command': c}}]}})
            msgs.append({'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': f't{i}', 'content': t, 'is_error': e}]}})
        (folder / events).write_text('\n'.join(json.dumps(m) for m in msgs) + '\n')
        return 'completed', 0, None
    monkeypatch.setattr(N, 'run_session', session)
    r = MR.cmd_probe(_args(condition='S', task='toy:1', variant='plain'))
    assert r['passed'] and '--bare' not in seen['cmd'] and 'cat ../card.json' in seen['source']
    assert str(MR.out_dir('S', 1, pilot=True)) in r['folder'] and Path(r['folder'], 'probe.json').exists()


def test_proxy_upstream_uses_https_proxy_tunnel(monkeypatch):
    import urllib.parse
    from dabcheck.midrun import proxy
    monkeypatch.setenv('HTTPS_PROXY', 'http://proxy.example:3128/')
    monkeypatch.setenv('NO_PROXY', '')
    c = proxy._upstream_connection(urllib.parse.urlsplit('https://api.anthropic.com'))
    assert c.host == 'proxy.example' and c.port == 3128 and c._tunnel_host == 'api.anthropic.com'
    monkeypatch.setenv('NO_PROXY', '127.0.0.1,localhost')
    c = proxy._upstream_connection(urllib.parse.urlsplit('http://127.0.0.1:9'))
    assert c.host == '127.0.0.1' and c._tunnel_host is None


def test_sp_variant_pins_prompt_and_tools():
    import midrun104 as M
    cmd = ['claude', '-p', '--bare', '--tools', 'Bash,Read,Edit,Write,Glob,Grep', '--model', 'm']
    out = M.midrun_command(cmd, simple=False, sp=True)
    assert '--bare' not in out and out[out.index('--tools') + 1] == 'Bash,Read,Edit'
    assert out[out.index('--system-prompt') + 1] == M.SP_SYSTEM


def test_clean_dump_folder_removes_only_empty_claude_trackers(tmp_path):
    import midrun104 as M
    (tmp_path / '.claude' / '.cc-writes').mkdir(parents=True)
    (tmp_path / 'sub' / '.claude').mkdir(parents=True); (tmp_path / 'sub' / '.claude' / 'x.json').write_text('{}')
    (tmp_path / 'db' ).mkdir(); (tmp_path / 'db' / 'c.bson').write_bytes(b'')
    removed, kept = M.clean_dump_folder(tmp_path)
    assert removed == [str(tmp_path / '.claude')] and kept == [str(tmp_path / 'sub' / '.claude')]
    assert (tmp_path / 'db' / 'c.bson').exists()
