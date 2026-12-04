"""Final terra30 study (spec docs/superpowers/specs/2026-12-03-final-terra30-design.md): block runner.

A thin orchestrator over native104 (sessions, grading, the Codex sandbox and the final30 method codes) and midrun104
(services_port / rewrite_mongo: a job-local mongod port). Every session is native104.one in its own process.

Commands (python final30.py <cmd> -h):
  preflight  static checks: Codex binary sha256 (aborts unless b8a11fedf24b...), CLI version, toolkit key file (exists,
             mode; never read), DAB pin and data manifest, question files, prep roots (fdj/doc/der), INT/GEN cards
             (MANIFEST statuses only), runtime images, Python dependencies
  pilot      write (and sbatch) the pilot job: cve q1 and krama q10 under all 8 codes, trial 1, tag terra-final30-pilot-<code>
  block      one job: n0 (all 30 questions), b0..b4 (6 questions x 14 condition-trials) or pilot; seeded random order,
             6 sessions at a time, own mongod port; sessions with a result.json are skipped, partial ones moved to
             excluded-attempts and rerun; no session starts unless its 90 min cap (2 x for sqv) fits before the wall
  task       one session (block runs these as subprocesses)
  finalize   per condition-trial: coverage, reports (runs.csv ...), method_runs.csv (hook log counts, staged files read,
             round 2), archive; then results/terra-final30/per_question.csv (s_m(q)) and funnel.json
  submit     write (and sbatch) N0, then the 5 block jobs (afterok on N0) and one finalize job
"""
from pathlib import Path
import argparse, collections, concurrent.futures, csv, datetime, errno, fcntl, hashlib, importlib.metadata, json, os, random, re, shutil, stat
import subprocess, sys, tarfile, threading, time
PROJECT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT))
import native104 as N
from run import official_grade, stats, all_tasks, write, digest, PIN   # codex104 (put on sys.path by native104)
from report import generate
from dabcheck.final30 import conditions as F30

PLAN = [('n0', 1)] + [(c, t) for c in ('fdj', 'doc', 'sqv', 'int', 'gen', 'prb', 'der') for t in (1, 2)]
QUESTIONS_FILE = PROJECT / 'docs/final30_questions.json'
PILOT_QUESTIONS = [('cve', 1), ('krama', 10)]
BINARY_PREFIX = 'b8a11fedf24b'
CLI_VERSION = '0.166.0'
SESSION_CAP_S = 5400            # native104.run_session timeout (90 min); sqv may run two sessions
MARGIN_S = 900                  # grading, round-2 verifier, cleanup after a session
CONCURRENCY = 6
BLOCKS = 5
SEED = 0
PARALLEL = 2                    # the account allows 2 running jobs per user (sacctmgr maxjobs=2)
PARTS = 2                       # each job is followed by a continuation job (afterany) that finishes what is left
WALL = '08:00:00'               # MaxWall of cse584f26_class
SLURM = dict(account='cse584f26_class', partition='standard', cpus=8, mem='48G')   # a 32G midrun block ran out of memory
SLURM_DIR = PROJECT / 'slurm'
STATUS_DIR = PROJECT / 'strict-status'
RESULTS = PROJECT / 'results'
STAGED = {'fdj': 'dabcheck_prep', 'doc': 'dabcheck_prep', 'der': 'derived'}
STAGED_RE = {'dabcheck_prep': re.compile(r'(?<![\w-])dabcheck_prep\b'),
             'derived': re.compile(r'(?<![\w-])derived(?:/|\.sqlite\b)|\bcd\s+(?:\./)?derived\b')}
DEPS = ('duckdb', 'pandas', 'pyarrow', 'psycopg2', 'pymongo', 'yaml', 'sqlglot', 'dabcheck.llm', 'dabcheck.methods',
        'dabcheck.midrun.hook', 'dabcheck.probes.probes', 'dabcheck.derived.build', 'dabcheck.dabdata', 'dabcheck.final30.conditions')

STATE = {'port': 27017}
_N_SETUP = N.setup


# ------------------------------------------------------------------ plan

def questions():
    v = json.loads(QUESTIONS_FILE.read_text())
    return [(q['dataset'], int(q['query'])) for q in v['questions']]


def chunks(xs, n):
    k, r = divmod(len(xs), n); out, i = [], 0
    for b in range(n):
        size = k + (b < r); out.append(list(xs[i:i + size])); i += size
    return out


def block_plan(qs, block, blocks=BLOCKS, seed=SEED):
    """The questions of one block: the sorted questions in a seeded random order, cut into `blocks` equal blocks."""
    order = sorted(qs); random.Random(seed).shuffle(order)
    return chunks(order, blocks)[block]


def job_items(job, qs, seed=SEED):
    """(code, trial, dataset, query) of one job in a seeded random order: n0 | b0..b4 | pilot."""
    if job == 'n0': items, s = [('n0', 1, d, q) for d, q in sorted(qs)], seed * 1000
    elif job == 'pilot': items, s = [(c, 1, d, q) for c in F30.CODES for d, q in PILOT_QUESTIONS], seed * 1000 + 999
    else:
        assert job[0] == 'b' and job[1:].isdigit() and int(job[1:]) < BLOCKS, job
        k = int(job[1:])
        items, s = [(c, t, d, q) for c, t in PLAN[1:] for d, q in block_plan(qs, k, BLOCKS, seed)], seed * 1000 + 1 + k
    random.Random(s).shuffle(items)
    return items


def out_dir(code, trial, pilot=False):
    return N.METHOD_ARTIFACTS / (f'terra-final30-pilot-{code}' if pilot else f'terra-final30-{code}') / f'trial{trial}'


def job_root(): return N.METHOD_ARTIFACTS / 'terra-final30-jobs'
def study_dir(): return N.METHOD_ARTIFACTS / 'terra-final30-status'   # failure markers, block locks
def folder_of(c, t, d, q, pilot=False): return out_dir(c, t, pilot) / 'runs' / d / f'query{q}'


def configure(code, trial, pilot=False, port=None):
    """native104.configure for the code, this study's output directory, and the job-local mongod port in setup."""
    N.configure('codex', None, trial, method=code)
    N.OUT = out_dir(code, trial, pilot)
    if port: STATE['port'] = int(port)
    N.setup = _setup
    return N.OUT


def _setup(folder, dataset, sockets):
    work, home, env = _N_SETUP(folder, dataset, sockets)
    if sockets:
        import midrun104 as MR
        env = MR.rewrite_mongo(work, env, Path(sockets), STATE['port'])
    return work, home, env


# ------------------------------------------------------------------ resumability

def _redact(folder, key):
    if not key: return
    for base, dirs, names in os.walk(folder, followlinks=False):
        for n in names:
            p = Path(base) / n
            try:
                if p.is_symlink() or not p.is_file() or p.stat().st_size >= 50_000_000: continue
                b = p.read_bytes()
                if key in b: p.chmod(p.stat().st_mode | stat.S_IWUSR); p.write_bytes(b.replace(key, b'[REDACTED]'))
            except OSError: pass


def prepare_folder(folder, out, rerun_infra=False):
    """'done' (a recorded attempt: never rerun, unless rerun_infra and it did not complete), 'cleaned' (a partial or
    rerun attempt moved to <out>/excluded-attempts/<stamp>/<ds>/query<q>, credentials removed) or 'new'."""
    folder, out = Path(folder), Path(out)
    res = folder / 'result.json'
    if res.exists():
        try: status = json.loads(res.read_text()).get('status')
        except ValueError: status = 'unreadable'
        if not (rerun_infra and status != 'completed'): return 'done'
        reason = f'infrastructure: {status} (rerun with --rerun-infra)'
    elif folder.exists(): reason, status = 'partial: no result.json (the job ended or failed during the session)', None
    else: return 'new'
    (folder / 'client' / 'auth.json').unlink(missing_ok=True)
    ledger_reset = reset_ledger(out, folder)
    keyfile = N.KEYS.get('codex')
    _redact(folder, keyfile.read_bytes().strip() if keyfile and keyfile.exists() else None)
    stamp = datetime.datetime.now().strftime('%Y%m%dT%H%M%S') + f'-{os.getpid()}'
    dest = out / 'excluded-attempts' / stamp / folder.parent.name / folder.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(folder), str(dest))
    if ledger_reset: ledger_reset['moved_to'] = str(dest)
    write(dest / 'excluded.json', {'reason': reason, 'previous_status': status,
                                   'ledger_reset': {k: ledger_reset[k] for k in ('qkey', 'usd')} if ledger_reset else None, 'moved_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                   'slurm_job_id': os.getenv('SLURM_JOB_ID')})
    print('EXCLUDED', str(dest), reason, flush=True)
    return 'cleaned'


def reset_ledger(out, folder):
    """The INT/GEN checker ledger (<out>/midrun-ledger.json, dabcheck/midrun/hook.py) charges spend per question; an
    excluded attempt's spend must not shrink the rerun's budget. Under the ledger's lock: move the question's spend to
    an `excluded` list and lower `total`. Returns {'qkey', 'usd'} or None (no ledger, or nothing spent)."""
    path = Path(out) / 'midrun-ledger.json'
    if not path.exists(): return None
    from dabcheck.midrun.ledger import locked_json
    qkey = Path(folder).parent.name + '/' + Path(folder).name
    with locked_json(path, {'questions': {}, 'total': 0.0}) as d:
        usd = float(d.get('questions', {}).pop(qkey, 0.0) or 0.0)
        if not usd: return None
        d['total'] = round(max(0.0, float(d.get('total', 0.0)) - usd), 9)
        rec = {'qkey': qkey, 'usd': usd, 'at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'slurm_job_id': os.getenv('SLURM_JOB_ID')}
        d.setdefault('excluded', []).append(rec)
    return dict(rec)


def block_lock(job):
    """An exclusive, non-blocking lock on <study_dir>/locks/<job>.lock, held while the returned file stays open;
    None if another process (a second job on the same block) holds it."""
    p = study_dir() / 'locks' / f'{job}.lock'; p.parent.mkdir(parents=True, exist_ok=True)
    f = open(p, 'a+')
    try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        f.close()
        if e.errno in (errno.EAGAIN, errno.EACCES): return None
        raise
    f.seek(0); f.truncate(); f.write(json.dumps({'slurm_job_id': os.getenv('SLURM_JOB_ID'), 'pid': os.getpid(), 'host': os.uname().nodename}) + '\n'); f.flush()
    return f


def is_done(item, pilot=False, rerun_infra=False):
    res = folder_of(*item, pilot=pilot) / 'result.json'
    if not res.exists(): return False
    if not rerun_infra: return True
    try: return json.loads(res.read_text()).get('status') == 'completed'
    except ValueError: return False


def need_s(item, margin=MARGIN_S): return SESSION_CAP_S * (2 if item[0] == 'sqv' else 1) + margin


def run_plan(items, run, workers=CONCURRENCY, deadline=float('inf'), clock=time.monotonic, margin=MARGIN_S):
    """Run items in order, `workers` at a time; an item starts only if its worst-case duration fits before `deadline`
    (it is skipped otherwise: the continuation job runs it). Returns ({item: result}, skipped items in order)."""
    pending, results, skipped, lock = list(items), {}, set(), threading.Lock()

    def take():
        with lock:
            while pending:
                it = pending.pop(0)
                if clock() + need_s(it, margin) <= deadline: return it
                skipped.add(it)
            return None

    def worker():
        while True:
            it = take()
            if it is None: return
            try: results[it] = run(it)
            except Exception as e: results[it] = e
    threads = [threading.Thread(target=worker) for _ in range(max(1, workers))]
    for t in threads: t.start()
    for t in threads: t.join()
    return results, [i for i in items if i in skipped]


# ------------------------------------------------------------------ preflight

def check_binary():
    sha = digest(N.CODEX)
    if not sha.startswith(BINARY_PREFIX):
        raise SystemExit(f'codex binary {N.CODEX}: sha256 {sha[:12]}..., expected {BINARY_PREFIX}...; aborting')
    return sha


def _ok(ok, **kw): return {'ok': bool(ok), **kw}


def check_prep(codes, qs):
    out = {}
    if os.environ.get('DAB_PREP_ROOT'):
        out['DAB_PREP_ROOT'] = _ok(False, detail='set: it would point der and fdj/doc at the same root; unset it')
    from dabcheck.methods import has_prep
    for code in [c for c in ('fdj', 'doc', 'der') if c in codes]:
        N.configure('codex', None, 1, method=code); pm, root = N.prep_method(), N.prep_root()
        if pm == 'derived':
            built = json.loads((PROJECT / 'docs/final30/derived.json').read_text())['datasets']
            want = sorted(d for d, v in built.items() if (v.get('accepted') or 0) > 0)
            missing = [d for d in want if not ((root / 'derived' / d / 'MANIFEST.json').exists() and (root / 'derived' / d / 'derived.sqlite').exists())]
            staged = sorted({d for d, q in qs if d in want and d not in missing})
        else:
            from dabcheck.specs import datasets
            missing = [d for d in datasets(pm) if not (root / pm / d / 'MANIFEST.json').exists()]
            staged = sorted({d for d, q in qs if has_prep(root, pm, d)})
        out[code] = _ok(root.is_dir() and not missing, root=str(root), missing=missing, study_datasets_staged=staged)
    return out


def check_cards(qs):
    """Card files exist; statuses from MANIFEST.json only (card contents are never opened)."""
    root = N.final30_cards(); m = root / 'MANIFEST.json'
    if not m.exists(): return _ok(False, root=str(root), detail='no MANIFEST.json')
    cards = json.loads(m.read_text()).get('cards', {})
    missing = [f'{d}:{q}' for d, q in qs if not (root / d / f'query{q}.json').exists()]
    status = {f'{d}:{q}': (cards.get(f'{d}/{q}') or {}).get('status', 'absent') for d, q in qs}
    return _ok(not missing, root=str(root), missing=missing, statuses=dict(collections.Counter(status.values())),
               not_ok=[k for k, v in status.items() if v != 'ok'])


def check_deps():
    code = 'import importlib\nfor m in %r: importlib.import_module(m)\nprint("DEPS_OK")' % (DEPS,)
    r = subprocess.run([sys.executable, '-c', code], cwd=PROJECT, capture_output=True, text=True, timeout=300)
    return _ok(r.returncode == 0 and 'DEPS_OK' in r.stdout, python=sys.executable, stderr=r.stderr[-1500:])


def run_checks(codes=F30.CODES, qs=None, pilot=True):
    """All static checks; the binary hash is checked first and aborts."""
    sha = check_binary()
    qs = list(qs if qs is not None else questions())
    c = {'binary': _ok(True, sha256=sha, path=str(N.CODEX))}
    try: v = subprocess.run([str(N.CODEX), '--version'], capture_output=True, text=True, timeout=60).stdout.strip()
    except Exception as e: v = f'error: {e}'
    c['cli_version'] = _ok(CLI_VERSION in v, version=v)
    key = N.KEYS['codex']
    mode = stat.S_IMODE(key.stat().st_mode) if key.exists() else None
    c['toolkit_key'] = _ok(key.exists() and mode & 0o077 == 0, path=str(key), exists=key.exists(), mode=oct(mode) if mode is not None else None)
    try: head = subprocess.check_output(['git', '-C', str(N.ROOT), 'rev-parse', 'HEAD'], text=True).strip()
    except Exception as e: head = f'error: {e}'
    c['dab_pin'] = _ok(head == PIN, head=head)
    manifest = N.ROOT.parent / 'data-manifest.json'
    try:
        m = json.loads(manifest.read_text()); c['data_manifest'] = _ok(len(m['queries']) == 104 and all(x['verified'] for x in m['files']))
    except Exception as e: c['data_manifest'] = _ok(False, detail=str(e)[:300])
    tasks = set(all_tasks(N.ROOT))
    pq = PILOT_QUESTIONS if pilot else []
    c['questions'] = _ok(len(qs) == 30 and set(qs) <= tasks and set(pq) <= tasks and not set(pq) & set(qs),
                         study=len(qs), missing=sorted(f'{d}:{q}' for d, q in set(qs) | set(pq) if (d, q) not in tasks))
    c.update(check_prep(codes, qs + pq))
    if set(codes) & set(F30.CARDED): c['cards'] = check_cards(qs + pq)
    c['images'] = _ok(all((PROJECT / 'runtime' / n).exists() for n in ('postgres17.sif', 'mongo8.sif')))
    c['singularity'] = _ok(shutil.which('singularity') is not None)
    c['deps'] = check_deps()
    try: commit = subprocess.check_output(['git', '-C', str(PROJECT), 'rev-parse', 'HEAD'], text=True).strip()
    except Exception: commit = None
    return {'passed': all(x['ok'] for x in c.values()), 'project_commit': commit, 'checks': c}


def cmd_preflight(a):
    codes = sorted({c for c, *_ in job_items(a.job, questions())}) if a.job else F30.CODES
    r = run_checks(codes)
    print('PREFLIGHT', json.dumps(r, indent=1), flush=True)
    if not r['passed']: raise SystemExit('preflight failed: ' + ', '.join(k for k, v in r['checks'].items() if not v['ok']))
    return r


# ------------------------------------------------------------------ one session

def prepare_verifier():
    """sqv: sessions run in separate processes, so the sweep budget (native104.VERIFY_BUDGET) is enforced against the
    verify.json costs recorded so far in this trial."""
    from dabcheck.llm import ToolkitLLM
    spent = sum(float(json.loads(p.read_text()).get('cost_usd') or 0) for p in Path(N.OUT).glob('runs/*/query*/verify.json'))
    N._VERIFY['llm'] = ToolkitLLM(model=N.MODEL, cheap_model=N.MODEL, allowed_models={N.MODEL}, budget_usd=max(0.0, N.VERIFY_BUDGET - spent))


def parse_task(s):
    d, q = s.rsplit(':', 1); return d, int(q)


def cmd_task(a):
    sockets = Path(a.sockets) if a.sockets else None
    configure(a.code, a.trial, a.pilot, a.port)
    pf = json.loads(Path(a.preflight).read_text())
    assert pf.get('passed') and str(pf.get('binary_sha256', '')).startswith(BINARY_PREFIX), 'no passing preflight'
    d, q = parse_task(a.task)
    folder = N.OUT / 'runs' / d / f'query{q}'
    if prepare_folder(folder, N.OUT, a.rerun_infra) == 'done':
        print('SKIP', a.code, a.trial, d, q, flush=True); return
    if N.sqlverify_active(): prepare_verifier()
    return N.one(d, q, sockets, pf)


# ------------------------------------------------------------------ one job

def self_cmd(*args): return [sys.executable, '-u', str(PROJECT / 'final30.py')] + [str(x) for x in args]


def protocol(code, trial, job, items, pf, port, parallel, pilot):
    return {'model': N.MODEL, 'harness': 'codex', 'code': code, 'trial': trial, 'pilot': pilot, 'job': job,
            'slurm_job_id': os.getenv('SLURM_JOB_ID'), 'questions': sorted({(d, q) for c, t, d, q in items if (c, t) == (code, trial)}),
            'order': [list(i) for i in items], 'seed': SEED, 'blocks': BLOCKS, 'upstream_commit': PIN,
            'cli_version': CLI_VERSION, 'binary_sha256': pf.get('binary_sha256'), 'condition': N.condition(),
            'hook': F30.hook_command('<folder>', code, N.MODEL, int(os.environ.get(F30.CHECKER_ENV, '2'))) if code in F30.HOOKED else None,
            'bypass_hook_trust': F30.BYPASS_HOOK_TRUST if code in F30.HOOKED else None,
            'prep_root': str(N.prep_root()) if N.prep_method() else None, 'method_llm': N.MODEL,
            'verify_budget_usd': N.VERIFY_BUDGET if code == 'sqv' else None, 'session_cap_s': SESSION_CAP_S,
            'deadline_guard': f'a session starts only if {SESSION_CAP_S} s (x2 for sqv) + {MARGIN_S} s fit before the wall',
            'concurrency_per_job': CONCURRENCY, 'parallel_jobs': parallel, 'mongo_port': port,
            'sandbox': 'native104 Codex profile (unix-proxy-v2), unchanged'}


def job_preflight(sockets, port, jobid):
    """native104 sandbox and database preflight once per job (no inference), in this job's own directory."""
    configure('n0', 1, port=port)
    N.OUT = job_root() / str(jobid)
    pf = N.preflight()
    N.database_preflight(Path(sockets))
    assert pf['binary_sha256'].startswith(BINARY_PREFIX), pf['binary_sha256']
    return N.OUT / 'preflight-latest.json'


def cmd_block(a):
    assert os.getenv('SLURM_JOB_ID'), 'Use a Slurm compute allocation'
    t0, jobid, pilot = time.monotonic(), os.environ['SLURM_JOB_ID'], a.job == 'pilot'
    lock = block_lock(a.job)
    if lock is None:
        print('JOB_LOCKED', a.job, 'another job holds', str(study_dir() / 'locks' / f'{a.job}.lock'), '- exiting without running', flush=True)
        return 0
    qs = questions(); items = job_items(a.job, qs)
    todo = [i for i in items if not is_done(i, pilot, a.rerun_infra)]
    print('JOB', a.job, 'items', len(items), 'todo', len(todo), flush=True)
    if not todo:
        print('JOB_COMPLETE', a.job, flush=True); return 0
    pre = run_checks(sorted({c for c, *_ in todo}), qs, pilot=True)
    write(job_root() / jobid / 'checks.json', pre)
    if not pre['passed']: raise SystemExit('preflight failed: ' + ', '.join(k for k, v in pre['checks'].items() if not v['ok']))
    import midrun104 as MR
    port = a.port or MR.default_port()
    sockets = MR.services_port(PROJECT, N.ROOT, Path(os.environ.get('SLURM_TMPDIR', '/tmp')) / f'dab-final30-services-{jobid}', port)
    pf_path = job_preflight(sockets, port, jobid); pf = json.loads(pf_path.read_text())
    for c, t in dict.fromkeys((c, t) for c, t, d, q in todo):
        configure(c, t, pilot, port)
        write(N.OUT / 'block-protocol' / f'{a.job}-{jobid}.json', protocol(c, t, a.job, items, pf, port, a.parallel, pilot))
    print('JOB_START', a.job, 'port', port, 'sessions', len(todo), flush=True)

    def one(item):
        c, t, d, q = item
        args = ['task', '--code', c, '--trial', t, '--task', f'{d}:{q}', '--sockets', sockets, '--port', port, '--preflight', pf_path]
        return subprocess.run(self_cmd(*args, *(['--pilot'] if pilot else []), *(['--rerun-infra'] if a.rerun_infra else []))).returncode
    results, skipped = run_plan(todo, one, CONCURRENCY, t0 + a.wall_s)
    missing = [i for i in items if not is_done(i, pilot)]
    failed = [list(i) for i, rc in results.items() if rc]
    summary = {'job': a.job, 'slurm_job_id': jobid, 'items': len(items), 'ran': len(results), 'skipped_deadline': [list(i) for i in skipped],
               'failed_subprocesses': failed, 'missing_results': [list(i) for i in missing], 'elapsed_s': time.monotonic() - t0}
    write(job_root() / jobid / 'summary.json', summary)
    print('JOB_SUMMARY', json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in summary.items()}), flush=True)
    if skipped: raise SystemExit(3)        # the continuation job runs what is left
    if missing: raise SystemExit(1)
    print('JOB_FINISHED', a.job, flush=True)
    return 0


# ------------------------------------------------------------------ finalize

def _jsonl(path):
    out = []
    if not Path(path).exists(): return out
    for line in Path(path).read_text(errors='replace').splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        if isinstance(e, dict): out.append(e)
    return out


def _events(folder): return _jsonl(Path(folder) / 'events.jsonl') + _jsonl(Path(folder) / 'events_round2.jsonl')


def run_fields(folder, code, record):
    """Funnel inputs of one run (both rounds): hook log counts, staged files read, event counts, reach."""
    folder = Path(folder); rows = _jsonl(folder / 'midrun_checks.jsonl'); ev = _events(folder)
    steps = {(str(r.get('round', 1)), r.get('step')) for r in rows if r.get('step') is not None}
    out = {'hook_rows': len(rows), 'hook_fires': len(steps),
           'delivered': sum(bool(r.get('delivered')) for r in rows),
           'delivered_steps': len({(str(r.get('round', 1)), r.get('step')) for r in rows if r.get('delivered')}),
           'would_warn': sum(bool(r.get('would_warn')) for r in rows), 'would_notice': sum(bool(r.get('would_notice')) for r in rows),
           'duplicates': sum(bool(r.get('duplicate')) for r in rows), 'hook_errors': sum(bool(r.get('error')) for r in rows),
           'unchecked': sum(bool(r.get('unchecked')) for r in rows)}
    try: out['probe_delivered_count'] = json.loads((folder / 'probe_state.json').read_text()).get('delivered_count')
    except (OSError, ValueError): out['probe_delivered_count'] = None
    commands = []
    for e in ev:
        i = e.get('item') if e.get('type') == 'item.completed' else None
        if isinstance(i, dict) and i.get('type') == 'command_execution':
            c = i.get('command'); commands.append(' '.join(map(str, c)) if isinstance(c, list) else str(c or ''))
    out['command_events'] = len(commands)
    # Codex reports the --dangerously-bypass-hook-trust warning as item.completed items of type "error": not API errors
    out['item_error_events'] = sum(e.get('type') == 'item.completed' and isinstance(e.get('item'), dict) and e['item'].get('type') == 'error' for e in ev)
    out['api_errors_top_level'] = sum(e.get('type') in ('error', 'turn.failed') for e in ev)
    if code in STAGED:
        hits = [c for c in commands if STAGED_RE[STAGED[code]].search(c)]
        out.update(staged_read_commands=len(hits), staged_read=bool(hits), staged_readme_read=any('README' in c for c in hits))
    if code in STAGED: out['reach'] = bool(record.get('method_inputs_staged'))
    elif code == 'sqv': out['reach'] = bool(record.get('verify_rejected'))
    elif code in ('int', 'gen', 'prb'): out['reach'] = out['delivered'] > 0
    else: out['reach'] = None
    return out


METHOD_COLS = ['dataset', 'query', 'method', 'trial', 'status', 'passed', 'reach', 'method_inputs_staged', 'staged_read',
               'staged_read_commands', 'staged_readme_read', 'hook_fires', 'command_events', 'hook_rows', 'delivered', 'delivered_steps',
               'would_warn', 'would_notice', 'duplicates', 'hook_errors', 'unchecked', 'probe_delivered_count', 'card_status',
               'round1_passed', 'round2_ran', 'round2_status', 'round2_passed', 'verify_sql_found', 'verify_checked', 'verify_rejected',
               'verify_error', 'api_errors', 'api_errors_top_level', 'item_error_events', 'input_tokens', 'cached_input_tokens',
               'output_tokens', 'tool_calls', 'command_calls', 'duration_s']
SUM_FIELDS = ['hook_fires', 'command_events', 'hook_rows', 'delivered', 'delivered_steps', 'would_warn', 'would_notice', 'duplicates',
              'hook_errors', 'item_error_events', 'api_errors_top_level', 'input_tokens', 'cached_input_tokens', 'output_tokens', 'tool_calls']


def method_rows(out, code):
    rows = []
    for f in sorted(Path(out).glob('runs/*/query*/result.json')):
        r = json.loads(f.read_text()); rows.append({**r, **run_fields(f.parent, code, r)})
    return rows


def archive(OUT, rows):
    """Source snapshot, archive manifest (credential scan), tar.gz under METHOD_ARCHIVES, results copy (midrun104 style)."""
    packages = {d.metadata['Name']: d.version for d in importlib.metadata.distributions() if d.metadata.get('Name')}
    write(OUT / 'runtime-packages.json', {'python': sys.version, 'packages': dict(sorted(packages.items()))})
    source = OUT / 'source-snapshot'; source.mkdir(exist_ok=True)
    rels = ['final30.py', 'native104.py', 'midrun104.py', 'finalize104.py', 'codex104/run.py', 'codex104/preflight.py', 'codex104/report.py',
            'requirements.txt', 'docs/final30_questions.json']
    rels += [str(f.relative_to(PROJECT)) for f in sorted((PROJECT / 'docs/final30').glob('*.json'))]
    rels += [str(f.relative_to(PROJECT)) for f in sorted((PROJECT / 'dabcheck').rglob('*.py')) if '__pycache__' not in f.parts]
    for rel in rels:
        if (PROJECT / rel).exists():
            dest = source / rel; dest.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(PROJECT / rel, dest)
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
    tgz = N.METHOD_ARCHIVES / f'{OUT.parent.name}-{OUT.name}.tar.gz'

    def keep(i):
        if i.name.endswith('/ARCHIVE.json'): return None
        if i.name.endswith('/client/.tmp/plugins') and (representative is None or i.name != OUT.name + '/' + str(representative.relative_to(OUT))): return None
        return i
    with tarfile.open(tgz, 'w:gz', dereference=False) as tar: tar.add(OUT, arcname=OUT.name, filter=keep)
    with tarfile.open(tgz, 'r:gz') as tar:
        index = {m.name: m for m in tar.getmembers()}
        for item in files:
            name = OUT.name + '/' + item['path']; assert name in index, 'Archive member missing: ' + name
            if 'sha256' in item: assert hashlib.sha256(tar.extractfile(index[name]).read()).hexdigest() == item['sha256'], 'Archive checksum mismatch: ' + name
    record = {'path': str(tgz), 'sha256': digest(tgz), 'bytes': tgz.stat().st_size, 'files': len(files), 'coverage': len(rows),
              'data_included': False, 'full_trajectories_included': True}
    write(OUT / 'ARCHIVE.json', record)
    (tgz.parent / (tgz.name + '.sha256')).write_text(record['sha256'] + '  ' + tgz.name + '\n')
    dest = N.results_dir(); shutil.copytree(OUT / 'reports', dest, dirs_exist_ok=True)
    for n in ['protocol.json', 'ARCHIVE.json', 'original-data-manifest.json', 'runtime-packages.json', 'archive-manifest.json']:
        if (OUT / n).exists(): shutil.copyfile(OUT / n, dest / n)
    return record


def finalize_one(code, trial, pilot=False, status=False):
    """finalize104 for one condition-trial of this study (coverage = the 30 questions; pilot: no coverage check, no archive)."""
    N.configure('codex', None, trial, method=code)
    OUT = N.OUT = out_dir(code, trial, pilot)
    rows = [json.loads(f.read_text()) for f in sorted(OUT.glob('runs/*/query*/result.json'))]
    rep = {'code': code, 'trial': trial, 'pilot': pilot, 'finished': len(rows), 'correct': sum(r.get('passed') is True for r in rows),
           'statuses': dict(collections.Counter(r.get('status') for r in rows))}
    print('STATUS', json.dumps(rep), flush=True)
    if status or (pilot and not rows): return rep
    expected = set(PILOT_QUESTIONS if pilot else questions())
    got = {(r['dataset'], r['query']) for r in rows}
    if not pilot:
        assert got == expected and len(rows) == len(expected), f'Coverage incomplete: {len(expected - got)} missing, {len(got - expected)} extra'
        assert all(r['status'] == 'completed' and r.get('grading_status') == 'scored' and isinstance(r.get('passed'), bool) for r in rows), 'Unscored trials need review'
    assert not list(OUT.glob('runs/*/query*/client/auth.json')), 'Credential cleanup incomplete'
    summary = generate(OUT)
    mrows = method_rows(OUT, code)
    with (OUT / 'reports/method_runs.csv').open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=METHOD_COLS, extrasaction='ignore'); w.writeheader()
        for r in sorted(mrows, key=lambda r: (r['dataset'], r['query'])): w.writerow({k: r.get(k) for k in METHOD_COLS})
    summary.update(code=code, trial=trial, pilot=pilot, expected=len(expected), question_micro_accuracy=rep['correct'] / len(expected),
                   reach=sum(r.get('reach') is True for r in mrows), staged_read=sum(bool(r.get('staged_read')) for r in mrows),
                   round2_ran=sum(bool(r.get('round2_ran')) for r in mrows), round2_passed=sum(r.get('round2_passed') is True for r in mrows),
                   verify_rejected=sum(bool(r.get('verify_rejected')) for r in mrows),
                   runs_with_hook_fires=sum(r['hook_fires'] > 0 for r in mrows), total_agent_duration_s=sum(r.get('duration_s') or 0 for r in rows),
                   **{f'total_{k}': sum(r.get(k) or 0 for r in mrows) for k in SUM_FIELDS})
    write(OUT / 'reports/aggregate_metrics.json', summary)
    excluded = sorted(str(p.parent.relative_to(OUT)) for p in OUT.glob('excluded-attempts/*/*/*/excluded.json'))
    write(OUT / 'reports/attempt-accounting.json', {'valid_trials': len(rows), 'excluded_attempts': excluded,
                                                    'note': 'Excluded attempts (partial or rerun sessions) are not counted in accuracy.'})
    protos = {p.name: json.loads(p.read_text()) for p in sorted(OUT.glob('block-protocol/*.json'))}
    if protos: write(OUT / 'protocol.json', {'code': code, 'trial': trial, 'pilot': pilot, 'jobs': protos})
    manifest = N.ROOT.parent / 'data-manifest.json'
    if manifest.exists(): shutil.copyfile(manifest, OUT / 'original-data-manifest.json')
    if pilot:
        print('PILOT_FINALIZED', json.dumps({k: summary.get(k) for k in ('code', 'correct', 'reach', 'staged_read', 'round2_ran', 'total_hook_fires',
                                                                         'total_command_events', 'total_delivered', 'total_hook_errors')}), flush=True)
        return {**rep, 'summary': summary}
    rep['archive'] = archive(OUT, rows)
    print('FINALIZED', json.dumps(rep), flush=True)
    return rep


def per_question(codes, qs, pilot=False):
    """s_m(q) = runs right out of the trials of code m, with the funnel inputs per question."""
    table = []
    for code in codes:
        trials = [t for c, t in PLAN if c == code]
        for d, q in qs:
            runs = []
            for t in trials:
                f = folder_of(code, t, d, q, pilot)
                if (f / 'result.json').exists():
                    r = json.loads((f / 'result.json').read_text()); runs.append({**r, **run_fields(f, code, r)})
            table.append({'code': code, 'dataset': d, 'query': q, 'trials': len(runs), 's': sum(r.get('passed') is True for r in runs),
                          **{f'passed_t{r["trial"]}': r.get('passed') for r in runs},
                          'reach': sum(r.get('reach') is True for r in runs), 'staged_read': sum(bool(r.get('staged_read')) for r in runs),
                          'delivered': sum(r['delivered'] for r in runs), 'hook_fires': sum(r['hook_fires'] for r in runs),
                          'command_events': sum(r['command_events'] for r in runs), 'round2_ran': sum(bool(r.get('round2_ran')) for r in runs)})
    return table


def cmd_finalize(a):
    pairs = [(c, 1) for c in F30.CODES] if a.pilot else list(PLAN)
    if a.code: pairs = [(c, t) for c, t in pairs if c == a.code and (a.trial is None or t == a.trial)]
    done, failed = [], {}
    for c, t in pairs:
        try: done.append(finalize_one(c, t, a.pilot, a.status))
        except AssertionError as e: failed[f'{c}/trial{t}'] = str(e); print('NOT_FINALIZED', c, t, e, flush=True)
    if a.status: return
    qs = PILOT_QUESTIONS if a.pilot else questions()
    codes = list(dict.fromkeys(c for c, t in pairs))
    table = per_question(codes, qs, a.pilot)
    dest = RESULTS / ('terra-final30-pilot' if a.pilot else 'terra-final30'); dest.mkdir(parents=True, exist_ok=True)
    filtered = bool(a.code or a.trial)       # a filtered run never overwrites the study-level files
    suffix = ('.' + (a.code or 'all') + (f'-t{a.trial}' if a.trial else '')) if filtered else ''
    cols = list(dict.fromkeys(k for r in table for k in r))
    with (dest / f'per_question{suffix}.csv').open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(table)
    funnel = {c: {k: sum(r[k] for r in table if r['code'] == c) for k in ('s', 'trials', 'reach', 'staged_read', 'delivered', 'hook_fires',
                                                                          'command_events', 'round2_ran')} for c in codes}
    write(dest / f'funnel{suffix}.json', {'complete': not failed and not filtered, 'not_finalized': failed, 'per_code': funnel,
                                          'filter': {'code': a.code, 'trial': a.trial} if filtered else None,
                                 'note': 'Inputs for spec Sec. 5: s_m(q) per question in per_question.csv; uptake needs the trace rule + keyword pass.'})
    print('STUDY', json.dumps({'complete': not failed and not filtered, 'filtered': filtered, 'not_finalized': list(failed)}), flush=True)
    if failed and not a.pilot: raise SystemExit(1)


# ------------------------------------------------------------------ Slurm

def seconds(hms):
    h, m, s = map(int, hms.split(':')); return h * 3600 + m * 60 + s


def header(name, time_, cpus=SLURM['cpus'], mem=SLURM['mem'], dependent=False):
    assert seconds(time_) <= seconds(WALL), time_
    return ('#!/bin/bash\n'f'#SBATCH --job-name={name}\n#SBATCH --account={SLURM["account"]}\n#SBATCH --partition={SLURM["partition"]}\n'
            + ('#SBATCH --kill-on-invalid-dep=yes\n' if dependent else '') +
            f'#SBATCH --cpus-per-task={cpus}\n#SBATCH --mem={mem}\n#SBATCH --time={time_}\n#SBATCH --output={STATUS_DIR}/{name}-%j.log\n'
            f'set -euo pipefail\nmodule load python/3.12.1 singularity\ncd {PROJECT}\n'
            'unset DAB_PREP_ROOT   # fdj/doc read <scratch>/dab-prep-terra, der <scratch>/dab-derived (native104.prep_root)\n')


PY = 'strict/.venv/bin/python -u'


def plan_jobs(parallel=PARALLEL, parts=PARTS, blocks=BLOCKS):
    """N0 (and its continuation parts), then the block jobs (afterok on N0; at most `parallel` at a time), then finalize."""
    jobs = []

    def add(job, part, deps, body, time_=WALL, **kw):
        name = f'f30-{job}' + (f'-p{part}' if part > 1 else '')
        jobs.append({'job': job, 'part': part, 'name': name, 'deps': deps, 'script': str(SLURM_DIR / f'{name}.sbatch'),
                     'body': header(name, time_, dependent=bool(deps), **kw) + body})
        return name

    def chain(job, first_deps, always=()):
        prev = None
        for p in range(1, parts + 1):
            prev = add(job, p, first_deps if p == 1 else [['afterany', prev]] + list(always),
                       f'{PY} final30.py block --job {job} --wall-s {seconds(WALL)} --parallel {parallel}\n')
        return prev
    n0 = chain('n0', [])
    need_n0 = [['afterok', n0]]          # with --kill-on-invalid-dep a failed N0 cancels every later job
    last = []
    for k in range(blocks):
        deps = need_n0 + ([['afterany', last[k - parallel]]] if k >= parallel else [])
        last.append(chain(f'b{k}', deps, need_n0))
    fin = add('finalize', 1, need_n0 + [['afterany', n] for n in last], f'{PY} final30.py finalize\n', '04:00:00', cpus=2, mem='16G')
    # watchers: run only if the watched job ends non-zero (else cancelled as an invalid dependency); they write a marker
    for marker, watched in [('N0_FAILED', n0)] + [(f'BLOCK_FAILED_b{k}', n) for k, n in enumerate(last)] + [('FINALIZE_FAILED', fin)]:
        name = f'f30-watch-{marker.lower()}'
        jobs.append({'job': 'watch', 'part': 1, 'name': name, 'deps': [['afternotok', watched]], 'script': str(SLURM_DIR / f'{name}.sbatch'),
                     'body': header(name, '00:10:00', cpus=1, mem='1G', dependent=True)
                     + f'{PY} final30.py mark --marker {marker} --job {watched}\n'})
    return jobs


RECOVERY = {'N0_FAILED': 'N0 did not finish: every block, continuation and finalize job was cancelled (kill-on-invalid-dep). '
                         'Inspect strict-status/f30-n0*.log and the job summary under terra-final30-jobs/, rerun N0 '
                         '(sbatch slurm/f30-n0.sbatch), then submit the block jobs again (final30.py submit; finished sessions are skipped).',
            'FINALIZE_FAILED': 'finalize exited non-zero: run final30.py finalize --status, fix or rerun the incomplete condition-trials, '
                               'then sbatch slurm/f30-finalize.sbatch without dependencies.'}


def cmd_mark(a):
    """Watcher job body: write <study_dir>/<marker>.json and say so in the log."""
    rec = {'marker': a.marker, 'failed_job': a.job, 'watcher_slurm_job_id': os.getenv('SLURM_JOB_ID'),
           'at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
           'recovery': RECOVERY.get(a.marker, 'the block job and its continuation ended non-zero: see strict-status/f30-<block>*.log and '
                                              'terra-final30-jobs/<jobid>/summary.json; resubmit the block (it resumes); finalize reports it as NOT_FINALIZED.')}
    write(study_dir() / f'{a.marker}.json', rec)
    print(a.marker, json.dumps(rec), flush=True)
    return rec


def write_jobs(jobs):
    SLURM_DIR.mkdir(parents=True, exist_ok=True); STATUS_DIR.mkdir(parents=True, exist_ok=True)
    for j in jobs: Path(j['script']).write_text(j['body'])


def sbatch(script, deps, ids):
    dep = ','.join(f'{kind}:{ids[name]}' for kind, name in deps)
    cmd = ['sbatch', '--parsable'] + ([f'--dependency={dep}'] if dep else []) + [str(script)]
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip().split(';')[0]


def submit_jobs(jobs, dry_run):
    write_jobs(jobs)
    if dry_run:
        print('DRY_RUN', json.dumps([{k: j[k] for k in ('job', 'part', 'name', 'deps', 'script')} for j in jobs], indent=1), flush=True)
        return None
    ids = {}
    for j in jobs: ids[j['name']] = sbatch(j['script'], j['deps'], ids)
    print('SUBMITTED', json.dumps(ids), flush=True)
    return ids


def cmd_submit(a):
    return submit_jobs(plan_jobs(a.parallel, a.parts), a.dry_run)


def cmd_pilot(a):
    body = (f'{PY} final30.py block --job pilot --wall-s {seconds(a.time)} || echo "BLOCK_EXIT $?"\n'
            f'{PY} final30.py finalize --pilot\n')
    name = 'f30-pilot'
    jobs = [{'job': 'pilot', 'part': 1, 'name': name, 'deps': [], 'script': str(SLURM_DIR / f'{name}.sbatch'), 'body': header(name, a.time) + body}]
    return submit_jobs(jobs, a.dry_run)


def arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('preflight'); s.add_argument('--job', help='check only the codes of this job (n0, b0..b4, pilot)')
    s = sub.add_parser('pilot'); s.add_argument('--dry-run', action='store_true'); s.add_argument('--time', default='04:00:00')
    s = sub.add_parser('block'); s.add_argument('--job', required=True); s.add_argument('--wall-s', type=int, default=seconds(WALL))
    s.add_argument('--port', type=int); s.add_argument('--parallel', type=int, default=PARALLEL, help='recorded in the protocol')
    s.add_argument('--rerun-infra', action='store_true', help='also rerun sessions whose result is not completed (moved to excluded-attempts)')
    s = sub.add_parser('task'); s.add_argument('--code', choices=F30.CODES, required=True); s.add_argument('--trial', type=int, required=True)
    s.add_argument('--task', required=True); s.add_argument('--sockets'); s.add_argument('--port', type=int); s.add_argument('--preflight', required=True)
    s.add_argument('--pilot', action='store_true'); s.add_argument('--rerun-infra', action='store_true')
    s = sub.add_parser('finalize'); s.add_argument('--code', choices=F30.CODES); s.add_argument('--trial', type=int)
    s.add_argument('--pilot', action='store_true'); s.add_argument('--status', action='store_true')
    s = sub.add_parser('mark'); s.add_argument('--marker', required=True); s.add_argument('--job', required=True)
    s = sub.add_parser('submit'); s.add_argument('--dry-run', action='store_true')
    s.add_argument('--parallel', type=int, default=PARALLEL); s.add_argument('--parts', type=int, default=PARTS)
    return p.parse_args(argv)


def main(argv=None):
    a = arguments(argv)
    return {'preflight': cmd_preflight, 'pilot': cmd_pilot, 'block': cmd_block, 'task': cmd_task, 'finalize': cmd_finalize,
            'submit': cmd_submit, 'mark': cmd_mark}[a.cmd](a)


if __name__ == '__main__':
    main()
