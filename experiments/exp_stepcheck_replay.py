"""Offline replay of Card -> Check -> Warn over finished trajectories (no agent is run).

    python experiments/exp_stepcheck_replay.py --pilot RUNS_DIR [--name NAME] [--llm-check] [--budget 1.0]
    python experiments/exp_stepcheck_replay.py --events LABEL=TRIAL_DIR [LABEL=TRIAL_DIR ...] [...]

  --pilot   a directory of DAB tool-call runs: <dataset>/query<N>/trial_<k>.json (question, tool_calls, validation)
  --events  trial directories of the 104-question harness: <TRIAL_DIR>/runs/<dataset>/query<N>/{events.jsonl,result.json}
  --digest  a directory of failure-review digests (export_digest.py): <dataset>__query<N>.json with runs T0, T1, H1, H2;
            --review DIR adds the review's labels (results/failure-review/*.json: primary category, first divergence)

For every question an intent card is written once (one LLM call, from the question and the database description
the agent is given) and kept in --cards; a card file that already exists is reused, so reference cards written by
hand can be dropped in. Every run is then replayed through the monitor: which warnings would have been sent, at
which step, in runs graded wrong and in runs graded right. Warnings are counted by kind: conflict (a step departs
from the card), fork (a step commits to one reading where the card lists another) and absent (the run is about to
answer without something the card requires). --llm-check adds the LLM tier of the checker.
Without an API key only existing cards are used and questions without a card are skipped.
"""
import argparse, json, os, sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from common import DAB, save
os.environ.setdefault('DABCHECK_MODEL', 'claude-haiku-5-5'); os.environ.setdefault('DABCHECK_CHEAP_MODEL', 'claude-haiku-5-5')
from dabcheck.stepcheck import load_card, load_steps, make_card, normalize_card, render_card, replay, save_card, steps_from_digest

KINDS = ('defect', 'fork', 'conflict', 'absent')


def question_and_context(ds: str, q: int, fallback: str = ''):
    d = DAB / f'query_{ds}'
    try:
        v = json.loads((d / f'query{q}' / 'query.json').read_text()); question = v if isinstance(v, str) else v['query']
    except (OSError, ValueError, KeyError): question = fallback
    context = '\n\n'.join(p.read_text().strip() for p in (d / 'db_description.txt', d / 'db_description_withhint.txt') if p.exists())
    return question.strip(), context


def pilot_runs(root: Path):
    for f in sorted(root.glob('*/query*/trial_*.json')):
        d = json.loads(f.read_text())
        v = d.get('validation') or {}
        yield {'dataset': d['dataset'], 'query': int(d['query_id']), 'run': f'trial{d.get("trial")}', 'path': f,
               'passed': v.get('is_valid') if isinstance(v.get('is_valid'), bool) else None, 'question': d.get('question', '')}


def event_runs(label: str, trial: Path):
    for f in sorted((trial / 'runs').glob('*/query*/events.jsonl')):
        try: passed = json.loads((f.parent / 'result.json').read_text()).get('passed')
        except (OSError, ValueError): passed = None
        yield {'dataset': f.parent.parent.name, 'query': int(f.parent.name[5:]), 'run': label, 'path': f,
               'passed': passed if isinstance(passed, bool) else None, 'question': ''}


def digest_runs(root: Path):
    for f in sorted(root.glob('*__query*.json')):
        d = json.loads(f.read_text())
        if not isinstance(d, dict) or 'runs' not in d: continue
        for label, run in d['runs'].items():
            if not isinstance(run, dict) or run.get('status') != 'completed': continue          # unscored runs are left out
            yield {'dataset': d['dataset'], 'query': int(str(d['query'])[5:]), 'run': label, 'path': f, 'digest': run,
                   'passed': run.get('passed') if isinstance(run.get('passed'), bool) else None, 'question': str(d.get('question', ''))}


def steps_of(r):
    return steps_from_digest(r['digest']) if 'digest' in r else load_steps(r['path'])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--pilot', type=Path); ap.add_argument('--events', nargs='*', default=[])
    ap.add_argument('--digest', type=Path); ap.add_argument('--review', type=Path)
    ap.add_argument('--name', default='stepcheck_replay'); ap.add_argument('--cards', type=Path, default=None)
    ap.add_argument('--llm-check', action='store_true', help='also run the LLM tier of the checker on each step with operations')
    ap.add_argument('--resolve', action='store_true', help='also replay with the date forks resolved against the DAB data (mode "resolved", no LLM)')
    ap.add_argument('--probes', action='store_true', help='also replay with counterfactual probes on each SQL step (mode "probes", no LLM; implies --resolve)')
    ap.add_argument('--no-api', action='store_true', help='never call the API: use card files that exist, skip questions without one')
    ap.add_argument('--max-llm-calls', type=int, default=6, help='LLM-tier calls per run')
    ap.add_argument('--budget', type=float, default=1.0, help='USD cap for all LLM calls of this script')
    ap.add_argument('--only', nargs='*', default=[], help='restrict to datasets (or dataset:query)')
    ap.add_argument('--workers', type=int, default=8, help='parallel LLM calls')
    ap.add_argument('--label-prefix', default='baseline', help='first component of run_id for the runs given here')
    ap.add_argument('--labels', type=Path, help='JSONL of failure labels for wrong runs: run_id ".../<dataset>/query<N>/trial_<k>", primary_category, root_cause_step')
    args = ap.parse_args()

    runs = list(pilot_runs(args.pilot)) if args.pilot else []
    for spec in args.events:
        label, _, path = spec.partition('='); runs += list(event_runs(label, Path(path)))
    if args.digest: runs += list(digest_runs(args.digest))
    if args.only: runs = [r for r in runs if r['dataset'] in args.only or f"{r['dataset']}:{r['query']}" in args.only]
    if not runs: raise SystemExit('no runs found: give --pilot DIR, --events LABEL=TRIAL_DIR or --digest DIR')
    cards_dir = args.cards or Path(__file__).resolve().parent / 'results' / f'{args.name}_cards'
    llm = None
    if not args.no_api:
        try:
            from dabcheck.llm import LLM
            llm = LLM(allowed_models={'claude-haiku-5-5'}, budget_usd=args.budget)
        except RuntimeError: llm = None

    cards, skipped, todo = {}, [], []
    for ds, q in sorted({(r['dataset'], r['query']) for r in runs}):
        path = cards_dir / f'{ds}_q{q}.json'
        if path.exists(): cards[(ds, q)] = load_card(path); continue
        fallback = next(r['question'] for r in runs if (r['dataset'], r['query']) == (ds, q))
        question, context = question_and_context(ds, q, fallback)
        if llm is None and args.probes: cards[(ds, q)] = normalize_card({}, question); skipped.append(f'{ds} q{q}')    # defect probes need no card
        elif llm is None or not question: skipped.append(f'{ds} q{q}')
        else: todo.append(((ds, q), path, question, context))
    with ThreadPoolExecutor(args.workers) as pool:
        for (key, path, _, _), card in zip(todo, pool.map(lambda t: make_card(llm, t[2], t[3]), todo)):
            cards[key] = card; save_card(card, path)
    card_cost = llm.usage.cost_usd if llm else 0.0
    use_llm = args.llm_check and llm is not None
    resolutions, engines = {}, {}
    if args.probes: args.resolve = True
    if args.resolve:
        from dabcheck.dabdata import DABDataset
        from dabcheck.stepcheck.resolve import resolve_forks
        dss = {}
        for (ds, q), card in sorted(cards.items()):
            try: resolutions[(ds, q)] = resolve_forks(card, dss.setdefault(ds, DABDataset(DAB, ds)))
            except Exception as e: resolutions[(ds, q)] = {'status': f'failed: {type(e).__name__}: {e}'[:200]}
        if args.probes:
            from dabcheck.stepcheck.probe import ProbeEngine
            for ds in sorted({r['dataset'] for r in runs}):
                try: engines[ds] = ProbeEngine(dss.setdefault(ds, DABDataset(DAB, ds)))
                except Exception as e: print(f'no probes for {ds}: {type(e).__name__}: {e}'[:160])

    def one(r):
        card = cards.get((r['dataset'], r['query']))
        if card is None: return None
        steps = steps_of(r)
        row = {k: r[k] for k in ('dataset', 'query', 'run', 'passed')}
        row['rules'] = replay(steps, card, fork_notices=True)
        if args.resolve: row['resolved'] = replay(steps, dict(card, resolution=resolutions[(r['dataset'], r['query'])]), fork_notices=True)
        if args.probes: row['probes'] = replay(steps, dict(card, resolution=resolutions[(r['dataset'], r['query'])]), fork_notices=True,
                                               probes=engines.get(r['dataset']))
        return row
    import sys, time
    t0 = time.time(); done = [0]

    def timed(r):
        row = one(r); done[0] += 1
        if done[0] % 20 == 0: print(f'{done[0]}/{len(runs)} runs replayed, {time.time() - t0:.0f}s ({r["dataset"]})', file=sys.stderr, flush=True)
        return row
    # code-only modes run in this thread: probes keep database connections, and sqlite connections belong to their thread
    pairs = [(r, timed(r)) for r in runs]
    if use_llm:                                                              # the LLM tier is the only part worth running in parallel
        def judged(pair):
            r, row = pair
            if row is not None: row['rules+llm'] = replay(steps_of(r), cards[(r['dataset'], r['query'])], llm, fork_notices=True, max_llm_calls=args.max_llm_calls)
        with ThreadPoolExecutor(args.workers) as pool: list(pool.map(judged, pairs))
    rows = [row for _, row in pairs if row is not None]

    labels = {}
    if args.labels:
        for line in args.labels.read_text().splitlines():
            try: l = json.loads(line); parts = l['run_id'].split('/')
            except (ValueError, KeyError): continue
            if len(parts) >= 4 and parts[0] == args.label_prefix: labels[(parts[1], int(parts[2][5:]), parts[3].replace('_', ''))] = l
        for x in rows:
            l = labels.get((x['dataset'], x['query'], x['run']))
            if l: x['label'] = {'category': l.get('primary_category'), 'root_cause_turn': l.get('root_cause_step'), 'summary': l.get('summary')}
    if args.review:                                    # the committed failure review: one label per wrong run
        for f in sorted(args.review.glob('*.json')):
            try: items = json.loads(f.read_text())
            except ValueError: continue
            for it in items if isinstance(items, list) else []:
                if not isinstance(it, dict) or 'runs' not in it: continue
                for lab, rv in (it.get('runs') or {}).items():
                    if isinstance(rv, dict) and rv.get('primary'):
                        labels[(it['dataset'], int(str(it['query'])[5:]), lab)] = {'primary_category': rv['primary'], 'summary': rv.get('narrative'),
                                                                                   'root_cause_step': (rv.get('first_divergence') or {}).get('step'),
                                                                                   'sub_issues': rv.get('sub_issues')}
        for x in rows:
            l = labels.get((x['dataset'], x['query'], x['run']))
            if l: x['label'] = {'category': l['primary_category'], 'root_cause_turn': l['root_cause_step'], 'summary': l['summary'], 'sub_issues': l.get('sub_issues')}
    modes = ['rules'] + (['resolved'] if args.resolve else []) + (['probes'] if args.probes else []) + (['rules+llm'] if use_llm else [])
    summary = {}
    for mode in modes:
        s = {}
        for label, sel in (('wrong', False), ('right', True)):
            sub = [x for x in rows if x['passed'] is sel]
            s[label] = {'runs': len(sub), 'by_kind': {}, 'by_field': dict(Counter(f"{w['field']}/{w['kind']}" for x in sub for w in x[mode]['warnings']))}
            s[label]['open_defect_at_answer'] = sum(1 for x in sub if x[mode].get('open_defects'))
            for kind in KINDS + ('any',):
                hit = [x for x in sub if any(kind in ('any', w['kind']) for w in x[mode]['warnings'])]
                firsts = sorted(min(w['step'] for w in x[mode]['warnings'] if kind in ('any', w['kind'])) / max(x[mode]['steps'], 1) for x in hit)
                s[label]['by_kind'][kind] = {'runs_warned': len(hit), 'share': round(len(hit) / len(sub), 3) if sub else None,
                                             'median_position': round(firsts[len(firsts) // 2], 2) if firsts else None}
        summary[mode] = s
    out = {'runs': len(rows), 'questions': len(cards), 'questions_without_card': skipped, 'modes': modes, 'summary': summary,
           'cards': {f'{ds} q{q}': c for (ds, q), c in sorted(cards.items())}, 'rows': rows,
           'resolutions': {f'{ds} q{q}': v for (ds, q), v in sorted(resolutions.items())},
           'usage': dict(llm.usage.as_dict(), card_cost_usd=round(card_cost, 4)) if llm else None}

    md = [f'# Card -> Check -> Warn: offline replay ({args.name})', '',
          f'{len(rows)} finished runs of {len(cards)} questions; no agent was run. A warning counts when the monitor would have sent it during the run.', '']
    for mode in modes:
        md += [f'## {mode}', '', '| Runs graded | Runs | ' + ' | '.join(k.capitalize() for k in KINDS) + ' | Any | Warnings (field/kind) |',
               '|---|---|' + '---|' * (len(KINDS) + 2)]
        notes = []
        for label in ('wrong', 'right'):
            s = summary[mode][label]

            def cell(kind):
                k = s['by_kind'][kind]
                if not k['runs_warned']: return '0'
                return f"{k['runs_warned']} ({k['share']:.0%}), median at {k['median_position']:.0%} of the run"
            if s.get('open_defect_at_answer'): notes.append(f"{label}: {s['open_defect_at_answer']} of {s['runs']} runs answer on a date filter that still drops or adds rows")
            md.append(f"| {label} | {s['runs']} | " + ' | '.join(cell(k) for k in KINDS + ('any',)) +
                      f" | {', '.join(f'{k} {v}' for k, v in sorted(s['by_field'].items())) or '-'} |")
        md += ([''] + ['Open at the answer: ' + '; '.join(notes) + '.'] if notes else []) + ['']
    if labels:
        for mode in modes:
            md += [f'## Wrong runs by labelled failure category ({mode})', '',
                   '| Category | Wrong runs | ' + ' | '.join(k.capitalize() for k in KINDS) + ' | Any | Any at or before the labelled root-cause turn |',
                   '|---|---|' + '---|' * (len(KINDS) + 2)]
            cats = defaultdict(list)
            for x in rows:
                if x['passed'] is False and x.get('label'): cats[x['label']['category']].append(x)
            table = {}
            for cat, xs in sorted(cats.items(), key=lambda kv: -len(kv[1])):
                n = {k: sum(1 for x in xs if any(k in ('any', w['kind']) for w in x[mode]['warnings'])) for k in KINDS + ('any',)}
                early = sum(1 for x in xs if isinstance(x['label']['root_cause_turn'], int) and any(w['turn'] <= x['label']['root_cause_turn'] for w in x[mode]['warnings']))
                table[cat] = dict(n, runs=len(xs), at_or_before_root_cause=early)
                md.append(f"| {cat} | {len(xs)} | " + ' | '.join(str(n[k]) for k in KINDS + ('any',)) + f" | {early} |")
            summary[mode]['wrong_by_category'] = table; md.append('')
    per = defaultdict(list)
    for x in rows: per[(x['dataset'], x['query'])].append(x)
    mode = modes[-1]
    md += [f'## Per question ({mode})', '', '| Question | Card: date field / window / as-of | Wrong runs warned | Right runs warned | Warnings (field/kind) |', '|---|---|---|---|---|']
    for (ds, q), xs in sorted(per.items()):
        c = cards[(ds, q)]; w = c['window']
        brief = ' / '.join([(c['date_field']['field'] or '-') + (' (fork)' if c['date_field']['alternatives'] else ''),
                            (f"{w['start']}..{w['end']}" + (' rel.' if w.get('basis') == 'relative' else '')) if w['start'] or w['end'] else '-', 'yes' if c['as_of'] else '-'])
        wrong, right = [x for x in xs if x['passed'] is False], [x for x in xs if x['passed'] is True]
        fields = Counter(f"{w['field']}/{w['kind']}" for x in xs for w in x[mode]['warnings'])
        md.append(f"| {ds} q{q} | {brief} | {sum(1 for x in wrong if x[mode]['warnings'])}/{len(wrong)} | "
                  f"{sum(1 for x in right if x[mode]['warnings'])}/{len(right)} | {', '.join(f'{k} {v}' for k, v in sorted(fields.items())) or '-'} |")
    if resolutions:
        md += ['', '## Date forks resolved against the data', '', '| Question | Status | Readings (entities in the period) | Material pairs (shared, Jaccard) |', '|---|---|---|---|']
        for (ds, q), res in sorted(resolutions.items()):
            if res.get('status') in ('nothing to resolve', 'no date field'): continue
            rds = '; '.join(f"{x['column']}: {x.get('entities', x.get('status'))}" for x in res.get('readings') or [])
            prs = '; '.join(f"{p['a']} / {p['b']}: {p['shared']}, {p['jaccard']}" for p in res.get('pairs') or [] if p['material']) or '-'
            md.append(f"| {ds} q{q} | {res.get('status')} | {rds} | {prs} |")
    md += ['', '## Warnings sent', '']
    for x in rows:
        for wn in x[mode]['warnings']:
            cat = f", labelled {x['label']['category']} at turn {x['label']['root_cause_turn']}" if x.get('label') and x['passed'] is False else ''
            md.append(f"- {x['dataset']} q{x['query']} {x['run']} ({'right' if x['passed'] else 'wrong' if x['passed'] is False else 'ungraded'}{cat}), "
                      f"step {wn['step']}/{x[mode]['steps']} (turn {wn['turn']}), {wn['kind']} ({wn['source']}): {wn['message']}")
    if skipped: md += ['', 'Questions without a card (no API key and no card file): ' + ', '.join(skipped)]
    if engines:
        from collections import Counter as _C
        ran, skipped, immaterial = _C(), _C(), _C()
        for e in engines.values(): ran.update(e.ran); skipped.update(e.skipped); immaterial.update(e.immaterial)
        examples = {}
        for e in engines.values():
            for k, v in e.skip_examples.items(): examples.setdefault(k, v)
        out['probe_stats'] = {'ran': dict(ran), 'skipped': dict(skipped), 'skip_examples': examples, 'immaterial': dict(immaterial),
                              'immaterial_examples': [x for e in engines.values() for x in e.immaterial_log][:40]}
        md += ['', f'Probes executed: {dict(ran)}. Defects dropped because repairing them changed nothing: {dict(immaterial)}. Skipped: {dict(skipped)}.']
    save(args.name, out, '\n'.join(md) + '\n')
    print(json.dumps({'summary': summary, 'usage': out['usage'], 'skipped': len(skipped)}, indent=1))
    if cards: print('\nexample card:\n' + render_card(next(iter(cards.values()))))


if __name__ == '__main__':
    main()
