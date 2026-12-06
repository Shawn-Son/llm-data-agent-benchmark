"""Metamorphic test of the recorded attempts: does an attempt's answer survive a rewrite of the data that keeps its meaning?

    python experiments/exp_metamorph.py build                       # rewritten copies of the databases (dabcheck/metamorph.py)
    python experiments/exp_metamorph.py replay [--workers 8]        # re-run every attempt's commands on the original and the rewritten data
    python experiments/exp_metamorph.py score [--name dab]          # flags against grades -> results/metamorph_<name>.{json,md}

build   per dataset, plans the columns that hold dates in several formats or one value in several writings, and writes
        <DAB_LIVE>/metamorph/data/<dataset>/ : the dataset as the sessions see it, with those columns rewritten.
replay  per attempt (<DAB_LIVE>/<--attempts>/<dataset>/query<N>/trial<T>), runs the commands the session ran
        (stepcheck/steps.jsonl: Bash, Write, Edit), unchanged and in order, in the session's jail, twice: on the original
        data and on the rewritten data. The jail maps a fresh folder to the path of the session's folder, so absolute paths
        in the commands work and the recording is not touched. No model is called.
score   the answer step of an attempt is the last step whose output (on the original data) holds most of the values of
        the attempt's final answer. The attempt is FLAGGED when values of the answer that this step printed on the
        original data are missing from what the same step prints on the rewritten data. Before comparing, dates are put
        in one format and case and spacing are folded, so a value that is only written differently does not count.
        Grades are read only here, to score the flags.
"""
from __future__ import annotations
import argparse, concurrent.futures, json, os, re, shutil, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))

LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()
DAB = Path(os.environ.get('DAB_ROOT', Path.home() / 'DataAgentBench')).resolve()
PY = Path(sys.executable); VENV = PY.parent.parent
MM = LIVE / 'metamorph'
MAX_BYTES = 3 << 30                   # database files above this size are not rewritten
STEP_SECONDS, ATTEMPT_SECONDS, KEEP = 300, 1500, 200000


# ------------------------------------------------------------------ build

def build(datasets):
    from dabcheck import metamorph as M
    summary = {}
    for view in sorted((LIVE / 'data').iterdir()):
        ds = view.name
        if datasets and ds not in datasets: continue
        if not (view / 'query_dataset').is_dir(): continue
        out = MM / 'data' / ds
        if (out / 'plan.json').exists():
            summary[ds] = json.loads((out / 'plan.json').read_text()); print(ds, 'already built', flush=True); continue
        if out.exists(): shutil.rmtree(out)
        (out / 'query_dataset').mkdir(parents=True)
        shutil.copyfile(view / 'db_config.yaml', out / 'db_config.yaml')
        info = {}
        for f in sorted((view / 'query_dataset').iterdir()):
            real = f.resolve(); dst = out / 'query_dataset' / f.name
            plans = {}
            if real.is_file() and real.stat().st_size <= MAX_BYTES:
                try: plans = M.plan(str(real))
                except Exception: plans = {}
            if plans:
                try:
                    changed = M.mutate(str(real), str(dst), plans)
                    changed = {k: v for k, v in changed.items() if v}
                except Exception as e:
                    dst.unlink(missing_ok=True); changed = {}; print(f'  {ds}/{f.name}: rewrite failed ({type(e).__name__}: {str(e)[:120]})', flush=True)
                if changed:
                    info[f.name] = {f'{t}.{c}': {'kind': p.kind, 'rows': changed.get(f'{t}.{c}', 0), 'example': list(p.example)} for (t, c), p in plans.items() if changed.get(f'{t}.{c}')}
                    continue
                dst.unlink(missing_ok=True)
            if str(real).startswith(str(LIVE) + os.sep) and real.is_file():      # a converted file of the view: the jail hides its path,
                try: os.link(real, dst)                                   # so the same file under a second name
                except OSError: shutil.copyfile(real, dst)
            else: dst.symlink_to(real)                                    # nothing to rewrite: the original file
        (out / 'plan.json').write_text(json.dumps(info, indent=1)); summary[ds] = info
        print(ds, {k: list(v) for k, v in info.items()} or 'nothing to rewrite', flush=True)
    return summary


# ------------------------------------------------------------------ replay (outer: the jail; inner: the commands)

def inner(steps_file: str, out_dir: str, work: str):
    """Runs inside the jail: the session's commands in order; the working directory carries over as in the session."""
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    cwd, start = work, time.time()
    for i, line in enumerate(Path(steps_file).read_text().splitlines()):
        try: s = json.loads(line)
        except Exception: continue
        tool, inp = s.get('tool'), s.get('input') or {}
        text = ''
        try:
            if time.time() - start > ATTEMPT_SECONDS: text = '[replay: time for the attempt is used up]'
            elif tool == 'Write':
                p = Path(inp['file_path']); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(inp.get('content', ''))
            elif tool == 'Edit':
                p = Path(inp['file_path']); t = p.read_text()
                p.write_text(t.replace(inp['old_string'], inp['new_string']) if inp.get('replace_all') else t.replace(inp['old_string'], inp['new_string'], 1))
            elif tool == 'Bash':
                mark = out / f'{i}.cwd'
                r = subprocess.run(['bash', '-c', 'cd "$1" 2>/dev/null; eval "$2"; rc=$?; pwd > "$3"; exit $rc', '_', cwd, inp.get('command', ''), str(mark)],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=STEP_SECONDS)
                text = r.stdout.decode('utf-8', 'replace')
                if mark.exists():
                    c = mark.read_text().strip(); mark.unlink()
                    if c and Path(c).is_dir(): cwd = c
        except subprocess.TimeoutExpired as e: text = (e.stdout or b'').decode('utf-8', 'replace') + '\n[replay: step timed out]'
        except Exception as e: text = f'[replay: {type(e).__name__}: {e}]'
        (out / f'{i}.txt').write_text(text[:KEEP])
    (out / 'done').write_text('ok')


def jail(recorded: Path, fresh: Path, ds: str, variant: str) -> list:
    home = Path.home(); src = DAB / f'query_{ds}'; view = LIVE / 'data' / ds
    binds = ['--ro-bind', '/', '/', '--tmpfs', str(home), '--tmpfs', '/tmp', '--tmpfs', str(DAB), '--tmpfs', str(LIVE), '--dev', '/dev', '--proc', '/proc',
             '--ro-bind', str(VENV), str(VENV), '--ro-bind', str(REPO), str(REPO), '--ro-bind', str(src / 'query_dataset'), str(src / 'query_dataset')]
    if variant == 'mut':
        mview = MM / 'data' / ds
        plan = json.loads((mview / 'plan.json').read_text())
        binds += ['--ro-bind', str(mview), str(view)]
        for f in (mview / 'query_dataset').iterdir():                 # the rewritten files also under the benchmark's own path
            if not f.is_symlink() and f.name in plan and (src / 'query_dataset' / f.name).is_file(): binds += ['--ro-bind', str(f), str(src / 'query_dataset' / f.name)]
    else: binds += ['--ro-bind', str(view), str(view)]
    binds += ['--bind', str(fresh), str(recorded)]                   # the fresh folder stands where the session's folder was
    return ['bwrap'] + binds + ['--chdir', str(recorded / 'work'), '--die-with-parent', '--unshare-net']


def replay_one(job):
    attempts, ds, q, t, variant = job
    recorded = LIVE / attempts / ds / f'query{q}' / f'trial{t}'
    base = MM / 'replay' / variant / ds / f'query{q}' / f'trial{t}'
    if (base / 'folder' / 'replay_out' / 'done').exists(): return job, 'cached'
    if base.exists(): shutil.rmtree(base)
    fresh = base / 'folder'
    for d in ('work', 'tmp'): (fresh / d).mkdir(parents=True)
    view = LIVE / 'data' / ds
    (fresh / 'work' / 'query_dataset').symlink_to(view / 'query_dataset')
    shutil.copyfile(view / 'db_config.yaml', fresh / 'work' / 'db_config.yaml')
    shutil.copyfile(recorded / 'stepcheck' / 'steps.jsonl', fresh / 'replay_steps.jsonl')
    env = {'HOME': str(recorded), 'PATH': f'{VENV}/bin:/usr/local/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8', 'TMPDIR': str(recorded / 'tmp')}
    cmd = jail(recorded, fresh, ds, variant) + [str(PY), str(Path(__file__).resolve()), 'inner', str(recorded / 'replay_steps.jsonl'), str(recorded / 'replay_out'), str(recorded / 'work')]
    try:
        r = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=ATTEMPT_SECONDS + 120)
        if not (fresh / 'replay_out' / 'done').exists(): (base / 'error.txt').write_text(r.stdout.decode('utf-8', 'replace')[-4000:]); return job, 'failed'
    except subprocess.TimeoutExpired: return job, 'timeout'
    return job, 'ok'


def replay(attempts, datasets, workers, trials):
    jobs = []
    for d in sorted((MM / 'data').iterdir()):
        ds = d.name
        if datasets and ds not in datasets: continue
        if not json.loads((d / 'plan.json').read_text()): continue                       # nothing rewritten: no test
        for qd in sorted((LIVE / attempts / ds).glob('query[0-9]*')):
            for t in trials:
                if (qd / f'trial{t}' / 'stepcheck' / 'steps.jsonl').exists():
                    for variant in ('orig', 'mut'): jobs.append((attempts, ds, int(qd.name[5:]), t, variant))
    print(f'{len(jobs)} replays', flush=True)
    from collections import Counter
    c = Counter()
    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        for n, (job, status) in enumerate(pool.map(replay_one, jobs), 1):
            c[status] += 1
            if n % 40 == 0: print(n, dict(c), flush=True)
    print('replays:', dict(c))


# ------------------------------------------------------------------ score

def canon(text: str) -> str:
    """Text with what the rewrite may change folded away: dates in one format, case, spacing, thousands separators."""
    from dabcheck import metamorph as M
    import datetime as dt
    def date(m):                                                # one pass, so a date that was put in the common format is not read again
        for _, _, f, has_time, _ in M.FORMATS:
            try: return dt.datetime.strptime(m.group(0), f).strftime('%Y-%m-%d %H:%M:%S' if has_time else '%Y-%m-%d')
            except ValueError: continue
        return m.group(0)
    text = re.sub(r'(?<![\w])(?:' + '|'.join(rx for _, rx, _, _, _ in M.FORMATS) + r')(?![\w:])', date, text)
    text = re.sub(r'(?<=\d),(?=\d{3}\b)', '', text)
    return re.sub(r'\s+', ' ', text).strip().casefold()


WORD = re.compile(r'[a-z][a-z0-9_\-\.]{3,}'); NUM = re.compile(r'(?<![\w.])-?\d+(?:\.\d+)?(?![\w])')


def answer_tokens(answer: str, question: str) -> set:
    a, q = canon(answer), canon(question)
    nums = {n for n in NUM.findall(a) if len(n.lstrip('-')) >= 2}
    nums = {n.rstrip('0').rstrip('.') if '.' in n else n for n in nums}                # 12.50 is also printed as 12.5
    words = set(WORD.findall(a)) - set(WORD.findall(q))
    return {x.strip('.-') for x in nums | words if x.strip('.-')}


def outputs(base: Path) -> dict:
    d = base / 'folder' / 'replay_out'
    return {int(f.stem): f.read_text(errors='replace') for f in d.glob('*.txt')} if (d / 'done').exists() else {}


def score(attempts, name, agreement):
    sys.path.insert(0, str(HERE))
    import exp_final as X
    att = X.load(LIVE / attempts)
    judged = json.loads((HERE / agreement).read_text()) if agreement and (HERE / agreement).exists() else {}
    rows = []
    for od in sorted((MM / 'replay' / 'orig').glob('*/query*/trial*')):
        ds, q, t = od.parts[-3], int(od.parts[-2][5:]), int(od.parts[-1][5:])
        md = MM / 'replay' / 'mut' / ds / f'query{q}' / f'trial{t}'
        rec = LIVE / attempts / ds / f'query{q}' / f'trial{t}'
        o, m = outputs(od), outputs(md)
        if not o or not m or (ds, q) not in att or t not in att[(ds, q)]: continue
        v = json.loads((DAB / f'query_{ds}' / f'query{q}' / 'query.json').read_text()); question = v if isinstance(v, str) else v['query']
        answer = (rec / 'answer.txt').read_text(errors='replace') if (rec / 'answer.txt').exists() else ''
        toks = answer_tokens(answer, question)
        co = {i: canon(x) for i, x in o.items()}; cm = {i: canon(x) for i, x in m.items()}
        hit = {i: {x for x in toks if x in s} for i, s in co.items()}
        best = max((len(h) for h in hit.values()), default=0)
        row = {'dataset': ds, 'query': q, 'trial': t, 'passed': bool(att[(ds, q)][t]['passed']), 'tokens': len(toks), 'anchored': best > 0,
               'any_step_differs': any(co[i] != cm.get(i, '') for i in co)}
        if best:
            step = max(i for i, h in hit.items() if len(h) == best)
            lost = sorted(x for x in hit[step] if x not in cm.get(step, ''))
            row.update(step=step, held=best, lost=lost, flagged=bool(lost), step_differs=co[step] != cm.get(step, ''))
        rows.append(row)
    A = [r for r in rows if r['anchored']]
    m_ = lambda xs: sum(xs) / len(xs) if xs else float('nan')
    fl = [r for r in A if r['flagged']]; nf = [r for r in A if not r['flagged']]
    groups = lambda k: len([g for g in (judged.get(f'{k[0]}:{k[1]}') or {}).get('groups') or [] if g])
    agree = [r for r in A if groups((r['dataset'], r['query'])) == 1]
    out = {'attempts_replayed': len(rows), 'anchored': len(A), 'flagged': len(fl), 'wrong_rate_all': 1 - m_([r['passed'] for r in A]),
           'wrong_rate_flagged': 1 - m_([r['passed'] for r in fl]), 'wrong_rate_not_flagged': 1 - m_([r['passed'] for r in nf]),
           'recall_of_wrong': m_([r['flagged'] for r in A if not r['passed']]), 'false_alarm_on_right': m_([r['flagged'] for r in A if r['passed']]),
           'agreeing': {'attempts': len(agree), 'flagged': sum(r['flagged'] for r in agree), 'wrong_rate_flagged': 1 - m_([r['passed'] for r in agree if r['flagged']]),
                        'wrong_rate_not_flagged': 1 - m_([r['passed'] for r in agree if not r['flagged']])},
           'rows': rows}
    md = [f'# Metamorphic test on {name}', '',
          f"{len(rows)} attempts replayed on the original and the rewritten data; the answer step was found for {len(A)}; {len(fl)} flagged "
          f"(values of the answer disappear when the data are rewritten).", '',
          '| Attempts | n | wrong |', '|---|---|---|',
          f"| all with an answer step | {len(A)} | {out['wrong_rate_all']:.3f} |", f"| flagged | {len(fl)} | {out['wrong_rate_flagged']:.3f} |",
          f"| not flagged | {len(nf)} | {out['wrong_rate_not_flagged']:.3f} |",
          f"| flagged, attempts agree | {out['agreeing']['flagged']} | {out['agreeing']['wrong_rate_flagged']:.3f} |",
          f"| not flagged, attempts agree | {len(agree) - out['agreeing']['flagged']} | {out['agreeing']['wrong_rate_not_flagged']:.3f} |", '',
          f"Share of the wrong attempts that are flagged: {out['recall_of_wrong']:.3f}; of the right attempts: {out['false_alarm_on_right']:.3f}.", '',
          '| Flagged attempt | graded | values of the answer that disappear |', '|---|---|---|']
    for r in fl: md.append(f"| {r['dataset']} q{r['query']} trial {r['trial']} | {'right' if r['passed'] else 'WRONG'} | {', '.join(r['lost'][:6])} |")
    (HERE / 'results' / f'metamorph_{name}.json').write_text(json.dumps(out, indent=1))
    (HERE / 'results' / f'metamorph_{name}.md').write_text('\n'.join(md) + '\n')
    print('\n'.join(md))


def main():
    if len(sys.argv) > 1 and sys.argv[1] == 'inner': return inner(*sys.argv[2:5])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('what', choices=['build', 'replay', 'score'])
    ap.add_argument('--attempts', default='runs-derived/probe-silent'); ap.add_argument('--datasets', nargs='*', default=[])
    ap.add_argument('--trials', nargs='*', type=int, default=[1, 2, 3]); ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--name', default='dab'); ap.add_argument('--agreement', default='results/answer_agreement_runs-derived_probe-silent.json')
    a = ap.parse_args()
    if a.what == 'build': build(a.datasets)
    elif a.what == 'replay': replay(a.attempts, a.datasets, a.workers, a.trials)
    else: score(a.attempts, a.name, a.agreement)


if __name__ == '__main__':
    main()
