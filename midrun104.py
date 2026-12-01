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
VARIANTS = ('bare', 'simple', 'plain', 'a2')   # bare: reference only (phase E); a2: --bare dropped, no reproduction flags
MODEL = N.DEFAULT_MODEL['claude']
CARDS = N.SCRATCH / 'dab-midrun/cards'
OLD_REPO = Path('/home/minhyeok/llm-data-agent-benchmark')
OLD_REPO_DENY = [OLD_REPO / n for n in ('results', 'review-notes.json', 'README.md', 'HARNESS_CORRECTION.md', '.git', 'strict-status', 'slurm')]
EQUIV_DOC = PROJECT / 'docs/midrun/equivalence.json'
A1_FLAGS = ['--setting-sources', '', '--strict-mcp-config', '--disable-slash-commands', '--include-hook-events']
HOOK_TIMEOUT = 60
CONCURRENCY = 6
SLURM = dict(account='cse584f26_class', partition='standard', cpus=6, mem='32G', time='08:00:00')

for _n in ['card.json', 'midrun_checks.jsonl', 'midrun_state.json', 'midrun_state.json.lock', 'events_round2.jsonl', 'requests.jsonl']:
    if _n not in N.TASK_ENTRIES: N.TASK_ENTRIES.append(_n)
for _n in ['midrun-ledger.json', 'midrun-ledger.json.lock', 'midrun-ledger.lock', 'verifier-cache', 'block-preflight', 'launcher-errors.json']:
    if _n not in N.TRIAL_ENTRIES: N.TRIAL_ENTRIES.append(_n)

STATE = {'condition': None, 'trial': None, 'variant': 'simple', 'port': 27017, 'noop': False, 'proxy': False, 'base_url': None}
_N_SETUP, _N_COMMAND = N.setup, N.agent_command


def tag(c): return 'haiku-claude-midrun-' + c
def out_dir(c, n, pilot=False): return N.METHOD_ARTIFACTS / f'{tag(c)}-{"pilot" if pilot else "104x3"}' / f'trial{n}'
def equiv_root(): return N.METHOD_ARTIFACTS / 'haiku-claude-midrun-equivalence'
def hook_path(): return PROJECT / 'dabcheck/midrun/hook.py'
def default_port(job=None): return 27017 + int(job if job is not None else os.environ.get('SLURM_JOB_ID', '0')) % 1000 + 1


def load_variant():
    """The A1 variant chosen by phase E (docs/midrun/equivalence.json `variant`); 'simple' before E."""
    if not EQUIV_DOC.exists(): return 'simple'
    v = json.loads(EQUIV_DOC.read_text()).get('variant')
    if v not in ('simple', 'plain', 'a2'): raise RuntimeError(f'{EQUIV_DOC}: variant {v!r}; record the team decision (simple|plain|a2) first')
    return v


def configure(c, n, pilot=False, out=None, variant=None, port=None, noop=False):
    """native104.configure('claude', None, n), then this condition's OUT; METHOD stays None."""
    assert c in CONDITIONS, c
    N.configure('claude', None, n)
    N.OUT = Path(out) if out else out_dir(c, n, pilot)
    N.METHOD = None
    STATE.update(condition=c, trial=n, variant=variant or load_variant(), noop=noop)
    if port: STATE['port'] = int(port)
    assert STATE['variant'] in VARIANTS, STATE['variant']
    N.setup, N.agent_command = _setup, _agent_command
    return N.OUT


# ------------------------------------------------------------------ command, environment, settings

def midrun_command(cmd, simple, reproduce=True):
    """Drop --bare and append the flags that reproduce it (A1). `simple` (CLAUDE_CODE_SIMPLE=1) is an
    environment setting (midrun_env); the argv is the same for both A1 variants."""
    out = [x for x in cmd if x != '--bare']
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
    return midrun_command(cmd, v == 'simple', reproduce=v != 'a2')


def midrun_dirs():
    ds = [out_dir(c, k, p) for c in CONDITIONS for p in (False, True) for k in range(1, N.REPEATS + 1)]
    return ds + [equiv_root() / v for v in VARIANTS]


def deny_paths():
    """Cards root, every other midrun condition / trial / pilot / equivalence directory, the old repo's answer-bearing paths."""
    own = Path(N.OUT)
    return [CARDS] + [d for d in midrun_dirs() if d != own and d not in own.parents] + OLD_REPO_DENY


def hook_command(folder, condition, model, noop=False):
    argv = [sys.executable, '-I', str(hook_path()), '--folder', str(folder), '--condition', condition, '--model', model]
    return ' '.join(shlex.quote(x) for x in argv + (['--noop'] if noop else []))


def add_deny(home):
    p = Path(home) / 'settings.json'; s = json.loads(p.read_text())
    deny = s.setdefault('permissions', {}).setdefault('deny', [])
    deny_read = s.setdefault('sandbox', {}).setdefault('filesystem', {}).setdefault('denyRead', [])
    for d in map(str, deny_paths()):
        for rule in (f'Read(/{d}/**)', f'Edit(/{d}/**)'):
            if rule not in deny: deny.append(rule)
        if d not in deny_read: deny_read.append(d)
    write(p, s)
    return s


def add_hook(home, folder, condition, model, noop=False):
    """Add the PostToolUse hook and the midrun deny entries to the client's settings.json (originals kept)."""
    s = add_deny(home)
    s['hooks'] = {'PostToolUse': [{'matcher': '*', 'hooks': [{'type': 'command', 'command': hook_command(folder, condition, model, noop),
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
    if sockets: env = rewrite_mongo(work, env, sockets, STATE['port'])
    if STATE.get('base_url'): env['ANTHROPIC_BASE_URL'] = STATE['base_url']
    return work, home, env


def port_from_sockets(sockets):
    found = sorted(Path(sockets).glob('mongodb-*.sock')) if sockets else []
    return int(found[0].name[len('mongodb-'):-len('.sock')]) if found else 27017


# ------------------------------------------------------------------ services (copy of native104.services, port parameterised)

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
        source = prompt(N.ROOT, ds, q)
        (folder / 'prompt.txt').write_text(source)
        answer = work / 'answer.txt'
        cmd = N.agent_command(work, home, answer)
        record = {'model': N.MODEL, 'dataset': ds, 'query': q, 'trial': N.TRIAL, 'condition': c, 'prompt_condition': N.condition(),
                  'upstream_commit': PIN, 'harness': pf['version'], 'harness_reconstruction': True, 'sandbox_revision': 'claude-code-bwrap-v1',
                  'binary_sha256': pf['binary_sha256'], 'prompt_sha256': digest(folder / 'prompt.txt'),
                  'status': 'running', 'passed': None, 'slurm_job_id': os.getenv('SLURM_JOB_ID'),
                  'started_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  'midrun_variant': STATE['variant'], 'card_status': card_status, 'card_sha256': card_sha,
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
            env2 = dict(env, MIDRUN_ROUND='2')
            if c == 'S':
                prepare_verifier()
                st, commands, grading = N.sqlverify_round(folder, work, home, env2, cmd, source, answer, key, ds, q, record, st, commands, grading)
            else:
                st, commands, grading = p_round(folder, work, home, env2, cmd, source, answer, key, ds, q, record, st, commands, grading)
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


def protocol(c, tasks, pf, pilot):
    cards = CARDS / 'MANIFEST.json'
    return {'model': N.MODEL, 'harness': 'claude', 'trial': N.TRIAL, 'repeats': N.REPEATS, 'tasks': tasks, 'trials_per_query': 1,
            'upstream_commit': PIN, 'condition': c, 'prompt_condition': N.condition(), 'pilot': pilot, 'cli_version': pf.get('version'),
            'binary_sha256': pf.get('binary_sha256'), 'midrun_variant': STATE['variant'],
            'equivalence_sha256': digest(EQUIV_DOC) if EQUIV_DOC.exists() else None,
            'cards_root': str(CARDS), 'cards_manifest_sha256': digest(cards) if cards.exists() else None,
            'flags': 'native104 agent_command with --bare removed' + (' + ' + ' '.join(map(repr, A1_FLAGS)) if STATE['variant'] != 'a2' else ''),
            'hook': hook_command('<folder>', c, N.MODEL), 'hook_timeout_s': HOOK_TIMEOUT, 'method_llm': N.MODEL,
            'checker_budget_usd_per_question': 0.15, 'checker_job_cap_usd': 60.0,
            'verify_budget_usd': N.VERIFY_BUDGET if c == 'S' else None, 'concurrency': CONCURRENCY,
            'sandbox': 'native104 claude_setup (unchanged) + midrun deny entries (cards, other midrun directories, old repo answer-bearing paths)',
            'scheduling': 'blocks of contiguous questions, all conditions per block in a seeded random order (seed=trial*1000+block)'}


def run_block(a):
    assert os.getenv('SLURM_JOB_ID'), 'Use a Slurm compute allocation'
    assert subprocess.check_output(['git', '-C', str(N.ROOT), 'rev-parse', 'HEAD'], text=True).strip() == PIN
    conditions = a.conditions.split(','); assert set(conditions) <= set(CONDITIONS), conditions
    tasks = parse_tasks(a.tasks) if a.tasks else all_tasks(N.ROOT)
    if not a.tasks: assert len(tasks) == 104
    if not a.pilot: assert (CARDS / 'MANIFEST.json').exists(), f'no frozen cards in {CARDS}'
    manifest = N.ROOT.parent / 'data-manifest.json'
    m = json.loads(manifest.read_text()); assert len(m['queries']) == 104 and all(x['verified'] for x in m['files']), 'data manifest not verified'
    port = a.port or default_port()
    plan = block_plan(tasks, a.trial, a.block, a.blocks, conditions)
    print('BLOCK', a.trial, a.block, a.blocks, 'port', port, json.dumps(plan), flush=True)
    sockets = services_port(PROJECT, N.ROOT, Path(os.environ.get('SLURM_TMPDIR', '/tmp')) / ('dab-midrun-services-' + os.environ['SLURM_JOB_ID']), port)
    pfs = {}
    for i, c in enumerate(dict.fromkeys(conditions)):   # one sandbox preflight per condition; the database preflight once per block
        args = ['preflight', '--condition', c, '--trial', a.trial, '--block', a.block, '--port', port] + (['--pilot'] if a.pilot else [])
        subprocess.run(self_cmd(*args, *(['--sockets', sockets] if i == 0 else [])), check=True)
        configure(c, a.trial, pilot=a.pilot, port=port)
        pfs[c] = N.OUT / 'block-preflight' / f'b{a.block}' / 'preflight-latest.json'
        pf = json.loads(pfs[c].read_text()); assert pf.get('passed'), c
        shutil.copyfile(manifest, N.OUT / 'original-data-manifest.json')
        write(N.OUT / 'protocol.json', protocol(c, tasks, pf, a.pilot))
    errors = []

    def one(item):
        c, d, q = item
        args = ['task', '--condition', c, '--trial', a.trial, '--task', f'{d}:{q}', '--sockets', sockets, '--port', port, '--preflight', pfs[c]]
        r = subprocess.run(self_cmd(*args, *(['--pilot'] if a.pilot else [])))
        return item, r.returncode
    with concurrent.futures.ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        for item, rc in pool.map(one, plan):
            if rc: errors.append({'task': item, 'returncode': rc})
    for c in dict.fromkeys(conditions):
        mine = [e for e in errors if e['task'][0] == c]
        write(out_dir(c, a.trial, a.pilot) / 'block-preflight' / f'b{a.block}' / 'errors.json', mine)
    if errors: raise RuntimeError(f'{len(errors)} task subprocesses failed: {errors}')
    print('BLOCK_FINISHED', a.trial, a.block, flush=True)


# ------------------------------------------------------------------ commands

def cmd_preflight(a):
    configure(a.condition, a.trial, pilot=a.pilot, port=a.port)
    if a.block is not None: N.OUT = N.OUT / 'block-preflight' / f'b{a.block}'   # parallel blocks never share a preflight folder
    pf = N.preflight()
    if a.sockets: N.database_preflight(Path(a.sockets))
    return pf


def cmd_task(a):
    sockets = Path(a.sockets) if a.sockets else None
    configure(a.condition, a.trial, pilot=a.pilot, port=a.port or port_from_sockets(sockets))
    pf = json.loads(Path(a.preflight or N.OUT / 'preflight-latest.json').read_text())
    assert pf.get('passed'), 'no passing preflight'
    [(d, q)] = parse_tasks(a.task)
    return run_task(a.condition, d, q, sockets, pf)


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
    dirs = {v: [] for v in ('bare', 'simple', 'plain')}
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
    OUT = configure(a.condition, a.trial, pilot=a.pilot)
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
            f'set -euo pipefail\nmodule load python/3.12.1 singularity\ncd {PROJECT}\n')


def write_scripts(trial, blocks, conditions, pilot=None):
    """slurm/midrun-t{N}-data.sbatch, -b{i}.sbatch per block, -finalize.sbatch (pilot: one block, pilot finalize)."""
    py = 'strict/.venv/bin/python -u'
    (PROJECT / 'slurm').mkdir(parents=True, exist_ok=True); (PROJECT / 'strict-status').mkdir(exist_ok=True)
    stem = f'midrun-t{trial}' + ('-pilot' if pilot else '')
    conds = ','.join(conditions)
    scripts = [(f'{stem}-data', sbatch_header(f'{stem}-data', '02:00:00', 2, '8G') + f'{py} -m dabbench.data --upstream {N.ROOT} --download\n')]
    nblocks = 1 if pilot else blocks
    for i in range(nblocks):
        extra = f' --pilot --tasks {",".join(f"{d}:{q}" for d, q in pilot)}' if pilot else ''
        scripts.append((f'{stem}-b{i}', sbatch_header(f'{stem}-b{i}') + f'{py} midrun104.py block --trial {trial} --block {i} --blocks {nblocks} --conditions {conds}{extra}\n'))
    fin = ''.join(f'{py} midrun104.py finalize --condition {c} --trial {trial}{" --pilot" if pilot else ""}\n' for c in conditions)
    scripts.append((f'{stem}-finalize', sbatch_header(f'{stem}-finalize', '04:00:00', 2, '16G') + fin))
    paths = []
    for name, body in scripts:
        p = PROJECT / 'slurm' / (name + '.sbatch'); p.write_text(body); paths.append(p)
    return paths


def cmd_submit(a):
    conditions = a.conditions.split(',')
    paths = write_scripts(a.trial, a.blocks, conditions, parse_tasks(a.pilot) if a.pilot else None)
    if a.no_submit:
        print('WRITTEN', *map(str, paths), flush=True); return
    def sb(p, dep=None):
        cmd = ['sbatch', '--parsable'] + ([f'--dependency={dep}'] if dep else []) + [str(p)]
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip().split(';')[0]
    data = sb(paths[0])
    blocks = [sb(p, f'afterok:{data}') for p in paths[1:-1]]   # parallel blocks, each with its own mongod port
    fin = sb(paths[-1], 'afterok:' + ':'.join(blocks))
    print('SUBMITTED', json.dumps({'data': data, 'blocks': blocks, 'finalize': fin}), flush=True)


def arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    def cond(s, need_trial=True):
        s.add_argument('--condition', choices=CONDITIONS, required=True)
        s.add_argument('--trial', type=int, required=need_trial); s.add_argument('--pilot', action='store_true')
    s = sub.add_parser('preflight'); cond(s); s.add_argument('--block', type=int); s.add_argument('--port', type=int); s.add_argument('--sockets')
    s = sub.add_parser('cards'); s.add_argument('--datasets', nargs='*'); s.add_argument('--force', action='store_true')
    s = sub.add_parser('task'); cond(s); s.add_argument('--task', required=True); s.add_argument('--sockets'); s.add_argument('--port', type=int)
    s.add_argument('--preflight')
    s = sub.add_parser('block'); s.add_argument('--trial', type=int, required=True); s.add_argument('--block', type=int, required=True)
    s.add_argument('--blocks', type=int, required=True); s.add_argument('--conditions', default=','.join(CONDITIONS)); s.add_argument('--port', type=int)
    s.add_argument('--tasks', help='DS:Q,... instead of all 104 (pilot)'); s.add_argument('--pilot', action='store_true')
    s = sub.add_parser('equivalence'); s.add_argument('--questions', required=True); s.add_argument('--port', type=int)
    s = sub.add_parser('finalize'); cond(s); s.add_argument('--status', action='store_true')
    s = sub.add_parser('submit'); s.add_argument('--trial', type=int, required=True); s.add_argument('--blocks', type=int, default=4)
    s.add_argument('--conditions', default=','.join(CONDITIONS)); s.add_argument('--pilot', help='DS:Q,... pilot questions')
    s.add_argument('--no-submit', action='store_true', help='write the scripts only')
    return p.parse_args(argv)


def main(argv=None):
    a = arguments(argv)
    {'preflight': cmd_preflight, 'cards': cmd_cards, 'task': cmd_task, 'block': run_block, 'equivalence': cmd_equivalence,
     'finalize': cmd_finalize, 'submit': cmd_submit}[a.cmd](a)


if __name__ == '__main__':
    main()
