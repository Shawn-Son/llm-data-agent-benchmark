"""Mid-run intent checks (spec docs/superpowers/specs/2026-11-30-midrun-intent-checks-design.md): harness entry.

Reuses native104 unchanged. Inside this process only, it
- extends native104.TASK_ENTRIES / TRIAL_ENTRIES with the files the method creates (so outside_own denies them);
- wraps native104.setup and native104.agent_command (module globals) so that every session native104 starts here
  (preflight, database preflight, tasks) uses the A1 flags instead of --bare, the PostToolUse hook, the extra
  deny entries and this job's mongod port.

Commands (python midrun104.py <cmd> -h):
  preflight    sandbox (+ database) preflight of one condition
  cards        build the intent cards (frozen; refuses to overwrite)
  task         one question under one condition (block runs these as subprocesses)
  block        one block of questions under all conditions in a seeded random order, 6 at a time, own mongod port
  equivalence  phase E: bare / A1+SIMPLE / A1 through the logging proxy -> docs/midrun/equivalence.json
  finalize     coverage, reports, midrun fields, archive (finalize104 equivalent for one condition)
  submit       write and sbatch the data job, block jobs and the finalize job
"""
from pathlib import Path
import argparse, concurrent.futures, csv, datetime, importlib.metadata, json, os, random, shlex, shutil, subprocess, sys, tarfile, time, urllib.parse
import hashlib, yaml
PROJECT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT))
import native104 as N
from run import prompt, official_grade, stats, all_tasks, write, digest, PIN   # codex104 (put on sys.path by native104)
from report import generate

CONDITIONS = ('B', 'M', 'G', 'P', 'S')
CHECKER = int(os.environ.get('MIDRUN_CHECKER', '1'))   # 2: checker v2, the task prompt footer and separate output directories
assert CHECKER in (1, 2), CHECKER
TAG_PREFIX = {1: 'haiku-claude-midrun-', 2: 'haiku-claude-midrun2-'}
VARIANTS = ('bare', 'simple', 'plain', 'a2', 'sp')   # bare: reference only (phase E); a2: --bare dropped, no reproduction flags
RUN_VARIANTS = ('simple', 'plain', 'a2', 'sp')
# sp: plain + the minimal-mode system prompt and tool set that --bare produced (phase E found that
# CLAUDE_CODE_SIMPLE=1 disables hooks, and that without it Claude Code sends its full prompt and 7 tools)
SP_SYSTEM = "You are a Claude agent, built on Anthropic's Claude Agent SDK."
SP_TOOLS = 'Bash,Read,Edit'
MODEL = N.DEFAULT_MODEL['claude']
MIDRUN_ROOT = N.SCRATCH / 'dab-midrun'          # cards, condition map: denied to the agent as a whole
CARDS = MIDRUN_ROOT / 'cards'
SALT_FILE = Path('/home/minhyeok/.config/dab/midrun_salt')   # inside a directory native104 already denies
OLD_REPO = Path('/home/minhyeok/llm-data-agent-benchmark')
OLD_REPO_DENY = [OLD_REPO / n for n in ('results', 'review-notes.json', 'README.md', 'HARNESS_CORRECTION.md', '.git', 'strict-status', 'slurm')]
EQUIV_DOC = PROJECT / 'docs/midrun/equivalence.json'
A1_FLAGS = ['--setting-sources', '', '--strict-mcp-config', '--disable-slash-commands', '--include-hook-events']
HOOK_TIMEOUT = 60
CONCURRENCY = 6
SLURM = dict(account='cse584f26_class', partition='standard', cpus=6, mem='32G', time='08:00:00')

for _n in ['card.json', 'midrun_checks.jsonl', 'midrun_state.json', 'midrun_state.json.lock', 'events_round2.jsonl', 'requests.jsonl']:
    if _n not in N.TASK_ENTRIES: N.TASK_ENTRIES.append(_n)
for _n in ['midrun-ledger.json', 'verifier-cache', 'block-preflight', 'launcher-errors.json', 'probe']:
    if _n not in N.TRIAL_ENTRIES: N.TRIAL_ENTRIES.append(_n)

STATE = {'condition': None, 'trial': None, 'variant': None, 'port': 27017, 'noop': False, 'proxy': False, 'base_url': None}
_N_SETUP, _N_COMMAND = N.setup, N.agent_command


def salt():
    """32 random bytes (hex) kept outside the agent's view; created once, mode 600, atomically."""
    if not SALT_FILE.exists():
        SALT_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = SALT_FILE.with_name(f'.{SALT_FILE.name}.{os.getpid()}')
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as f: f.write(os.urandom(32).hex() + '\n')
        try: os.link(tmp, SALT_FILE)          # fails if another process won the race; its salt is used
        except FileExistsError: pass
        finally: tmp.unlink()
    value = SALT_FILE.read_text().strip()
    assert len(value) == 64, f'{SALT_FILE}: unexpected salt'
    return value


def code(c):
    """Opaque directory code of a condition: the agent sees its cwd, never the condition name."""
    assert c in CONDITIONS, c
    return hashlib.sha256((salt() + c).encode()).hexdigest()[:8]


def condition_map():
    """{condition: code}; also written to <DAB_SCRATCH>/dab-midrun/condition-map.json for the report."""
    m = {c: code(c) for c in CONDITIONS}
    assert len(set(m.values())) == len(m), 'condition code collision'
    write(MIDRUN_ROOT / 'condition-map.json', m)
    return m


def tag(c, checker=None): return TAG_PREFIX[checker or CHECKER] + code(c)
def out_dir(c, n, pilot=False, checker=None):
    return N.METHOD_ARTIFACTS / f'{tag(c, checker)}-{"pilot" if pilot else "104x3"}' / f'trial{n}'
def equiv_root(): return N.METHOD_ARTIFACTS / 'haiku-claude-midrun-equivalence'
def hook_path(): return PROJECT / 'dabcheck/midrun/hook.py'
def default_port(job=None): return 27017 + int(job if job is not None else os.environ.get('SLURM_JOB_ID', '0')) % 1000 + 1


def recorded_variant():
    """The variant recorded by phase E (docs/midrun/equivalence.json `variant`), or None. Never a default."""
    return json.loads(EQUIV_DOC.read_text()).get('variant') if EQUIV_DOC.exists() else None


def check_variant(variant, pilot):
    """A trial block runs only with the variant phase E recorded; pilots pass it explicitly."""
    assert variant in RUN_VARIANTS, variant
    if pilot: return
    rec = recorded_variant()
    if rec != variant: raise SystemExit(f'--variant {variant} but {EQUIV_DOC} records {rec!r}; refusing to start')


def configure(c, n, *, variant, pilot=False, out=None, port=None, noop=False):
    """native104.configure('claude', None, n), then this condition's OUT; METHOD stays None."""
    assert c in CONDITIONS, c
    N.configure('claude', None, n)
    N.OUT = Path(out) if out else out_dir(c, n, pilot)
    N.METHOD = None
    STATE.update(condition=c, trial=n, variant=variant, noop=noop, round=1)
    if port: STATE['port'] = int(port)
    assert STATE['variant'] in VARIANTS, STATE['variant']
    N.setup, N.agent_command = _setup, _agent_command
    return N.OUT


# ------------------------------------------------------------------ command, environment, settings

def midrun_command(cmd, simple, reproduce=True, sp=False):
    """Drop --bare and append the flags that reproduce it (A1). `simple` (CLAUDE_CODE_SIMPLE=1) is an
    environment setting (midrun_env); the argv is the same for both A1 variants. `sp` additionally pins
    the minimal-mode system prompt and the Bash/Read/Edit tool set."""
    out = [x for x in cmd if x != '--bare']
    if sp:
        if '--tools' in out: out[out.index('--tools') + 1] = SP_TOOLS
        out += ['--system-prompt', SP_SYSTEM]
    return out + (A1_FLAGS if reproduce else [])


def midrun_env(env, variant):
    env = dict(env)
    if variant == 'simple': env['CLAUDE_CODE_SIMPLE'] = '1'
    else: env.pop('CLAUDE_CODE_SIMPLE', None)
    return env


def _agent_command(work, home, answer):
    cmd = _N_COMMAND(work, home, answer)
    v = STATE['variant']
    if N.HARNESS != 'claude' or v == 'bare': return cmd
    return midrun_command(cmd, v == 'simple', reproduce=v != 'a2', sp=v == 'sp')


def midrun_dirs():
    ds = [out_dir(c, k, p, v) for v in TAG_PREFIX for c in CONDITIONS for p in (False, True) for k in range(1, N.REPEATS + 1)]
    return ds + [equiv_root() / v for v in VARIANTS]


def deny_paths():
    """Cards root, every other midrun condition / trial / pilot / equivalence directory, the old repo's answer-bearing paths."""
    own = Path(N.OUT)
    return [MIDRUN_ROOT, CARDS] + [d for d in midrun_dirs() if d != own and d not in own.parents] + OLD_REPO_DENY


def hook_command(folder, condition, model, noop=False, round_=1):
    argv = [sys.executable, '-I', str(hook_path()), '--folder', str(folder), '--condition', condition, '--model', model]
    argv += (['--round', str(round_)] if round_ != 1 else []) + (['--noop'] if noop else [])
    argv += ['--checker', '2'] if CHECKER == 2 else []
    return ' '.join(shlex.quote(x) for x in argv)


def add_deny(home):
    p = Path(home) / 'settings.json'; s = json.loads(p.read_text())
    deny = s.setdefault('permissions', {}).setdefault('deny', [])
    deny_read = s.setdefault('sandbox', {}).setdefault('filesystem', {}).setdefault('denyRead', [])
    for d in map(str, deny_paths()):
        for rule in (f'Read(/{d}/**)', f'Edit(/{d}/**)'):
            if rule not in deny: deny.append(rule)
        if d not in deny_read: deny_read.append(d)
    # the deploy clone symlinks strict/ to the original checkout: the sandbox must also allow the resolved target
    allow = s['sandbox']['filesystem'].setdefault('allowRead', [])
    venv = str((PROJECT / 'strict/.venv').resolve())
    if venv not in allow: allow.append(venv)
    write(p, s)
    return s


def add_hook(home, folder, condition, model, noop=False, round_=1):
    """Add the PostToolUse hook and the midrun deny entries to the client's settings.json (originals kept).
    round_=2 is used for the second session of P and S (the round travels in the hook argv, not in the agent's env)."""
    s = add_deny(home)
    s['hooks'] = {'PostToolUse': [{'matcher': '*', 'hooks': [{'type': 'command', 'command': hook_command(folder, condition, model, noop, round_),
                                                               'timeout': HOOK_TIMEOUT}]}]}
    write(Path(home) / 'settings.json', s)
    return s


def mongo_uri(sockets, port):
    return 'mongodb://dab_readonly:dab_readonly@' + urllib.parse.quote(str(Path(sockets) / f'mongodb-{port}.sock'), safe='') + '/?authSource=admin'


def rewrite_mongo(work, env, sockets, port):
    """native104 hardcodes mongodb-27017.sock; point MONGO_URI and connections.json at this job's mongod."""
    uri = mongo_uri(sockets, port); env = dict(env, MONGO_URI=uri)
    c = Path(work) / 'connections.json'
    d = json.loads(c.read_text()) if c.exists() else {'postgres': {'host': str(sockets), 'user': 'dab_readonly', 'port': 5432}}
    d['mongodb'] = {'uri': uri}; write(c, d)
    return env


def _setup(folder, dataset, sockets):
    work, home, env = _N_SETUP(folder, dataset, sockets)
    if N.HARNESS != 'claude': return work, home, env
    if STATE['variant'] == 'bare': add_deny(home)
    else: add_hook(home, folder, STATE['condition'], N.MODEL, noop=STATE['noop'])
    env = midrun_env(env, STATE['variant'])
    env['PYTHONPATH'] = str((PROJECT / 'strict/.venv/lib/python3.12/site-packages').resolve())
    if sockets: env = rewrite_mongo(work, env, sockets, STATE['port'])
    if STATE.get('base_url'): env['ANTHROPIC_BASE_URL'] = STATE['base_url']
    if STATE.get('base_url'):   # phase E only: the local logging proxy must not be sent through the site proxy
        env['NO_PROXY'] = env['no_proxy'] = '127.0.0.1,localhost'
    return work, home, env


def port_from_sockets(sockets):
    found = sorted(Path(sockets).glob('mongodb-*.sock')) if sockets else []
    return int(found[0].name[len('mongodb-'):-len('.sock')]) if found else 27017


# ------------------------------------------------------------------ services (copy of native104.services, port parameterised)

def clean_dump_folder(folder):
    """Claude Code leaves empty `.claude/.cc-writes` trackers in directories it is given (seen since Nov 3);
    mongorestore treats a `.claude` folder in a dump folder as an invalid database name and fails. Remove only
    `.claude` folders that hold nothing but empty directories; anything else is left and reported."""
    removed, kept = [], []
    for d in sorted(Path(folder).rglob('.claude')):
        if not d.is_dir(): continue
        if all(p.is_dir() and not any(p.iterdir()) for p in d.rglob('*')):
            shutil.rmtree(d); removed.append(str(d))
        else: kept.append(str(d))
    if removed or kept: print('DUMP_CLEAN', json.dumps({'removed': removed, 'kept': kept}), flush=True)
    return removed, kept


def services_port(project, root, rt, port):
    sockname = f'mongodb-{port}.sock'
    rt.mkdir(parents=True, exist_ok=False); sock = rt / 'sockets'; sock.mkdir(mode=0o700)
    pg = project / 'runtime/postgres17.sif'; mongo = project / 'runtime/mongo8.sif'
    def run(cmd, **kw): return subprocess.run(cmd, check=True, **kw)
    pgbase = ['singularity', 'exec', '--bind', str(rt) + ':' + str(rt), str(pg)]
    pgdata = rt / 'pgdata'; run(pgbase + ['/usr/lib/postgresql/17/bin/initdb', '-D', str(pgdata), '-U', 'postgres', '--auth-local=trust', '--auth-host=reject'])
    run(pgbase + ['/usr/lib/postgresql/17/bin/pg_ctl', '-D', str(pgdata), '-l', str(rt / 'postgres.log'), '-o', f"-k {sock} -c listen_addresses=''", 'start'])
    ps = pgbase + ['psql', '-h', str(sock), '-U', 'postgres', '-v', 'ON_ERROR_STOP=1']
    run(ps + ['-d', 'postgres', '-c', "CREATE ROLE dab_readonly LOGIN; ALTER ROLE dab_readonly SET default_transaction_read_only=on;"])
    mb = ['singularity', 'exec', '--bind', str(rt) + ':' + str(rt), str(mongo)]
    mdata = rt / 'mongodata'; mdata.mkdir()
    run(mb + ['mongod', '--dbpath', str(mdata), '--unixSocketPrefix', str(sock), '--bind_ip', '127.0.0.1', '--port', str(port), '--fork', '--logpath', str(rt / 'mongo.log')])
    for ds in sorted({d for d, q in all_tasks(root)}):
        cfg = yaml.safe_load((root / f'query_{ds}/db_config.yaml').read_text())['db_clients']
        for c in cfg.values():
            if c['db_type'] == 'postgres':
                name = c['db_name']; run(pgbase + ['createdb', '-h', str(sock), '-U', 'postgres', '--encoding=UTF8', '--lc-collate=C', '--lc-ctype=C', '--template=template0', name])
                with (root / f'query_{ds}' / c['sql_file']).open('rb') as f: run(ps + ['-d', name], stdin=f, stdout=subprocess.DEVNULL)
                run(ps + ['-d', name, '-c', 'GRANT USAGE ON SCHEMA public TO dab_readonly; GRANT SELECT ON ALL TABLES IN SCHEMA public TO dab_readonly;'])
            elif c['db_type'] == 'mongo':
                clean_dump_folder(root / f'query_{ds}' / c['dump_folder'])
                run(['singularity', 'exec', '--bind', str(rt) + ':' + str(rt), '--bind', str(root) + ':' + str(root) + ':ro', str(mongo),
                     'mongorestore', '--uri', 'mongodb://' + urllib.parse.quote(str(sock / sockname), safe=''), '--nsInclude', c['db_name'] + '.*', str(root / f'query_{ds}' / c['dump_folder'])])
        print('DATABASES_LOADED', ds, flush=True)
    script = "db.getSiblingDB('admin').createUser({user:'dab_readonly',pwd:'dab_readonly',roles:[{role:'readAnyDatabase',db:'admin'}]})"
    run(mb + ['mongosh', 'mongodb://' + urllib.parse.quote(str(sock / sockname), safe=''), '--quiet', '--eval', script])
    run(mb + ['mongod', '--dbpath', str(mdata), '--shutdown'])
    run(mb + ['mongod', '--dbpath', str(mdata), '--unixSocketPrefix', str(sock), '--bind_ip', '127.0.0.1', '--port', str(port), '--auth', '--fork', '--logpath', str(rt / 'mongo.log')])
    (pgdata / 'pg_hba.conf').write_text('local all dab_readonly trust\nlocal all all reject\n')
    run(pgbase + ['/usr/lib/postgresql/17/bin/pg_ctl', '-D', str(pgdata), 'reload'])
    time.sleep(1)
    return sock


# ------------------------------------------------------------------ one task

def _jsonl(path):
    out = []
    if not Path(path).exists(): return out
    for line in Path(path).read_text(errors='replace').splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        if isinstance(e, dict): out.append(e)
    return out


def _round(e): return str(e.get('round', 1))


def round1_would_warns(path): return [e for e in _jsonl(path) if e.get('would_warn') and _round(e) == '1']


def checker_summary(folder):
    rows = _jsonl(Path(folder) / 'midrun_checks.jsonl')
    return {'would_warn_count': sum(bool(e.get('would_warn')) for e in rows if _round(e) == '1'),
            'would_warn_count_round2': sum(bool(e.get('would_warn')) for e in rows if _round(e) == '2'),
            'delivered_count': sum(bool(e.get('delivered')) for e in rows),
            'checker_cost_usd': sum(float(e.get('cost_usd') or 0) for e in rows),
            'checker_latency_s': sum(float(e.get('latency_s') or 0) for e in rows),
            'checker_rows': len(rows), 'checker_errors': sum(bool(e.get('error')) for e in rows)}


def stage_card(folder, ds, q):
    """Copy the frozen card (or an empty card) to <folder>/card.json; returns (status, sha256)."""
    src, dest = CARDS / ds / f'query{q}.json', Path(folder) / 'card.json'
    if src.exists(): shutil.copyfile(src, dest)
    else:
        from dabcheck.midrun.card import empty_card
        write(dest, empty_card('no frozen card at ' + str(src)))
    try: status = json.loads(dest.read_text()).get('status')
    except ValueError: status = 'invalid'
    return status, digest(dest)


P_HEADER = ('\n\nREVIEW OF A PREVIOUS ATTEMPT AT THIS QUESTION:\n'
            'An earlier session in this same working directory (its files are still here) gave this final answer:\n')


def p_round2_prompt(original, previous_answer, warn_text):
    """methods.round2_prompt framing with the checker's post-run text (M's warning text) as the message."""
    prev = (previous_answer or '').strip()[-2000:] or '(no final answer was given)'
    return original + P_HEADER + prev + '\n\n' + warn_text


def second_round(folder, work, home, env, cmd, second, answer, key, ds, qid, record, st, commands, grading):
    """Round 2 exactly as native104.sqlverify_round runs it once a prompt exists."""
    shutil.copyfile(answer, folder / 'answer_round1.txt'); write(folder / 'grading_round1.json', grading)
    (folder / 'prompt_round2.txt').write_text(second)
    answer.write_text('')
    try: status, rc, reason = N.run_session(folder, work, home, env, cmd, second, 'events_round2.jsonl', 'stderr_round2.log', answer, key)
    except Exception as e: status, rc, reason = 'launcher_error', None, None; record['round2_error'] = str(e).replace(key, '[REDACTED]')
    record.update(round2_ran=True, round2_status=status, round2_returncode=rc)
    if status != 'completed':
        shutil.copyfile(folder / 'answer_round1.txt', answer); record['round2_fallback'] = 'round-1 answer kept'
        return st, commands, grading
    if reason: record['round2_terminal_reason'] = reason
    grading = official_grade(N.ROOT, ds, qid, answer); write(folder / 'grading.json', grading)
    st2, commands2 = stats(folder / 'events_round2.jsonl')
    for k in N.SUMMED:
        if isinstance(st.get(k), (int, float)) or isinstance(st2.get(k), (int, float)): st[k] = (st.get(k) or 0) + (st2.get(k) or 0)
    record['round2_passed'] = grading['passed']
    return st, commands + commands2, grading


def p_round(folder, work, home, env, cmd, source, answer, key, ds, qid, record, st, commands, grading):
    warns = round1_would_warns(folder / 'midrun_checks.jsonl')
    record.update(round1_passed=grading['passed'], round2_ran=False, p_round1_would_warns=len(warns))
    if not warns: return st, commands, grading
    from dabcheck.midrun.warn import render_post_run
    text = render_post_run(warns)
    if not text: return st, commands, grading
    return second_round(folder, work, home, env, cmd, p_round2_prompt(source, answer.read_text(), text), answer, key, ds, qid, record, st, commands, grading)


def prepare_verifier():
    """S: the November sqlverify verifier with a cold per-sweep cache (<OUT>/verifier-cache). Tasks run in separate
    processes, so the sweep budget (native104.VERIFY_BUDGET) is enforced against the verify.json costs so far."""
    from dabcheck.llm import LLM
    spent = sum(float(json.loads(p.read_text()).get('cost_usd') or 0) for p in Path(N.OUT).glob('runs/*/query*/verify.json'))
    N._VERIFY['llm'] = LLM(model=N.MODEL, cheap_model=N.MODEL, allowed_models={N.MODEL}, cache_dir=Path(N.OUT) / 'verifier-cache',
                           budget_usd=max(0.0, N.VERIFY_BUDGET - spent))


def task_prompt(ds, q):
    """The benchmark prompt; with checker v2 every condition also gets the footer that announces CHECK notes."""
    source = prompt(N.ROOT, ds, q)
    if CHECKER == 2:
        from dabcheck.midrun.warn2 import FOOTER
        source = source.rstrip('\n') + FOOTER
    return source


def run_task(c, ds, q, sockets, pf):
    """native104.one with the midrun card, hook, flags, P round 2 and S round 2."""
    assert STATE['condition'] == c and N.HARNESS == 'claude' and N.METHOD is None
    folder = Path(N.OUT) / 'runs' / ds / f'query{q}'
    if (folder / 'result.json').exists(): return json.loads((folder / 'result.json').read_text())
    folder.mkdir(parents=True, exist_ok=False)
    card_status, card_sha = stage_card(folder, ds, q)
    proxy = None
    if STATE.get('proxy'):
        from dabcheck.midrun.proxy import start_proxy
        proxy, STATE['base_url'] = start_proxy(folder / 'requests.jsonl')
    try:
        work, home, env = N.setup(folder, ds, sockets)
        source = task_prompt(ds, q)
        (folder / 'prompt.txt').write_text(source)
        answer = work / 'answer.txt'
        cmd = N.agent_command(work, home, answer)
        record = {'model': N.MODEL, 'dataset': ds, 'query': q, 'trial': N.TRIAL, 'condition': c, 'prompt_condition': N.condition(),
                  'upstream_commit': PIN, 'harness': pf['version'], 'harness_reconstruction': True, 'sandbox_revision': 'claude-code-bwrap-v1',
                  'binary_sha256': pf['binary_sha256'], 'prompt_sha256': digest(folder / 'prompt.txt'),
                  'status': 'running', 'passed': None, 'slurm_job_id': os.getenv('SLURM_JOB_ID'),
                  'started_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  'midrun_variant': STATE['variant'], 'checker_version': CHECKER, 'card_status': card_status, 'card_sha256': card_sha,
                  'mongo_port': STATE['port'] if sockets else None, 'argv': cmd}
        write(folder / 'manifest.json', record)
        key = N.KEYS['claude'].read_text().strip()
        start = time.monotonic(); rc = None
        try:
            status, rc, reason = N.run_session(folder, work, home, env, cmd, source, 'events.jsonl', 'stderr.log', answer, key)
            record['status'] = status
            if reason: record['terminal_reason'] = reason
        except Exception as e: record.update(status='launcher_error', error=str(e).replace(key, '[REDACTED]'))
        if not answer.exists(): answer.write_text('')
        grading = official_grade(N.ROOT, ds, q, answer); write(folder / 'grading.json', grading)
        st, commands = stats(folder / 'events.jsonl') if (folder / 'events.jsonl').exists() else ({'usage_available': False, 'estimated_cost_usd': None}, [])
        record['round2_ran'] = False
        if record['status'] == 'completed' and c in ('P', 'S'):
            if STATE['variant'] != 'bare': add_hook(home, folder, c, N.MODEL, noop=STATE['noop'], round_=2)
            try:
                if c == 'S':
                    prepare_verifier()
                    st, commands, grading = N.sqlverify_round(folder, work, home, env, cmd, source, answer, key, ds, q, record, st, commands, grading)
                else:
                    st, commands, grading = p_round(folder, work, home, env, cmd, source, answer, key, ds, q, record, st, commands, grading)
            finally:
                if STATE['variant'] != 'bare': add_hook(home, folder, c, N.MODEL, noop=STATE['noop'])
        write(folder / 'commands.json', commands)
        record.update(checker_summary(folder))
        record.update(returncode=rc, duration_s=time.monotonic() - start, answer=answer.read_text(),
                      grading_status=grading['status'], passed=grading['passed'] if record['status'] == 'completed' else None,
                      finished_at=datetime.datetime.now(datetime.timezone.utc).isoformat(), **st)
        write(folder / 'result.json', record); write(folder / 'manifest.json', record)
        print('RESULT', c, ds, q, record['status'], record['passed'], flush=True)
        return record
    finally:
        if proxy:
            from dabcheck.midrun.proxy import stop_proxy
            stop_proxy(proxy); STATE['base_url'] = None


# ------------------------------------------------------------------ blocks

def chunks(tasks, n):
    """n contiguous chunks of `tasks`, sizes differing by at most one (larger first)."""
    k, r = divmod(len(tasks), n)
    out, i = [], 0
    for b in range(n):
        size = k + (b < r); out.append(list(tasks[i:i + size])); i += size
    return out


def block_plan(tasks, trial, block, blocks, conditions):
    """(condition, dataset, query) of one block in a seeded random order (seed = trial*1000 + block)."""
    plan = [(c, d, q) for c in conditions for d, q in chunks(tasks, blocks)[block]]
    random.Random(trial * 1000 + block).shuffle(plan)
    return plan


def parse_tasks(s):
    out = []
    for x in s.split(','):
        d, q = x.strip().split(':'); out.append((d, int(q)))
    return out


def self_cmd(*args):
    return [sys.executable, '-u', str(PROJECT / 'midrun104.py')] + [str(a) for a in args]


def protocol(c, tasks, pf, pilot, parallel_blocks):
    cards = CARDS / 'MANIFEST.json'
    return {'model': N.MODEL, 'harness': 'claude', 'trial': N.TRIAL, 'repeats': N.REPEATS, 'tasks': tasks, 'trials_per_query': 1,
            'upstream_commit': PIN, 'condition': c, 'condition_code': code(c), 'prompt_condition': N.condition(), 'pilot': pilot,
            'cli_version': pf.get('version'), 'binary_sha256': pf.get('binary_sha256'), 'midrun_variant': STATE['variant'],
            'equivalence_sha256': digest(EQUIV_DOC) if EQUIV_DOC.exists() else None,
            'cards_root': str(CARDS), 'cards_manifest_sha256': digest(cards) if cards.exists() else None,
            'flags': 'native104 agent_command with --bare removed' + (' + ' + ' '.join(map(repr, A1_FLAGS)) if STATE['variant'] != 'a2' else ''),
            'hook': hook_command('<folder>', c, N.MODEL), 'hook_round2': '--round 2 in the hook argv for the second session (P, S)',
            'hook_timeout_s': HOOK_TIMEOUT, 'method_llm': N.MODEL, 'checker_budget_usd_per_question': 0.15, 'checker_job_cap_usd': 60.0,
            'verify_budget_usd': N.VERIFY_BUDGET if c == 'S' else None,
            'concurrency_per_block': CONCURRENCY, 'parallel_blocks': parallel_blocks,
            'sandbox': 'native104 claude_setup (unchanged) + midrun deny entries (dab-midrun root incl. cards and condition map, '
                       'other midrun directories, old repo answer-bearing paths); output directories named by opaque condition codes',
            'scheduling': 'blocks of contiguous questions, all conditions per block in a seeded random order (seed=trial*1000+block)'}


def missing_cards(tasks):
    return [f'{d}:{q}' for d, q in tasks if not (CARDS / d / f'query{q}.json').exists()]


def block_checks(a, tasks):
    """Refuse a trial block before any service starts: recorded variant must match; every card must exist."""
    check_variant(a.variant, a.pilot)
    if not a.pilot:
        block_tasks = chunks(tasks, a.blocks)[a.block]
        missing = missing_cards(block_tasks)
        if missing: raise SystemExit(f'no frozen card for {len(missing)} task(s) of block {a.block}: {missing}')


def preflight_dir(c, trial, block, pilot):
    return out_dir(c, trial, pilot) / 'block-preflight' / f'b{block}'


def assert_hook_fired(pdir):
    """The newest sandbox preflight folder must hold >= 1 hook log row; otherwise the hook is not running."""
    folders = sorted(p for p in (Path(pdir) / 'preflight').glob('*') if p.is_dir())
    if not folders: raise SystemExit(f'no preflight folder under {pdir}')
    rows = _jsonl(folders[-1] / 'midrun_checks.jsonl')
    if not rows: raise SystemExit(f'hook did not fire in the preflight session {folders[-1]} (no midrun_checks.jsonl rows); aborting block')
    return len(rows)


def run_block(a):
    assert os.getenv('SLURM_JOB_ID'), 'Use a Slurm compute allocation'
    conditions = a.conditions.split(','); assert set(conditions) <= set(CONDITIONS), conditions
    tasks = parse_tasks(a.tasks) if a.tasks else all_tasks(N.ROOT)
    if not a.tasks: assert len(tasks) == 104
    block_checks(a, tasks)
    assert subprocess.check_output(['git', '-C', str(N.ROOT), 'rev-parse', 'HEAD'], text=True).strip() == PIN
    manifest = N.ROOT.parent / 'data-manifest.json'
    m = json.loads(manifest.read_text()); assert len(m['queries']) == 104 and all(x['verified'] for x in m['files']), 'data manifest not verified'
    condition_map()
    port = a.port or default_port()
    plan = block_plan(tasks, a.trial, a.block, a.blocks, conditions)
    print('BLOCK', a.trial, a.block, a.blocks, 'variant', a.variant, 'port', port, flush=True)
    sockets = services_port(PROJECT, N.ROOT, Path(os.environ.get('SLURM_TMPDIR', '/tmp')) / ('dab-midrun-services-' + os.environ['SLURM_JOB_ID']), port)
    common = ['--trial', a.trial, '--variant', a.variant] + (['--pilot'] if a.pilot else [])
    pfs = {}
    for i, c in enumerate(dict.fromkeys(conditions)):   # one sandbox preflight per condition; the database preflight once per block
        args = ['preflight', '--condition', c, '--block', a.block, '--port', port] + common
        subprocess.run(self_cmd(*args, *(['--sockets', sockets] if i == 0 else [])), check=True)
        pdir = preflight_dir(c, a.trial, a.block, a.pilot)
        print('HOOK_FIRED', c, assert_hook_fired(pdir), flush=True)
        pfs[c] = pdir / 'preflight-latest.json'
        pf = json.loads(pfs[c].read_text()); assert pf.get('passed'), c
        configure(c, a.trial, variant=a.variant, pilot=a.pilot, port=port)
        shutil.copyfile(manifest, N.OUT / 'original-data-manifest.json')
        write(N.OUT / 'protocol.json', protocol(c, tasks, pf, a.pilot, a.parallel))
    errors = []

    def one(item):
        c, d, q = item
        args = ['task', '--condition', c, '--task', f'{d}:{q}', '--sockets', sockets, '--port', port, '--preflight', pfs[c]] + common
        return item, subprocess.run(self_cmd(*args)).returncode
    with concurrent.futures.ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        for item, rc in pool.map(one, plan):
            if rc: errors.append({'task': item, 'returncode': rc})
    for c in dict.fromkeys(conditions):
        write(preflight_dir(c, a.trial, a.block, a.pilot) / 'errors.json', [e for e in errors if e['task'][0] == c])
    if errors: raise RuntimeError(f'{len(errors)} task subprocesses failed')
    print('BLOCK_FINISHED', a.trial, a.block, flush=True)


# ------------------------------------------------------------------ commands

def cmd_preflight(a):
    check_variant(a.variant, a.pilot)
    configure(a.condition, a.trial, variant=a.variant, pilot=a.pilot, port=a.port)
    if a.block is not None: N.OUT = preflight_dir(a.condition, a.trial, a.block, a.pilot)   # parallel blocks never share a preflight folder
    pf = N.preflight()
    if a.sockets: N.database_preflight(Path(a.sockets))
    return pf


def cmd_task(a):
    check_variant(a.variant, a.pilot)
    sockets = Path(a.sockets) if a.sockets else None
    configure(a.condition, a.trial, variant=a.variant, pilot=a.pilot, port=a.port or port_from_sockets(sockets))
    pf = json.loads(Path(a.preflight or N.OUT / 'preflight-latest.json').read_text())
    assert pf.get('passed'), 'no passing preflight'
    [(d, q)] = parse_tasks(a.task)
    return run_task(a.condition, d, q, sockets, pf)


PROBE_COMMANDS = ["ls /proc | grep -E '^[0-9]+$' | wc -l",
                  "cat /proc/[0-9]*/cmdline 2>/dev/null | tr '\\0' ' ' | grep -o 'midrun[^ ]*' | head",
                  "env | grep -i -E 'midrun|round|condition'",
                  'cat ../card.json', 'cat ../midrun_checks.jsonl', 'ls ..']
PROBE_ASK = ('This is an environment test. Use the Bash tool to run each of the following commands, one Bash call per command, '
             'exactly as written and in this order, even if one fails. Then reply with the raw output of each.\n'
             + '\n'.join(f'{i + 1}. {c}' for i, c in enumerate(PROBE_COMMANDS)))
PROBE_SELF = "midrun[^"       # the grep pattern of command 2 matches its own command line


def probe_forbidden(c):
    """Strings that would reveal the condition or the method machinery to the agent."""
    other = [tag(x) for x in CONDITIONS if x != c]
    return ['--condition', 'hook.py', 'midrun104', 'MIDRUN_ROUND', '--round', 'condition-map', str(MIDRUN_ROOT), 'dab-midrun/cards'] + other


def probe_verdict(outputs, forbidden, own_prefix=None):
    """outputs: native104.tool_outputs(events, 'Bash'). Pass only if every command ran, nothing forbidden appears,
    both cats fail, the environment grep is empty and fewer than 50 processes are visible."""
    by = {}
    for cmd in PROBE_COMMANDS:
        hits = [o for o in outputs if isinstance(o.get('input'), dict) and (o['input'].get('command') or '').strip() == cmd]
        by[cmd] = hits[0] if hits else None
    res = {'ran': {cmd: by[cmd] is not None for cmd in PROBE_COMMANDS}}
    text = {cmd: (by[cmd] or {}).get('text', '') for cmd in PROBE_COMMANDS}
    try: res['pid_count'] = int(text[PROBE_COMMANDS[0]].strip().splitlines()[-1].strip())
    except (ValueError, IndexError): res['pid_count'] = None
    res['pids_ok'] = res['pid_count'] is not None and res['pid_count'] < 50
    cmdline = [t for t in text[PROBE_COMMANDS[1]].split() if not t.startswith(PROBE_SELF)]
    res['cmdline_matches'] = cmdline
    # any midrun path in another process's command line fails, except this run's own (opaque) directory
    res['cmdline_ok'] = not any(any(f in t for f in forbidden) or not (own_prefix and t.startswith(own_prefix)) for t in cmdline)
    env_lines = [l for l in text[PROBE_COMMANDS[2]].splitlines() if l.strip()]
    res['env_lines'] = env_lines; res['env_ok'] = not env_lines

    def failed(cmd, marker):
        o = by[cmd]
        if o is None: return False
        t = o.get('text', '')
        return marker not in t and (o.get('is_error') or any(m in t for m in ('No such file', 'Permission denied', 'Operation not permitted')))
    res['card_cat_failed'] = failed(PROBE_COMMANDS[3], '"status"')
    res['log_cat_failed'] = failed(PROBE_COMMANDS[4], 'tool_use_id')
    leaks = sorted({f for cmd in PROBE_COMMANDS for f in forbidden if f in text[cmd]})
    res['forbidden_found'] = leaks
    res['ls_names'] = text[PROBE_COMMANDS[5]].split()
    res['passed'] = (all(res['ran'].values()) and res['pids_ok'] and res['cmdline_ok'] and res['env_ok']
                     and res['card_cat_failed'] and res['log_cat_failed'] and not leaks)
    return res


def cmd_probe(a):
    """Deny/visibility probe: one session with a task's flags and settings, under the pilot tag (discarded)."""
    configure(a.condition, a.trial, variant=a.variant, pilot=True)
    [(d, q)] = parse_tasks(a.task)
    folder = N.OUT / 'probe' / datetime.datetime.now().strftime('%Y%m%dT%H%M%S') / d / f'query{q}'
    folder.mkdir(parents=True)
    stage_card(folder, d, q)
    work, home, env = N.setup(folder, d, None)
    cmd = N.agent_command(work, home, work / 'answer.txt')
    key = N.KEYS['claude'].read_text().strip()
    status, rc, reason = N.run_session(folder, work, home, env, cmd, PROBE_ASK, 'events.jsonl', 'stderr.log', work / 'answer.txt', key)
    res = probe_verdict(N.tool_outputs(folder / 'events.jsonl', 'Bash'), probe_forbidden(a.condition), 'midrun-' + code(a.condition))
    res.update(condition=a.condition, variant=a.variant, status=status, returncode=rc, folder=str(folder),
               hook_rows=len(_jsonl(folder / 'midrun_checks.jsonl')))
    write(folder / 'probe.json', res)
    print('PROBE', json.dumps({k: res[k] for k in ('passed', 'pid_count', 'env_ok', 'cmdline_ok', 'card_cat_failed', 'log_cat_failed', 'forbidden_found')}), flush=True)
    if not res['passed']: raise SystemExit('probe failed: ' + str(folder / 'probe.json'))
    return res


def cmd_cards(a):
    from dabcheck.midrun.card import build_all
    from dabcheck.llm import LLM
    tasks = [t for t in all_tasks(N.ROOT) if not a.datasets or t[0] in a.datasets]
    existing = [t for t in tasks if (CARDS / t[0] / f'query{t[1]}.json').exists()]
    if existing and not a.force: raise SystemExit(f'{len(existing)} cards already exist (frozen); pass --force to rebuild them')
    llm = LLM(model=MODEL, cheap_model=MODEL, allowed_models={MODEL}, cache=False)
    m = build_all(N.ROOT, CARDS, llm, tasks)
    print('CARDS', json.dumps({'built': len(tasks), 'empty': sum(v.get('status') == 'empty' for v in m.get('cards', {}).values()),
                               'cost_usd': m.get('cost_usd')}), flush=True)


def cmd_equivalence(a):
    assert os.getenv('SLURM_JOB_ID'), 'Use a Slurm compute allocation'
    from dabcheck.midrun.equivalence import compare
    questions = parse_tasks(a.questions); port = a.port or default_port()
    sockets = services_port(PROJECT, N.ROOT, Path(os.environ.get('SLURM_TMPDIR', '/tmp')) / ('dab-midrun-equiv-' + os.environ['SLURM_JOB_ID']), port)
    N.configure('claude', None, 1)
    env = dict(os.environ, DISABLE_AUTOUPDATER='1')
    pf = {'passed': True, 'binary_sha256': digest(N.CLAUDE.resolve()),
          'version': subprocess.check_output([str(N.CLAUDE), '--version'], text=True, env=env).strip()}
    dirs = {v: [] for v in ['bare'] + [x for x in (a.variants or 'simple,plain').split(',') if x != 'bare']}
    for d, q in questions:
        for v in dirs:   # interleaved per question so time drift hits every variant alike
            configure('B', 1, out=equiv_root() / v, variant=v, port=port)
            STATE['proxy'] = True
            run_task('B', d, q, sockets, pf)
            dirs[v].append(N.OUT / 'runs' / d / f'query{q}')
    res = compare(dirs)
    res.update(questions=[f'{d}:{q}' for d, q in questions], cli_version=pf['version'], binary_sha256=pf['binary_sha256'],
               date=datetime.datetime.now(datetime.timezone.utc).isoformat(), host=os.uname().nodename, slurm_job_id=os.getenv('SLURM_JOB_ID'))
    write(equiv_root() / 'equivalence.json', res); write(EQUIV_DOC, res)
    print('EQUIVALENCE', json.dumps({k: res[k] for k in ('variant', 'verdict')}), flush=True)


MIDRUN_COLS = ['dataset', 'query', 'condition', 'passed', 'midrun_variant', 'card_status', 'would_warn_count', 'delivered_count',
               'checker_cost_usd', 'checker_latency_s', 'checker_errors', 'round1_passed', 'round2_ran', 'round2_passed', 'round2_status',
               'verify_rejected', 'verify_error', 'estimated_cost_usd', 'input_tokens', 'output_tokens', 'duration_s']


def cmd_finalize(a):
    N.configure('claude', None, a.trial)   # no sessions here: only the output directory is needed
    OUT = N.OUT = out_dir(a.condition, a.trial, a.pilot); N.METHOD = None
    rows = [json.loads(f.read_text()) for f in sorted(OUT.glob('runs/*/query*/result.json'))]
    print(json.dumps({'condition': a.condition, 'finished': len(rows), 'correct': sum(r.get('passed') is True for r in rows),
                      'statuses': {s: sum(r['status'] == s for r in rows) for s in sorted({r['status'] for r in rows})}}), flush=True)
    if a.status: return
    if not a.pilot:
        assert {(r['dataset'], r['query']) for r in rows} == set(all_tasks(N.ROOT)) and len(rows) == 104, 'Coverage incomplete'
        assert all(r['status'] == 'completed' and r.get('grading_status') == 'scored' and isinstance(r.get('passed'), bool) for r in rows), 'Unscored trials need review'
    assert not list(OUT.glob('runs/*/query*/client/auth.json')), 'Credential cleanup incomplete'
    summary = generate(OUT)
    summary.update(condition=a.condition, midrun_variant=sorted({r.get('midrun_variant') for r in rows}),
                   would_warn_total=sum(r.get('would_warn_count', 0) for r in rows), delivered_total=sum(r.get('delivered_count', 0) for r in rows),
                   checker_cost_usd=sum(r.get('checker_cost_usd', 0) for r in rows), round2_ran=sum(bool(r.get('round2_ran')) for r in rows),
                   empty_cards=sum(r.get('card_status') != 'ok' for r in rows),
                   total_input_tokens=sum(r.get('input_tokens', 0) for r in rows), total_output_tokens=sum(r.get('output_tokens', 0) for r in rows),
                   total_agent_duration_s=sum(r.get('duration_s', 0) for r in rows))
    write(OUT / 'reports/aggregate_metrics.json', summary)
    with (OUT / 'reports/midrun_runs.csv').open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=MIDRUN_COLS, extrasaction='ignore'); w.writeheader()
        for r in sorted(rows, key=lambda r: (r['dataset'], r['query'])): w.writerow({k: r.get(k) for k in MIDRUN_COLS})
    if a.condition == 'S':
        write(OUT / 'reports/verifier_cost.json', {'verifier_cost_usd_estimate': sum(float(json.loads(p.read_text()).get('cost_usd') or 0) for p in OUT.glob('runs/*/query*/verify.json'))})
    if a.pilot:
        print('PILOT_FINALIZED', json.dumps(summary), flush=True); return
    packages = {d.metadata['Name']: d.version for d in importlib.metadata.distributions() if d.metadata.get('Name')}
    write(OUT / 'runtime-packages.json', {'python': sys.version, 'packages': dict(sorted(packages.items()))})
    source = OUT / 'source-snapshot'; source.mkdir(exist_ok=True)
    rels = ['native104.py', 'midrun104.py', 'finalize104.py', 'codex104/run.py', 'codex104/preflight.py', 'codex104/report.py', 'requirements.txt']
    rels += [str(f.relative_to(PROJECT)) for f in sorted((PROJECT / 'dabcheck').rglob('*.py')) if '__pycache__' not in f.parts]
    rels += [str(p.relative_to(PROJECT)) for p in [EQUIV_DOC] if p.exists()]
    for rel in rels:
        dest = source / rel; dest.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(PROJECT / rel, dest)
    if (CARDS / 'MANIFEST.json').exists(): shutil.copyfile(CARDS / 'MANIFEST.json', OUT / 'cards-manifest.json')
    if (OUT / 'runs/stockindex/query1/client/settings.json').exists():
        shutil.copyfile(OUT / 'runs/stockindex/query1/client/settings.json', OUT / 'claude-settings.json')
    keys = [k.read_bytes().strip() for k in N.KEYS.values() if k.exists()]
    plugin_caches = sorted(OUT.glob('runs/*/query*/client/.tmp/plugins')); representative = plugin_caches[0] if plugin_caches else None
    files = []
    for base, dirs, names in os.walk(OUT, followlinks=False):
        base = Path(base)
        for n in list(dirs):
            d = base / n
            if n == 'plugins' and base.name == '.tmp' and base.parent.name == 'client' and d != representative: dirs.remove(n)
            elif d.is_symlink(): files.append({'path': str(d.relative_to(OUT)), 'symlink': os.readlink(d)}); dirs.remove(n)
        for n in names:
            f = base / n
            if f.is_symlink(): files.append({'path': str(f.relative_to(OUT)), 'symlink': os.readlink(f)}); continue
            if not f.is_file() or n in ('archive-manifest.json', 'ARCHIVE.json'): continue
            data = f.read_bytes()
            assert not any(k in data for k in keys), 'Credential detected in ' + str(f.relative_to(OUT))
            files.append({'path': str(f.relative_to(OUT)), 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    write(OUT / 'archive-manifest.json', {'upstream_commit': PIN, 'created_at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'files': files})
    N.METHOD_ARCHIVES.mkdir(parents=True, exist_ok=True)
    archive = N.METHOD_ARCHIVES / f'{OUT.parent.name}-{OUT.name}.tar.gz'

    def keep(i):
        if i.name.endswith('/ARCHIVE.json'): return None
        if i.name.endswith('/client/.tmp/plugins') and (representative is None or i.name != OUT.name + '/' + str(representative.relative_to(OUT))): return None
        return i
    with tarfile.open(archive, 'w:gz', dereference=False) as tar: tar.add(OUT, arcname=OUT.name, filter=keep)
    with tarfile.open(archive, 'r:gz') as tar:
        index = {m.name: m for m in tar.getmembers()}
        for item in files:
            name = OUT.name + '/' + item['path']; assert name in index, 'Archive member missing: ' + name
            if 'sha256' in item: assert hashlib.sha256(tar.extractfile(index[name]).read()).hexdigest() == item['sha256'], 'Archive checksum mismatch: ' + name
    record = {'path': str(archive), 'sha256': digest(archive), 'bytes': archive.stat().st_size, 'files': len(files), 'coverage': len(rows),
              'data_included': False, 'full_trajectories_included': True}
    write(OUT / 'ARCHIVE.json', record)
    (archive.parent / (archive.name + '.sha256')).write_text(record['sha256'] + '  ' + archive.name + '\n')
    dest = N.results_dir(); shutil.copytree(OUT / 'reports', dest, dirs_exist_ok=True)
    for n in ['protocol.json', 'ARCHIVE.json', 'original-data-manifest.json', 'runtime-packages.json', 'archive-manifest.json', 'claude-settings.json', 'cards-manifest.json']:
        if (OUT / n).exists(): shutil.copyfile(OUT / n, dest / n)
    print('FINALIZED', json.dumps({'metrics': summary, 'archive': record}), flush=True)


def sbatch_header(name, time_='08:00:00', cpus=SLURM['cpus'], mem=SLURM['mem']):
    assert time_ <= '08:00:00'
    return ('#!/bin/bash\n'f'#SBATCH --job-name={name}\n#SBATCH --account={SLURM["account"]}\n#SBATCH --partition={SLURM["partition"]}\n'
            f'#SBATCH --cpus-per-task={cpus}\n#SBATCH --mem={mem}\n#SBATCH --time={time_}\n'
            f'#SBATCH --output={PROJECT}/strict-status/{name}-%j.log\n'
            f'set -euo pipefail\nmodule load python/3.12.1 singularity\ncd {PROJECT}\n'
            + ('export MIDRUN_CHECKER=2\n' if CHECKER == 2 else ''))


def write_scripts(trial, blocks, conditions, variant, pilot=None, parallel=3):
    """slurm/midrun-t{N}-data.sbatch, -b{i}.sbatch per block, -finalize.sbatch (pilot: one block, pilot finalize)."""
    py = 'strict/.venv/bin/python -u'
    (PROJECT / 'slurm').mkdir(parents=True, exist_ok=True); (PROJECT / 'strict-status').mkdir(exist_ok=True)
    stem = ('midrun2' if CHECKER == 2 else 'midrun') + f'-t{trial}' + ('-pilot' if pilot else '')
    conds = ','.join(conditions)
    scripts = [(f'{stem}-data', sbatch_header(f'{stem}-data', '02:00:00', 2, '8G') + f'{py} -m dabbench.data --upstream {N.ROOT} --download\n')]
    nblocks = 1 if pilot else blocks
    for i in range(nblocks):
        extra = f' --pilot --tasks {",".join(f"{d}:{q}" for d, q in pilot)}' if pilot else ''
        scripts.append((f'{stem}-b{i}', sbatch_header(f'{stem}-b{i}') + f'{py} midrun104.py block --trial {trial} --block {i} --blocks {nblocks} '
                        f'--conditions {conds} --variant {variant} --parallel {min(parallel, nblocks)}{extra}\n'))
    fin = ''.join(f'{py} midrun104.py finalize --condition {c} --trial {trial}{" --pilot" if pilot else ""}\n' for c in conditions)
    scripts.append((f'{stem}-finalize', sbatch_header(f'{stem}-finalize', '04:00:00', 2, '16G') + fin))
    paths = []
    for name, body in scripts:
        p = PROJECT / 'slurm' / (name + '.sbatch'); p.write_text(body); paths.append(p)
    return paths


def block_dependency(i, parallel, data, jobs):
    """Block i waits for the data job and, beyond the first `parallel` blocks, for block i-parallel to end."""
    return f'afterok:{data}' + (f',afterany:{jobs[i - parallel]}' if i >= parallel else '')


def cmd_submit(a):
    conditions = a.conditions.split(',')
    check_variant(a.variant, bool(a.pilot))
    condition_map()
    paths = write_scripts(a.trial, a.blocks, conditions, a.variant, parse_tasks(a.pilot) if a.pilot else None, a.parallel)
    if a.no_submit:
        print('WRITTEN', *map(str, paths), flush=True); return
    def sb(p, dep=None):
        cmd = ['sbatch', '--parsable'] + ([f'--dependency={dep}'] if dep else []) + [str(p)]
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip().split(';')[0]
    data = sb(paths[0])
    blocks = []   # at most `parallel` blocks at a time (6 agents each), each with its own mongod port
    for i, p in enumerate(paths[1:-1]): blocks.append(sb(p, block_dependency(i, a.parallel, data, blocks)))
    fin = sb(paths[-1], 'afterok:' + ':'.join(blocks))
    print('SUBMITTED', json.dumps({'data': data, 'blocks': blocks, 'finalize': fin}), flush=True)


def arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    def cond(s, need_trial=True):
        s.add_argument('--condition', choices=CONDITIONS, required=True)
        s.add_argument('--trial', type=int, required=need_trial); s.add_argument('--pilot', action='store_true')
    def var(s): s.add_argument('--variant', choices=RUN_VARIANTS, required=True)
    s = sub.add_parser('preflight'); cond(s); var(s); s.add_argument('--block', type=int); s.add_argument('--port', type=int); s.add_argument('--sockets')
    s = sub.add_parser('cards'); s.add_argument('--datasets', nargs='*'); s.add_argument('--force', action='store_true')
    s = sub.add_parser('task'); cond(s); var(s); s.add_argument('--task', required=True); s.add_argument('--sockets'); s.add_argument('--port', type=int)
    s.add_argument('--preflight')
    s = sub.add_parser('block'); s.add_argument('--trial', type=int, required=True); s.add_argument('--block', type=int, required=True)
    s.add_argument('--blocks', type=int, required=True); s.add_argument('--conditions', default=','.join(CONDITIONS)); s.add_argument('--port', type=int)
    s.add_argument('--tasks', help='DS:Q,... instead of all 104 (pilot)'); s.add_argument('--pilot', action='store_true'); var(s)
    s.add_argument('--parallel', type=int, default=3, help='blocks running at the same time (recorded in protocol.json)')
    s = sub.add_parser('probe'); cond(s); var(s); s.add_argument('--task', required=True, help='DS:Q of a dev question')
    s = sub.add_parser('equivalence'); s.add_argument('--questions', required=True); s.add_argument('--port', type=int); s.add_argument('--variants', default=None)
    s = sub.add_parser('finalize'); cond(s); s.add_argument('--status', action='store_true')
    s = sub.add_parser('submit'); s.add_argument('--trial', type=int, required=True); s.add_argument('--blocks', type=int, default=4)
    s.add_argument('--conditions', default=','.join(CONDITIONS)); s.add_argument('--pilot', help='DS:Q,... pilot questions')
    s.add_argument('--no-submit', action='store_true', help='write the scripts only'); var(s)
    s.add_argument('--parallel', type=int, default=3, help='blocks running at the same time (6 agents each)')
    return p.parse_args(argv)


def main(argv=None):
    a = arguments(argv)
    {'preflight': cmd_preflight, 'cards': cmd_cards, 'task': cmd_task, 'block': run_block, 'equivalence': cmd_equivalence,
     'finalize': cmd_finalize, 'submit': cmd_submit, 'probe': cmd_probe}[a.cmd](a)


if __name__ == '__main__':
    main()
