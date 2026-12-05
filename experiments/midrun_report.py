"""Report for one trial of the mid-run intent-check experiment (spec Sec. 6.2 and 7; frozen before trial 1).

    python experiments/midrun_report.py --trial 1                 # reads <artifacts>/haiku-claude-midrun-<code>-104x3/trial1
                                                                  # (code from --condition-map; the letter when absent)
    python experiments/midrun_report.py --trial 1 --labels L.csv  # adds the primary outcome from the filled labelling sheet
    python experiments/midrun_report.py --dry-run                 # synthetic trial (all five conditions) in a temp dir

Writes results/midrun/trial<N>/ (dry run: results/midrun/dry-run/, or --out):
  summary.md / summary.json   per-condition accuracy, reach, would-warn / delivered, cost, latency, API errors;
                              the same-day comparison table with the November rows (Sec. 6.2); chance reference (7.4);
                              primary and secondary outcomes when labels are given (7.4)
  first_warns.csv             labelling sheet: the first round-1 would-warn of each run, condition hidden behind an id,
                              trajectory cut at the warned step (7.2, 7.3)
  first_warns_key.csv         id -> condition / run (kept away from raters)
  strict_regrade.csv          last line of each answer, regraded by the unchanged validator
  multi_candidate.csv         answers that hedge between candidates or pass only the lenient official grade
"""
from __future__ import annotations
import argparse, csv, json, math, os, random, re, statistics, sys, tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'experiments'))
from stats_methods import wilson, mcnemar_exact          # noqa: E402
from dabcheck.midrun import split as splitmod             # noqa: E402

RES = ROOT / 'results'
CONDS = 'BMGPS'
NAMES = {'B': 'baseline (shadow checker)', 'M': 'method (specific warning)', 'G': 'nudge control (generic warning)',
         'P': 'post-run control (round 2)', 'S': 'sqlverify bridge'}
OLD = ('fdj', 'docetl', 'sqlverify')
# Trace-rule fixes in the November runs, from reading the trajectories (docs/METHOD_ANALYSIS.md Sec. 1 and 5).
OLD_TRACE_FIXES = {'fdj': [], 'docetl': [], 'sqlverify': [('music_brainz_20k', 1), ('music_brainz_20k', 3)]}
DAB_ROOT = Path('/home/minhyeok/dab-reproduction')   # native104.ROOT (validators)
SCRATCH = Path(os.environ.get('DAB_SCRATCH', '/scratch/cse584f26_class_root/cse584f26_class/minhyeok'))
HEDGE = re.compile(r'\b(either|alternatively|or possibly|depending on|another reading|if instead|could also be)\b', re.I)


def tag(c, cmap=None):
    """Output directory name of a condition; with a condition map the directory carries the opaque code."""
    return f'haiku-claude-midrun-{(cmap or {}).get(c, c)}-104x3'


def load_condition_map(path: Path) -> dict:
    """{condition: code} written by midrun104 (condition_map()); {} when absent (old names, dry run)."""
    try: m = json.loads(Path(path).read_text())
    except (OSError, ValueError): return {}
    return {c: str(m[c]) for c in CONDS if isinstance(m, dict) and m.get(c)}
def qname(k): return f'{k[0]} q{k[1]}'


def read_jsonl(p: Path) -> list:
    out = []
    if not p.exists(): return out
    for line in p.read_text(errors='replace').splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        if isinstance(e, dict): out.append(e)
    return out


# ---------------------------------------------------------------- loading

def load_trial(art: Path, trial: int, cmap: dict | None = None) -> dict:
    """{condition: {(dataset, query): {'result', 'checks', 'folder'}}} for every run folder with a result.json."""
    data = {}
    for c in CONDS:
        runs = {}
        for f in sorted((art / tag(c, cmap) / f'trial{trial}' / 'runs').glob('*/query*')):
            if not (f / 'result.json').exists(): continue
            r = json.loads((f / 'result.json').read_text())
            runs[(f.parent.name, int(f.name.replace('query', '')))] = {'result': r, 'checks': read_jsonl(f / 'midrun_checks.jsonl'), 'folder': f}
        data[c] = runs
    return data


PROTOCOL_FIELDS = ('concurrency_per_block', 'parallel_blocks')


def load_protocol(art: Path, trial: int, cmap: dict | None = None) -> dict:
    """Protocol fields per condition from <trial dir>/protocol.json, when present."""
    out = {}
    for c in CONDS:
        try: p = json.loads((art / tag(c, cmap) / f'trial{trial}' / 'protocol.json').read_text())
        except (OSError, ValueError): continue
        got = {k: p[k] for k in PROTOCOL_FIELDS if isinstance(p, dict) and k in p}
        if got: out[c] = got
    return out


def load_old(res: Path = RES) -> dict:
    load = lambda rel: {(r['dataset'], int(r['query'])): r for r in csv.DictReader((res / rel).open())}
    old = {'t1': load('haiku-claude-104x3/trial1/runs.csv'), 't2': load('haiku-claude-104x3/trial2/runs.csv')}
    for m in OLD: old[m] = load(f'haiku-claude-{m}-104x3/trial1/method_runs.csv')
    return old


def load_split(path: Path) -> tuple[dict, str]:
    if path.exists(): return json.loads(path.read_text()), f'`{path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}`'
    return splitmod.build(), 'computed now (docs/midrun_split.json not committed yet)'


# ---------------------------------------------------------------- per-run measures

def passed(run):
    v = run['result'].get('passed') if run else None
    return v if isinstance(v, bool) else None


def first_would_warn(checks):
    """The primary unit (Sec. 7.2): the earliest round-1 would-warn of a run, or None."""
    c = [(int(x.get('step') or 0), i, x) for i, x in enumerate(checks) if x.get('would_warn') and int(x.get('round') or 1) == 1]
    return min(c)[2] if c else None


def reached(c, run):
    r = run['result']
    if c in ('M', 'G'): return int(r.get('delivered_count') or 0) > 0 or any(x.get('delivered') for x in run['checks'])
    if c in ('P', 'S'): return bool(r.get('round2_ran'))
    return False


def last_line(answer: str) -> str:
    lines = [l.strip() for l in (answer or '').splitlines() if l.strip()]
    return lines[-1] if lines else ''


def official_grader(dab_root: Path):
    """grade(ds, q, text) -> {'passed', 'status', 'reason'} with the unchanged validator (codex104/run.py official_grade)."""
    sys.path.insert(0, str(ROOT / 'codex104'))
    from run import official_grade

    def grade(ds, q, text):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'answer.txt'; p.write_text(text + '\n')
            try: return official_grade(dab_root, ds, q, p)
            except Exception as e: return {'passed': None, 'status': 'grader_error', 'reason': f'{type(e).__name__}: {e}'[:300]}
    return grade


# ---------------------------------------------------------------- trajectory for the labelling sheet

def scrub(text: str, hide=()) -> str:
    """Remove anything that could reveal the condition: condition directory names and codes, delivered warnings,
    reminders."""
    text = re.sub(r'midrun-[0-9A-Za-z]{1,8}-104x', 'midrun-X-104x', text)
    for code in hide:
        if code: text = text.replace(code, 'XXXXXXXX')
    text = re.sub(r'<system-reminder>.*?</system-reminder>', '', text, flags=re.S)
    return '\n'.join(l for l in text.splitlines() if 'CHECK (step' not in l)


def _clip(s, n=400):
    s = ' '.join(str(s).split())
    return s if len(s) <= n else s[:n] + ' ...'


def _result_text(content):
    if isinstance(content, str): return content
    return '\n'.join(b.get('text', '') for b in content or [] if isinstance(b, dict))


def trajectory_until(events: list, tool_use_id: str | None, step: int | None, limit: int = 6000, hide=()) -> tuple[str, str]:
    """Agent text, tool calls and tool results up to and including the warned step's result; nothing after it."""
    items, n, target, hit = [], 0, tool_use_id, False
    for e in events:
        if e.get('type') not in ('assistant', 'user'): continue
        m = e.get('message') if isinstance(e.get('message'), dict) else {}
        content = m.get('content')
        if isinstance(content, str): content = [{'type': 'text', 'text': content}]
        for b in content or []:
            if not isinstance(b, dict): continue
            if b.get('type') == 'text' and e['type'] == 'assistant': items.append('agent: ' + _clip(b.get('text', '')))
            elif b.get('type') == 'tool_use':
                n += 1
                if target is None and step is not None and n == step: target = b.get('id')
                inp = b.get('input') or {}
                items.append(f"[step {n}] {b.get('name')}: " + _clip(inp.get('command') or inp.get('content') or json.dumps(inp), 600))
            elif b.get('type') == 'tool_result':
                items.append('result: ' + _clip(_result_text(b.get('content')), 300))
                if target and b.get('tool_use_id') == target: hit = True; break
        if hit: break
    marker = f'[trajectory cut after step {n}]' if hit else '[trajectory cut: warned step not found in events]'
    text = scrub('\n'.join(items), hide)
    if len(text) > limit: text = text[:1000] + '\n... [middle steps omitted] ...\n' + text[-(limit - 1000):]
    return text + '\n' + marker, marker


def card_field(folder: Path, field: str) -> str:
    try: card = json.loads((folder / 'card.json').read_text())
    except (OSError, ValueError): return '(no card)'
    v = {'value': card.get(field)}
    forks = [f for f in card.get('forks') or [] if isinstance(f, dict) and f.get('field') == field]
    if forks: v['forks'] = forks
    return _clip(json.dumps(v), 800)


def labelling_sheet(data: dict, trial: int, cmap: dict | None = None) -> tuple[list, list]:
    hide = [v for v in (cmap or {}).values() if len(v) > 1]   # opaque codes; single letters are covered by the regex
    rows = []
    for c in CONDS:
        for k, run in sorted(data[c].items()):
            w = first_would_warn(run['checks'])
            if not w: continue
            op = w.get('op') or {}
            events = read_jsonl(run['folder'] / 'events.jsonl')
            traj, marker = trajectory_until(events, w.get('tool_use_id'), w.get('step'), hide=hide)
            rows.append(({'dataset': k[0], 'query': k[1], 'step': w.get('step'), 'tool_name': w.get('tool_name'),
                          'field': w.get('field') or op.get('field'), 'op_kind': op.get('kind'),
                          'used': w.get('used'), 'preferred': w.get('preferred'), 'checker_source': w.get('source'),
                          'checker_reason': scrub(str(w.get('reason') or ''), hide),
                          'card_field': card_field(run['folder'], w.get('field') or op.get('field') or ''),
                          'step_snippet': scrub(str(op.get('snippet') or ''), hide), 'trajectory': traj, 'cut_marker': marker,
                          'label': '', 'card_label': '', 'rater': '', 'notes': ''},
                         {'condition': c, 'trial': trial, 'dataset': k[0], 'query': k[1], 'tool_use_id': w.get('tool_use_id')}))
    order = list(range(len(rows)))
    random.Random(f'midrun-first-warns-trial{trial}').shuffle(order)
    sheet, key = [], []
    for i, j in enumerate(order, 1):
        rid = f'T{trial}-W{i:03d}'
        sheet.append({'id': rid, **rows[j][0]}); key.append({'id': rid, **rows[j][1]})
    return sheet, key


# ---------------------------------------------------------------- statistics

def chance_reference(rates: dict) -> float:
    """Expected number of questions with M right and B, G both wrong if all three are independent draws at the
    five-run pass rate p: sum p (1 - p)^2."""
    return sum(p * (1 - p) ** 2 for p in rates.values())


def permutation_p(units, a='M', b='G') -> float:
    """One-sided exact permutation p-value for 'a ends correct more often than b'. Statistic: correct units labelled a.
    Labels are permuted within question, so per question the a-count is hypergeometric; convolved over questions."""
    by_q = {}
    for q, c, ok in units:
        if c in (a, b): by_q.setdefault(q, []).append((c, bool(ok)))
    dist, obs = {0: 1.0}, 0
    for us in by_q.values():
        n, na, k = len(us), sum(c == a for c, _ in us), sum(ok for _, ok in us)
        obs += sum(ok for c, ok in us if c == a)
        h = {x: math.comb(k, x) * math.comb(n - k, na - x) / math.comb(n, na) for x in range(max(0, na - (n - k)), min(k, na) + 1)}
        new = {}
        for s, p in dist.items():
            for x, px in h.items(): new[s + x] = new.get(s + x, 0) + p * px
        dist = new
    return min(1.0, sum(p for s, p in dist.items() if s >= obs - 1e-12))


def contrast(data, a, b, keys=None):
    ks = [k for k in (keys or data[a]) if k in data[a] and k in data[b] and passed(data[a][k]) is not None and passed(data[b][k]) is not None]
    x = sum(1 for k in ks if passed(data[a][k]) and not passed(data[b][k]))
    y = sum(1 for k in ks if passed(data[b][k]) and not passed(data[a][k]))
    return {'n': len(ks), 'only_a': x, 'only_b': y, 'mcnemar_p': mcnemar_exact(x, y)}


def cond_summary(c, runs, split):
    res = [r['result'] for r in runs.values()]
    num = lambda f: [float(r.get(f) or 0) for r in res]
    ok = [k for k, r in runs.items() if passed(r)]
    scored = [k for k, r in runs.items() if passed(r) is not None]
    ww = [x for r in runs.values() for x in r['checks'] if x.get('would_warn')]
    errs = Counter(str(x.get('error')) for r in runs.values() for x in r['checks'] if x.get('error'))
    lo, hi = wilson(len(ok), len(scored)) if scored else (float('nan'), float('nan'))
    lat = num('checker_latency_s')
    return {'runs': len(runs), 'scored': len(scored), 'correct': len(ok), 'ci95': [lo, hi],
            'correct_heldout': sum(1 for k in ok if k[0] in split['heldout']), 'correct_dev': sum(1 for k in ok if k[0] in split['dev']),
            'reach': sum(1 for r in runs.values() if reached(c, r)) if c != 'B' else None,
            'runs_with_first_would_warn': sum(1 for r in runs.values() if first_would_warn(r['checks'])),
            'would_warn_round1': sum(1 for x in ww if int(x.get('round') or 1) == 1), 'would_warn_round2': sum(1 for x in ww if int(x.get('round') or 1) == 2),
            'would_warn_count': int(sum(num('would_warn_count'))), 'delivered_count': int(sum(num('delivered_count'))),
            'round2_ran': sum(1 for r in res if r.get('round2_ran')),
            'checker_cost_usd': sum(num('checker_cost_usd')), 'agent_cost_usd': sum(num('estimated_cost_usd')),
            'checker_latency_s_total': sum(lat), 'checker_latency_s_median': statistics.median(lat) if lat else 0.0,
            'agent_duration_s_median': statistics.median(num('duration_s')) if res else 0.0,
            'agent_api_errors': int(sum(num('api_errors'))), 'checker_errors': dict(errs),
            'status': dict(Counter(str(r.get('status')) for r in res))}


# ---------------------------------------------------------------- tables

def old_rows(old, cost_files: Path = RES):
    ok = {n: {k: r['passed'] == 'True' for k, r in t.items()} for n, t in old.items()}
    always = sorted(k for k in old['t1'] if all(ok[n].get(k) for n in ('t1', 't2', *OLD)))
    cost = {}
    for m in ('fdj', 'docetl'):
        p = cost_files / 'method-prep' / m / 'summary.json'
        cost[m] = json.loads(p.read_text()).get('cost_usd') if p.exists() else None
    p = cost_files / 'haiku-claude-sqlverify-104x3/trial1/verifier_cost.json'
    cost['sqlverify'] = json.loads(p.read_text()).get('verifier_cost_usd_estimate') if p.exists() else None
    rows = []
    for m in OLD:
        t = old[m]
        acted = {k for k, r in t.items() if (r.get('round2_ran') == 'True' if m == 'sqlverify' else r.get('method_inputs_staged') == 'True')}
        un = set(t) - acted
        cnt = lambda ks, n: sum(1 for k in ks if ok[n].get(k))
        sdc = (f'touched {len(acted)}: {cnt(acted, m)} right vs baseline {cnt(acted, "t1")} / {cnt(acted, "t2")}; '
               f'untouched {len(un)}: {cnt(un, m)} vs {cnt(un, "t1")} / {cnt(un, "t2")}')
        if m == 'sqlverify':
            cand = [k for k in acted if t[k].get('round1_passed') == 'False' and ok[m][k]]
        else:
            cand = [k for k in acted if ok[m][k] and not ok['t1'][k] and not ok['t2'][k]]
        fx = OLD_TRACE_FIXES[m]
        rows.append({'row': m, 'contrast': sdc, 'reach': f'{len(acted)} ({"round 2 ran" if m == "sqlverify" else "outputs staged"})',
                     'fixes_trace': f'{len(fx)}' + (' (' + ', '.join(map(qname, fx)) + ')' if fx else '') + f' of {len(cand)} candidates',
                     'fixes_strict': 'n/a', 'harm': 'n/a (the 46-question set is defined from these runs)',
                     'cost': f'${cost[m]:.2f}' if cost[m] is not None else 'n/a'})
    return rows, always


def new_rows(data, always):
    rows = []
    for c in CONDS:
        runs = data[c]
        if c == 'B': sdc = 'same-day reference'
        else:
            parts = [(c, 'B')] + ([('M', 'G'), ('M', 'P')] if c == 'M' else [])
            sdc = '; '.join(f'vs {b}: {x["only_a"]} / {x["only_b"]} (only {c} / only {b} right, n={x["n"]}), McNemar p = {x["mcnemar_p"]:.2f}'
                            for a, b in parts for x in [contrast(data, a, b)])
        cand = [k for k, r in runs.items() if c != 'B' and reached(c, r) and passed(r) and k in data['B'] and passed(data['B'][k]) is False]
        if c == 'M':
            si = [k for k, r in runs.items() if passed(r) and passed(data['B'].get(k)) is False and passed(data['G'].get(k)) is False]
            strict = f'(i) {len(si)} right where B and G wrong; (ii)-(iii) pending trace review'
        else: strict = 'n/a'
        present = [k for k in always if k in runs and passed(runs[k]) is not None]
        harm = f'{sum(1 for k in present if not passed(runs[k]))} of {len(present)}' if present else 'n/a'
        rows.append({'row': c, 'contrast': sdc, 'reach': 'n/a (shadow)' if c == 'B' else str(sum(1 for r in runs.values() if reached(c, r))),
                     'fixes_trace': 'n/a' if c == 'B' else f'pending trace review; {len(cand)} candidates (wrong in B, right here, reached)',
                     'fixes_strict': strict, 'harm': harm, 'cost': f'${sum(float(r["result"].get("checker_cost_usd") or 0) for r in runs.values()):.2f} (checker)'})
    return rows


def primary(data, key_rows, labels_path: Path, grades, split):
    lab = {r['id']: r for r in csv.DictReader(labels_path.open())}
    units = {'all': [], 'heldout': []}
    for k in key_rows:
        l = lab.get(k['id'])
        if not l or l.get('label', '').strip().lower() != 'true mismatch' or l.get('card_label', '').strip().lower() not in ('correct', 'card correct'): continue
        q = (k['dataset'], int(k['query']))
        run = data[k['condition']].get(q)
        g = grades.get((k['condition'], q), {})
        ok = bool(passed(run)) and g.get('strict_passed') is True
        units['all'].append((q, k['condition'], ok))
        if q[0] in split['heldout']: units['heldout'].append((q, k['condition'], ok))
    out = {}
    for scope, us in units.items():
        for a, b in (('M', 'G'), ('M', 'P'), ('M', 'B')):
            sa = [ok for _, c, ok in us if c == a]; sb = [ok for _, c, ok in us if c == b]
            out[f'{scope}:{a}_vs_{b}'] = {'n_a': len(sa), 'correct_a': sum(sa), 'n_b': len(sb), 'correct_b': sum(sb),
                                         'share_diff': (sum(sa) / len(sa) - sum(sb) / len(sb)) if sa and sb else None,
                                         'p_one_sided': permutation_p(us, a, b)}
    return out


# ---------------------------------------------------------------- report

def write_csv(path: Path, rows: list, fields=None):
    fields = fields or (list(rows[0]) if rows else ['id'])
    with path.open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader(); w.writerows(rows)


def report(data: dict, trial: int, out: Path, grade, split: dict, split_src: str, old: dict, labels: Path | None = None, note: str = '',
           cmap: dict | None = None, protocol: dict | None = None):
    out.mkdir(parents=True, exist_ok=True)
    # strict re-grade and multi-candidate flags
    regrade, flags, grades = [], [], {}
    for c in CONDS:
        for k, run in sorted(data[c].items()):
            ans = str(run['result'].get('answer') or '')
            ll = last_line(ans)
            g = grade(k[0], k[1], ll) if ll else {'passed': False, 'status': 'empty', 'reason': 'empty answer'}
            sp = g.get('passed') if g.get('status') == 'scored' else None
            grades[(c, k)] = {'strict_passed': sp}
            regrade.append({'condition': c, 'dataset': k[0], 'query': k[1], 'official_passed': passed(run), 'strict_passed': sp,
                            'strict_status': g.get('status'), 'last_line': ll[:300], 'reason': str(g.get('reason') or '')[:300]})
            why = []
            if passed(run) and sp is False: why.append('official pass, strict fail')
            tail = '\n'.join(ans.splitlines()[-15:])
            if HEDGE.search(tail): why.append('hedge words: ' + ', '.join(sorted({m.lower() for m in HEDGE.findall(tail)})))
            flags.append({'condition': c, 'dataset': k[0], 'query': k[1], 'official_passed': passed(run), 'strict_passed': sp,
                          'flag': '; '.join(why), 'last_line': ll[:300]})
    write_csv(out / 'strict_regrade.csv', regrade, ['condition', 'dataset', 'query', 'official_passed', 'strict_passed', 'strict_status', 'last_line', 'reason'])
    write_csv(out / 'multi_candidate.csv', flags, ['condition', 'dataset', 'query', 'official_passed', 'strict_passed', 'flag', 'last_line'])
    sheet, key = labelling_sheet(data, trial, cmap)
    sheet_fields = ['id', 'dataset', 'query', 'step', 'tool_name', 'field', 'op_kind', 'used', 'preferred', 'checker_source', 'checker_reason',
                    'card_field', 'step_snippet', 'trajectory', 'cut_marker', 'label', 'card_label', 'rater', 'notes']
    write_csv(out / 'first_warns.csv', sheet, sheet_fields)
    write_csv(out / 'first_warns_key.csv', key, ['id', 'condition', 'trial', 'dataset', 'query', 'tool_use_id'])

    summ = {c: cond_summary(c, data[c], split) for c in CONDS}
    for c in CONDS:
        summ[c]['strict_correct'] = sum(1 for (cc, _), g in grades.items() if cc == c and g['strict_passed'])
        summ[c]['multi_candidate_flags'] = sum(1 for f in flags if f['condition'] == c and f['flag'])
        summ[c]['vs_B'] = contrast(data, c, 'B') if c != 'B' else None
    hist = {k: 0 for k in old['t1']}
    for n in ('t1', 't2', *OLD):
        for k, r in old[n].items(): hist[k] += r['passed'] == 'True'
    rates = {k: v / 5 for k, v in hist.items()}
    chance = {'all': chance_reference(rates), 'heldout': chance_reference({k: p for k, p in rates.items() if k[0] in split['heldout']})}
    ks = set(data['M']) & set(data['B']) & set(data['G'])
    obs = [k for k in ks if passed(data['M'][k]) and passed(data['B'][k]) is False and passed(data['G'][k]) is False]
    orows, always = old_rows(old)
    nrows = new_rows(data, always)
    prim = primary(data, key, labels, grades, split) if labels else None

    md = [f'# Mid-run intent checks: trial {trial} report', '', note,
          f'Generated by `experiments/midrun_report.py`. Split: {split_src} (seed {split["seed"]}; held-out: {", ".join(split["heldout"])}).', '',
          '## 1. Per condition', '',
          '| Condition | Runs | Correct (official) | Wilson 95% CI | Strict re-grade | Held-out / dev correct | vs B: only C / only B right, McNemar p | Reach | Runs with a round-1 would-warn | Would-warn (r1 / r2) | Delivered | Round 2 ran | Checker cost | Checker latency (total s / median s) | Agent cost | Agent API errors | Checker errors | Multi-candidate flags |',
          '|' + '---|' * 18]
    for c in CONDS:
        s = summ[c]; v = s['vs_B']
        vb = '-' if not v else '%d / %d, p = %.2f' % (v['only_a'], v['only_b'], v['mcnemar_p'])
        md.append(f"| {c} | {s['runs']} | {s['correct']} / {s['scored']} | {s['ci95'][0]:.1%}-{s['ci95'][1]:.1%} | {s['strict_correct']} | "
                  f"{s['correct_heldout']} / {s['correct_dev']} | {vb} | "
                  f"{'n/a' if s['reach'] is None else s['reach']} | {s['runs_with_first_would_warn']} | {s['would_warn_round1']} / {s['would_warn_round2']} | "
                  f"{s['delivered_count']} | {s['round2_ran']} | ${s['checker_cost_usd']:.2f} | {s['checker_latency_s_total']:.0f} / {s['checker_latency_s_median']:.1f} | "
                  f"${s['agent_cost_usd']:.2f} | {s['agent_api_errors']} | {sum(s['checker_errors'].values()) or 0} | {s['multi_candidate_flags']} |")
    md += ['', 'Reach: M and G, runs with >= 1 delivered warning (triggered by the agent\'s own steps); P and S, runs where round 2 ran.',
           'Checker errors by kind: ' + '; '.join(f"{c}: {json.dumps(summ[c]['checker_errors'])}" for c in CONDS), '',
           '## 2. Same-day contrasts with the earlier conditions (spec Sec. 6.2)', '',
           'Absolute correct counts from different dates are not compared. Old rows: method-touched vs untouched questions in the',
           'November 5 run against baseline trials 1-2 (Nov 3-4) on the same questions. New rows: against B on the same day.',
           f'Harm: right -> wrong on the {len(always)} questions right in all five November runs.', '',
           '| Row | Same-day contrast | Reach | Fixes, trace rule | Fixes, strict rule | Harm | Method cost |', '|---|---|---|---|---|---|---|']
    md += [f"| {r['row']} | {r['contrast']} | {r['reach']} | {r['fixes_trace']} | {r['fixes_strict']} | {r['harm']} | {r['cost']} |" for r in orows + nrows]
    md += ['', 'Old trace-rule fixes come from the trajectory reading in docs/METHOD_ANALYSIS.md (Sec. 1, 5); candidates are touched',
           'questions right in the condition and wrong in its same-day reference (sqlverify: round 1; fdj, docetl: both baseline trials).', '',
           '## 3. Chance reference (spec Sec. 7.4)', '',
           'Expected number of questions where M is right and B and G are both wrong if the three runs were independent draws',
           'at each question\'s five-run November pass rate p (sum of p (1 - p)^2):', '',
           f"- all 104 questions: {chance['all']:.2f}; held-out datasets: {chance['heldout']:.2f}",
           f"- observed in this trial: {len(obs)}" + (f" ({', '.join(map(qname, sorted(obs)))})" if obs else ''), '',
           '## 4. Primary and secondary outcomes (spec Sec. 7.4)', '']
    if prim:
        md += ['Units: first round-1 would-warns labelled `true mismatch` with a correct card; correct = official grade and strict',
               're-grade both pass. One-sided exact permutation test, labels permuted within question.', '',
               '| Scope: comparison | n (a) | correct (a) | n (b) | correct (b) | share difference | p (one-sided) |', '|---|---|---|---|---|---|---|']
        md += [f"| {k} | {v['n_a']} | {v['correct_a']} | {v['n_b']} | {v['correct_b']} | {'n/a' if v['share_diff'] is None else '%+.2f' % v['share_diff']} | {v['p_one_sided']:.3f} |" for k, v in prim.items()]
        md += ['', 'Primary: `heldout:M_vs_G` (trials 1-3 pooled in the final analysis; this table is one trial).']
    else:
        md += [f'Pending labels: fill `first_warns.csv` ({len(sheet)} first would-warns) and rerun with `--labels`.']
    md += ['', '## 5. Files', '', '- `first_warns.csv`: labelling sheet (condition hidden); `first_warns_key.csv`: id -> condition (do not give to raters)',
           '- `strict_regrade.csv`: last answer line regraded by the unchanged validator', '- `multi_candidate.csv`: hedged answers and official-pass / strict-fail answers', '']
    (out / 'summary.md').write_text('\n'.join(md) + '\n')
    js = {'trial': trial, 'split': {k: split[k] for k in ('seed', 'dev', 'heldout')}, 'conditions': summ,
          'comparison_table': orows + nrows, 'always_right_46': [qname(k) for k in always],
          'chance_reference': {**chance, 'observed': [qname(k) for k in sorted(obs)]}, 'first_would_warns': len(sheet), 'outcomes': prim,
          'condition_dirs': {c: tag(c, cmap) for c in CONDS}}
    proto = protocol or {}
    for k in PROTOCOL_FIELDS:
        vals = {c: p[k] for c, p in proto.items() if k in p}
        if vals: js[k] = next(iter(vals.values())) if len(set(map(str, vals.values()))) == 1 else vals
    (out / 'summary.json').write_text(json.dumps(js, indent=1, default=str) + '\n')
    return js


# ---------------------------------------------------------------- dry run

def synthetic_trial(art: Path, trial: int, old: dict, cmap: dict | None = None) -> dict:
    """A small synthetic trial for all five conditions, built from six real question keys (2 always right, 2 never
    right, 2 mixed in November). Answers end in '42' when right; one hedged answer passes officially but not strictly."""
    hist = {k: sum(old[n][k]['passed'] == 'True' for n in ('t1', 't2', *OLD)) for k in old['t1']}
    keys = sorted(k for k in hist if hist[k] == 5)[:2] + sorted(k for k in hist if hist[k] == 0)[:2] + sorted(k for k in hist if 0 < hist[k] < 5)[:2]
    expected = {k: '42' for k in keys}
    for c in CONDS:
        (art / tag(c, cmap) / f'trial{trial}').mkdir(parents=True, exist_ok=True)
        (art / tag(c, cmap) / f'trial{trial}' / 'protocol.json').write_text(json.dumps({'concurrency_per_block': 6, 'parallel_blocks': 4}))
        for i, (ds, q) in enumerate(keys):
            f = art / tag(c, cmap) / f'trial{trial}' / 'runs' / ds / f'query{q}'; f.mkdir(parents=True)
            rng = random.Random(f'{c}{ds}{q}')
            ok = (i < 2) or (c == 'M' and i in (2, 4)) or (c != 'M' and rng.random() < 0.3)
            warn = i % 2 == 0
            answer = 'Counted the rows.\n42' if ok else 'Counted the rows.\n17'
            if c == 'G' and i == 0: answer = 'Either 42 or 40, depending on the date column.\n42 or 40'
            card = {'event_date_field': 'order_date', 'forks': [{'field': 'event_date_field', 'options': [
                    {'reading': 'ordered', 'columns': ['order_date']}, {'reading': 'shipped', 'columns': ['ship_date']}],
                    'preferred': 'ordered', 'reason': 'the question asks about orders placed'}]}
            (f / 'card.json').write_text(json.dumps(card))
            sql = (f"duckdb /work/{tag(c, cmap)}/db \"SELECT count(*) FROM orders WHERE ship_date >= '2020-01-01'\""
                   + (f' # cache {cmap[c]}' if cmap else ''))
            ev = [{'type': 'system', 'subtype': 'init', 'cwd': str(f)},
                  {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'Look at the tables first.'},
                                                                {'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {'command': 'ls'}}]}},
                  {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': 'db'}]}},
                  {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': 't2', 'name': 'Bash', 'input': {'command': sql}}]}},
                  {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't2', 'content': '17'}]}}]
            delivered = warn and c in ('M', 'G')
            if delivered:
                ev.append({'type': 'user', 'message': {'content': [{'type': 'text', 'text': '<system-reminder>CHECK (step 2): synthetic warning</system-reminder>'}]}})
            ev += [{'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'AFTER_THE_STEP'},
                                                                 {'type': 'tool_use', 'id': 't3', 'name': 'Bash', 'input': {'command': 'echo AFTER_THE_STEP'}}]}},
                   {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't3', 'content': 'AFTER_THE_STEP'}]}}]
            (f / 'events.jsonl').write_text('\n'.join(json.dumps(e) for e in ev) + '\n')
            op = {'kind': 'sql', 'field': 'event_date_field', 'columns': ['ship_date'], 'literals': ['2020-01-01'], 'snippet': sql}
            checks = [{'step': 1, 'tool_use_id': 't1', 'tool_name': 'Bash', 'condition': c, 'round': 1, 'op': None, 'field': None,
                       'verdict': 'no_ops', 'would_warn': False, 'delivered': False, 'cost_usd': 0.0, 'latency_s': 0.1, 'error': None},
                      {'step': 2, 'tool_use_id': 't2', 'tool_name': 'Bash', 'condition': c, 'round': 1, 'op': op, 'field': 'event_date_field',
                       'verdict': 'mismatch' if warn else 'consistent', 'source': 'rule', 'used': 'ship_date', 'preferred': 'order_date',
                       'reason': 'the question asks about orders placed', 'cost_usd': 0.002, 'latency_s': 1.5, 'error': None,
                       'would_warn': warn, 'delivered': delivered}]
            if c == 'P' and warn:
                checks.append({**checks[1], 'step': 1, 'round': 2, 'delivered': False})
            (f / 'midrun_checks.jsonl').write_text('\n'.join(json.dumps(x) for x in checks) + '\n')
            r = {'model': 'claude-haiku-5-5', 'dataset': ds, 'query': q, 'trial': trial, 'condition': c, 'midrun_variant': 'simple',
                 'status': 'completed', 'grading_status': 'scored', 'passed': ok, 'answer': answer, 'duration_s': 120.0 + i,
                 'api_errors': 0, 'estimated_cost_usd': 0.03, 'would_warn_count': int(warn), 'delivered_count': int(delivered),
                 'checker_cost_usd': 0.004, 'checker_latency_s': 1.6, 'round2_ran': c in ('P', 'S') and warn}
            (f / 'result.json').write_text(json.dumps(r))
    return expected


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--trial', type=int, default=1)
    ap.add_argument('--dry-run', action='store_true', help='build a synthetic trial in a temp dir and report on it')
    ap.add_argument('--artifacts', default=str(SCRATCH / 'dab-artifacts'), help='parent of haiku-claude-midrun-<C>-104x3/')
    ap.add_argument('--dab-root', default=str(DAB_ROOT), help='DAB checkout with the unchanged validators')
    ap.add_argument('--condition-map', default=str(SCRATCH / 'dab-midrun' / 'condition-map.json'),
                    help='{condition: code} from midrun104; old haiku-claude-midrun-<C> names when absent (and in --dry-run)')
    ap.add_argument('--split', default=str(ROOT / 'docs' / 'midrun_split.json'))
    ap.add_argument('--labels', help='filled first_warns.csv (columns id, label, card_label)')
    ap.add_argument('--out', help='output directory (default results/midrun/trial<N>, or results/midrun/dry-run)')
    a = ap.parse_args(argv)
    old = load_old()
    split, src = load_split(Path(a.split))
    labels = Path(a.labels) if a.labels else None
    if a.dry_run:
        out = Path(a.out) if a.out else RES / 'midrun' / 'dry-run'
        with tempfile.TemporaryDirectory() as d:
            expected = synthetic_trial(Path(d), a.trial, old)
            grade = lambda ds, q, text: {'passed': text.strip() == expected[(ds, q)], 'status': 'scored', 'reason': 'synthetic'}
            js = report(load_trial(Path(d), a.trial), a.trial, out, grade, split, src, old, labels,
                        note='**Dry run on synthetic results** (six question keys x five conditions); the numbers below test the pipeline only.',
                        protocol=load_protocol(Path(d), a.trial))
    else:
        out = Path(a.out) if a.out else RES / 'midrun' / f'trial{a.trial}'
        cmap = load_condition_map(Path(a.condition_map))
        data = load_trial(Path(a.artifacts), a.trial, cmap)
        if not any(data.values()): raise SystemExit(f'no runs under {a.artifacts} for trial {a.trial} (dirs: {[tag(c, cmap) for c in CONDS]})')
        js = report(data, a.trial, out, official_grader(Path(a.dab_root)), split, src, old, labels,
                    cmap=cmap, protocol=load_protocol(Path(a.artifacts), a.trial, cmap))
    print(f"wrote {out}: " + ', '.join(f"{c} {s['correct']}/{s['scored']}" for c, s in js['conditions'].items()) + f"; {js['first_would_warns']} first would-warns")


if __name__ == '__main__':
    main()
