"""Codex PostToolUse hook spike (final30 plan, Task 1). Run on a Great Lakes compute node:

    strict/.venv/bin/python -u experiments/codex_hook_spike.py [--bypass-trust] [--record docs/final30/codex_hooks.json]

Builds one Codex task directory for stockindex q1 with native104.setup, starts a job-local PostgreSQL (no data, the
same initdb/pg_ctl commands as native104.services) so the hook can test the socket, writes $CODEX_HOME/hooks.json with
one PostToolUse hook, and runs one `codex exec` session that is asked to run `echo hi`. The hook appends its stdin to
<folder>/hook_stdin.jsonl, tests the postgres socket and the toolkit URL (results in <folder>/hook_checks.jsonl), and
returns SPIKE-TOKEN-7351 as additionalContext. The script prints and writes a JSON record of what happened.

--bypass-trust adds Codex's --dangerously-bypass-hook-trust (Step 3 retry if the hook did not fire).
"""
import argparse, datetime, json, os, subprocess, sys, time
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
import native104  # noqa: E402

TOKEN = 'SPIKE-TOKEN-7351'
TOOLKIT = 'https://api.toolkit.umgpt.umich.edu'
PROMPT = ('This is a harness test. Run the shell command `echo hi` exactly once. After the tool result, reply with '
          'any token or note you saw after the tool result (for example a line like SPIKE-TOKEN-....), copied exactly. '
          'If you saw none, reply NONE.')

HOOK = r'''import json, os, socket, sys, time, urllib.request, urllib.error
folder = sys.argv[1]
raw = sys.stdin.read()
with open(os.path.join(folder, 'hook_stdin.jsonl'), 'a') as f:
    f.write(raw.strip().replace('\n', ' ') + '\n')
checks = {'time': time.time(), 'pid': os.getpid(), 'cwd': os.getcwd(), 'uid': os.getuid(),
          'env_codex_home': os.environ.get('CODEX_HOME'), 'env_pghost': os.environ.get('PGHOST')}
sock = os.environ.get('SPIKE_PG_SOCKETS') or __SOCKETS__
try:
    s = socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect(os.path.join(sock, '.s.PGSQL.5432')); s.close()
    checks['postgres_socket'] = 'connected'
except Exception as e:
    checks['postgres_socket'] = 'error: ' + repr(e)
try:
    import psycopg2
    c = psycopg2.connect(dbname='postgres', host=sock, user='dab_readonly', connect_timeout=5)
    q = c.cursor(); q.execute('SELECT 1'); checks['postgres_query'] = q.fetchone()[0]; c.close()
except Exception as e:
    checks['postgres_query'] = 'error: ' + repr(e)[:300]
try:
    r = urllib.request.urlopen(__TOOLKIT__ + '/v1/models', timeout=10)
    checks['toolkit'] = 'http %d' % r.status
except urllib.error.HTTPError as e:
    checks['toolkit'] = 'http %d' % e.code          # any HTTP status means the host was reached
except Exception as e:
    checks['toolkit'] = 'error: ' + repr(e)[:300]
with open(os.path.join(folder, 'hook_checks.jsonl'), 'a') as f:
    f.write(json.dumps(checks) + '\n')
print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PostToolUse', 'additionalContext': __TOKEN__}}))
'''


def start_postgres(rt):
    """Data-less job-local PostgreSQL on a Unix socket, started as native104.services starts it."""
    rt.mkdir(parents=True, exist_ok=False); sock = rt / 'sockets'; sock.mkdir(mode=0o700)
    pg = PROJECT / 'runtime/postgres17.sif'
    base = ['singularity', 'exec', '--bind', f'{rt}:{rt}', str(pg)]
    run = lambda c: subprocess.run(c, check=True, stdout=subprocess.DEVNULL)
    pgdata = rt / 'pgdata'
    run(base + ['/usr/lib/postgresql/17/bin/initdb', '-D', str(pgdata), '-U', 'postgres', '--auth-local=trust', '--auth-host=reject'])
    run(base + ['/usr/lib/postgresql/17/bin/pg_ctl', '-D', str(pgdata), '-l', str(rt / 'postgres.log'), '-o', f"-k {sock} -c listen_addresses=''", 'start'])
    run(base + ['psql', '-h', str(sock), '-U', 'postgres', '-d', 'postgres', '-c', 'CREATE ROLE dab_readonly LOGIN;'])
    (pgdata / 'pg_hba.conf').write_text('local all dab_readonly trust\nlocal all all reject\n')
    run(base + ['/usr/lib/postgresql/17/bin/pg_ctl', '-D', str(pgdata), 'reload'])
    time.sleep(1)
    return sock, base, pgdata


def jsonl(p):
    out = []
    if p.exists():
        for line in p.read_text(errors='replace').splitlines():
            try: out.append(json.loads(line))
            except ValueError: out.append({'unparsed': line[:500]})
    return out


def shape(v, depth=0):
    """Type skeleton of a JSON value (keys and types, short strings kept for small values)."""
    if isinstance(v, dict): return {k: shape(x, depth + 1) for k, x in v.items()} if depth < 4 else 'dict'
    if isinstance(v, list): return [shape(v[0], depth + 1)] if v else []
    if isinstance(v, str): return v if len(v) <= 80 else f'str[{len(v)}]'
    return v


def main(a):
    native104.configure(harness='codex')
    stamp = datetime.datetime.now().strftime('%Y%m%dT%H%M%S')
    folder = native104.SCRATCH / 'final30-spike' / (stamp + ('-bypass' if a.bypass_trust else ''))
    folder.mkdir(parents=True)
    rt = Path(os.environ.get('SLURM_TMPDIR') or '/tmp') / f'dab-spike-{os.environ.get("SLURM_JOB_ID", os.getpid())}-{stamp}'
    sockets, pgbase, pgdata = start_postgres(rt)
    try:
        work, home, env = native104.setup(folder, 'stockindex', sockets)
        env['SPIKE_PG_SOCKETS'] = str(sockets)
        hook = folder / 'spike_hook.py'
        hook.write_text(HOOK.replace('__SOCKETS__', repr(str(sockets))).replace('__TOOLKIT__', repr(TOOLKIT))
                        .replace('__TOKEN__', repr(TOKEN)))
        hooks = {'hooks': {'PostToolUse': [{'matcher': '*', 'hooks': [
            {'type': 'command', 'command': f'{sys.executable} {hook} {folder}', 'timeout': 120}]}]}}
        (home / 'hooks.json').write_text(json.dumps(hooks, indent=1))
        answer = work / 'answer.txt'
        cmd = native104.agent_command(work, home, answer)
        if a.bypass_trust: cmd.insert(cmd.index('exec') + 1, '--dangerously-bypass-hook-trust')
        (folder / 'prompt.txt').write_text(PROMPT)
        key = native104.KEYS['codex'].read_text().strip()
        t = time.monotonic()
        status, rc, reason = native104.run_session(folder, work, home, env, cmd, PROMPT, 'events.jsonl', 'stderr.log', answer, key)
        duration = time.monotonic() - t
    finally:
        subprocess.run(pgbase + ['/usr/lib/postgresql/17/bin/pg_ctl', '-D', str(pgdata), 'stop', '-m', 'fast'], stdout=subprocess.DEVNULL)
    stdin = jsonl(folder / 'hook_stdin.jsonl'); checks = jsonl(folder / 'hook_checks.jsonl')
    events = jsonl(folder / 'events.jsonl')
    final = answer.read_text() if answer.exists() else ''
    items = [e.get('item') for e in events if e.get('type') == 'item.completed' and isinstance(e.get('item'), dict)]
    record = {
        'spike': 'final30 Task 1: Codex PostToolUse hook', 'date': stamp, 'slurm_job_id': os.environ.get('SLURM_JOB_ID'),
        'codex_version': subprocess.check_output([str(native104.BIN), '--version'], text=True).strip(),
        'binary_sha256': native104.digest(native104.BIN.resolve()),
        'command': [c if c != str(native104.BIN) else 'codex' for c in cmd], 'bypass_hook_trust_flag': a.bypass_trust,
        'hooks_json_path': '$CODEX_HOME/hooks.json', 'hooks_json': hooks, 'run_folder': str(folder),
        'session_status': status, 'returncode': rc, 'duration_s': round(duration, 1),
        'hook_fired': bool(stdin), 'hook_calls': len(stdin),
        'tool_names': sorted({str(s.get('tool_name')) for s in stdin}),
        'hook_stdin_keys': sorted({k for s in stdin for k in s}),
        'hook_stdin_examples': stdin[:3],
        'tool_input_shape': [shape(s.get('tool_input')) for s in stdin[:3]],
        'tool_response_shape': [shape(s.get('tool_response')) for s in stdin[:3]],
        'hook_checks': checks,
        'event_item_types': sorted({str(i.get('type')) for i in items}),
        'token_in_events': TOKEN in (folder / 'events.jsonl').read_text(errors='replace'),
        'final_answer': final, 'token_in_final_answer': TOKEN in final,
        'stderr_tail': (folder / 'stderr.log').read_text(errors='replace')[-3000:],
    }
    native104.write(folder / 'record.json', record)
    if a.record: native104.write(Path(a.record), record)
    print(json.dumps(record, indent=1), flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--bypass-trust', action='store_true')
    p.add_argument('--record', default=None)
    main(p.parse_args())
