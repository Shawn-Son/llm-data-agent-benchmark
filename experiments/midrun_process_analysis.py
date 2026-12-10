"""Process analysis of midrun trial 1: reads run records, prints aggregates only.

1. Does the shadow checker signal predict wrong answers (condition B)?
2. After a warning, does the same card field turn consistent (B shadow vs M vs G)?
3. How the agent reacted in its visible text (keyword classification, rough).
4. Token and cache totals against a November --bare run.

Usage (on the cluster): python experiments/midrun_process_analysis.py --artifacts $S/dab-artifacts
The text samples printed at the end come from dev datasets only.
"""
import argparse, json, os, re, collections, random

ap = argparse.ArgumentParser()
ap.add_argument('--artifacts', required=True)
ap.add_argument('--summary', default=None, help='summary.json with condition_dirs (default: built-in trial 1 map)')
args = ap.parse_args()
A = args.artifacts
DIRS = {"B": "haiku-claude-midrun-7be5a1b4-104x3", "M": "haiku-claude-midrun-1c82f63a-104x3",
        "G": "haiku-claude-midrun-aeca4f68-104x3", "P": "haiku-claude-midrun-146ca5d0-104x3",
        "S": "haiku-claude-midrun-525d4280-104x3"}
if args.summary:
    DIRS = json.load(open(args.summary))['condition_dirs']
DEV = {"GITHUB_REPOS", "PANCANCER_ATLAS", "PATENTS", "bookreview", "googlelocal", "imdb", "stockmarket", "yelp"}


def jl(p):
    out = []
    if os.path.exists(p):
        for l in open(p):
            try: out.append(json.loads(l))
            except Exception: pass
    return out


def load(cond, base=None, trial='trial1'):
    root = f'{A}/{base or DIRS[cond]}/{trial}/runs'
    runs = {}
    for ds in sorted(os.listdir(root)):
        for q in sorted(os.listdir(f'{root}/{ds}')):
            d = f'{root}/{ds}/{q}'
            g = {}
            try: g = json.load(open(d + '/grading.json'))
            except Exception: pass
            runs[(ds, q)] = dict(dir=d, passed=bool(g.get('passed')),
                                 checks=[c for c in jl(d + '/midrun_checks.jsonl') if c.get('round', 1) == 1])
    return runs


def rate(a, b): return f'{a}/{b} ({100*a/b:.0f}%)' if b else '0/0'


R = {c: load(c) for c in 'BMGPS'}

# ---------- Analysis 1: does the shadow signal predict wrong answers? (B; also S round 1 graded? no -> B only)
print('=== A1: checker signal vs wrong answer (B, nothing delivered) ===')
B = R['B']
def summarize(runs, label):
    w = [r for r in runs.values() if any(c.get('would_warn') for c in r['checks'])]
    n = [r for r in runs.values() if not any(c.get('would_warn') for c in r['checks'])]
    print(label, 'would-warn runs wrong:', rate(sum(not r['passed'] for r in w), len(w)),
          '| no-would-warn runs wrong:', rate(sum(not r['passed'] for r in n), len(n)))
summarize(B, 'B all   ')
summarize({k: v for k, v in B.items() if k[0] in DEV}, 'B dev   ')
summarize({k: v for k, v in B.items() if k[0] not in DEV}, 'B heldout')
# by count
bk = collections.defaultdict(lambda: [0, 0])
for r in B.values():
    k = sum(1 for c in r['checks'] if c.get('would_warn'))
    b = '0' if k == 0 else '1-2' if k <= 2 else '3-5' if k <= 5 else '6+'
    bk[b][0] += not r['passed']; bk[b][1] += 1
print('by #would-warn:', {b: rate(*v) for b, v in sorted(bk.items())})
# by field
fk = collections.defaultdict(lambda: [0, 0])
for r in B.values():
    for f in {c.get('field') for c in r['checks'] if c.get('would_warn')}:
        fk[f][0] += not r['passed']; fk[f][1] += 1
print('by warned field (runs):', {f: rate(*v) for f, v in sorted(fk.items(), key=lambda x: -x[1][1])})
print('base wrong rate B:', rate(sum(not r['passed'] for r in B.values()), len(B)))
# source of would-warn, verdict mix
src = collections.Counter(); ver = collections.Counter(); unchecked = collections.Counter()
for r in B.values():
    for c in r['checks']:
        if c.get('would_warn'): src[c.get('source')] += 1
        if 'verdict' in c: ver[c['verdict']] += 1
        if c.get('unchecked'): unchecked[c['unchecked']] += 1
print('would-warn source:', dict(src), '| verdicts:', dict(ver), '| unchecked steps:', dict(unchecked))
# position: would-warn in last checked step with ops / late half
late = [0, 0]; nolate = [0, 0]
for r in B.values():
    steps = sorted({c['step'] for c in r['checks'] if 'verdict' in c})
    if not steps: continue
    last2 = set(steps[-2:])
    hit = any(c.get('would_warn') and c['step'] in last2 for c in r['checks'])
    (late if hit else nolate)[0] += not r['passed']; (late if hit else nolate)[1] += 1
print('would-warn on one of the last 2 checked steps -> wrong:', rate(*late), '| otherwise:', rate(*nolate))
# pooled over all 5 conditions' round 1 is not valid for grading (M,G changed) -> skip
# question-level: November five-run pass rate vs would-warn? not available here.

# ---------- Analysis 2: after a warning, does the same field turn consistent?
print('\n=== A2: next check on the same field after a (would-)warn ===')
def follow(runs, key):
    tot = 0; has_next = 0; nxt = collections.Counter(); ever_cons = 0
    for r in runs.values():
        cs = r['checks']
        for i, c in enumerate(cs):
            if not c.get(key): continue
            tot += 1
            later = [d for d in cs if d['step'] > c['step'] and d.get('field') == c.get('field') and 'verdict' in d]
            if later:
                has_next += 1
                first_step = later[0]['step']
                vs = [d['verdict'] for d in later if d['step'] == first_step]
                nxt['consistent' if all(v == 'consistent' for v in vs) else 'mismatch' if 'mismatch' in vs else 'unclear'] += 1
                ever_cons += any(d['verdict'] == 'consistent' for d in later)
    return tot, has_next, dict(nxt), ever_cons
for c, key in (('B', 'would_warn'), ('M', 'delivered'), ('G', 'delivered'), ('M', 'would_warn'), ('G', 'would_warn')):
    tot, hn, nxt, ec = follow(R[c], key)
    print(f'{c} [{key}] n={tot} | later check on same field: {rate(hn, tot)} | next verdict {nxt} | any later consistent: {rate(ec, hn)}')
# run level: first would-warn field; does the LAST check on that field end consistent?
def last_state(runs):
    out = collections.Counter()
    for r in runs.values():
        fw = next((c for c in r['checks'] if c.get('would_warn')), None)
        if not fw: continue
        later = [d for d in r['checks'] if d['step'] > fw['step'] and d.get('field') == fw.get('field') and 'verdict' in d]
        out['no later check' if not later else 'last=' + later[-1]['verdict']] += 1
    return dict(out)
for c in 'BMG': print(c, 'first would-warn field, final state:', last_state(R[c]))
# steps and work after first would-warn
def after(runs):
    xs = []; tot = []
    for r in runs.values():
        steps = [c['step'] for c in r['checks']]
        if not steps: continue
        tot.append(max(steps))
        fw = next((c for c in r['checks'] if c.get('would_warn')), None)
        if fw: xs.append(max(steps) - fw['step'])
    xs.sort(); tot.sort()
    med = lambda v: v[len(v)//2] if v else None
    return dict(median_steps=med(tot), mean_steps=round(sum(tot)/len(tot), 1), median_steps_after_first_ww=med(xs),
                mean_after=round(sum(xs)/len(xs), 1) if xs else None)
for c in 'BMGPS': print(c, after(R[c]))
# paired by question: same first would-warn field in B and M / G -> outcome
for c in 'MG':
    same = collections.Counter()
    for k, rb in R['B'].items():
        rm = R[c].get(k)
        fb = next((x for x in rb['checks'] if x.get('would_warn')), None)
        fm = next((x for x in rm['checks'] if x.get('would_warn')), None) if rm else None
        if fb and fm and fb.get('field') == fm.get('field'):
            same[('B right' if rb['passed'] else 'B wrong', f'{c} right' if rm['passed'] else f'{c} wrong')] += 1
    print(f'paired questions with the same first would-warn field (B vs {c}):', dict(same))
# pass rate by reached / not reached
for c in 'MG':
    reached = {k for k, r in R[c].items() if any(x.get('delivered') for x in r['checks'])}
    print(c, 'reached', len(reached), 'right in', c, sum(R[c][k]['passed'] for k in reached), 'right in B', sum(R['B'][k]['passed'] for k in reached),
          '| not reached', len(R[c]) - len(reached), 'right in', c, sum(r['passed'] for k, r in R[c].items() if k not in reached),
          'right in B', sum(r['passed'] for k, r in R['B'].items() if k not in reached))

# ---------- Analysis 3: how the agent reacted (visible text)
print('\n=== A3: reactions in visible text ===')
INJ = re.compile(r"(ignor|did(n't| not) (treat|follow|act)|not (part of|from) you|not treat|disregard|didn't come from you|did not come from you)", re.I)
NOTE = re.compile(r'\bCHECK\b|check note|hook|tool (output|result)s? (also )?(contain|includ|carried|had)|embedded|the note|notes? ask', re.I)
CMP = re.compile(r'\bboth\b|compar|either way|two readings|alternativ|re-?check|re-?verif|double-check', re.I)
ENV = re.compile(r'environment update|working directory', re.I)
samples = []
for c in 'MG':
    cnt = collections.Counter(); runc = collections.Counter(); out = collections.Counter()
    for k, r in R[c].items():
        deliv = [x for x in r['checks'] if x.get('delivered')]
        if not deliv: continue
        ev = jl(r['dir'] + '/events.jsonl')
        # index: tool_use_id -> texts until next tool_result
        texts_after = {}; cur = None; alltext = []; final = ''
        for e in ev:
            if e.get('type') == 'user':
                for b in e['message']['content']:
                    if isinstance(b, dict) and b.get('type') == 'tool_result': cur = b['tool_use_id']; texts_after[cur] = []
            elif e.get('type') == 'assistant':
                for b in e['message']['content']:
                    if b.get('type') == 'text':
                        alltext.append(b['text'])
                        if cur: texts_after[cur].append(b['text'])
            elif e.get('type') == 'result': final = e.get('result') or ''
        ids = []
        for x in deliv:
            if x['tool_use_id'] not in ids: ids.append(x['tool_use_id'])
        run_ack = False
        for tid in ids:
            t = ' '.join(texts_after.get(tid, []))
            lab = 'reject' if (NOTE.search(t) and INJ.search(t)) else 'ack+compare' if (NOTE.search(t) and CMP.search(t)) else 'ack' if NOTE.search(t) else 'compare-words only' if CMP.search(t) else 'no mention'
            cnt[lab] += 1; run_ack |= lab != 'no mention'
            if k[0] in DEV: samples.append((c, k, lab, r['passed'], t[:600]))
        whole = ' '.join(alltext) + ' ' + final
        # sentences that mention the notes and reject them
        rej = any(NOTE.search(s) and INJ.search(s) and not (ENV.search(s) and not re.search(r'CHECK|single value|format|re-?check|re-?verif|compare', s, re.I))
                  for s in re.split(r'(?<=[.!?])\s+|\n', whole))
        lab = 'explicit reject somewhere' if rej else 'acknowledged, not rejected' if (run_ack or re.search(r'\bCHECK\b', whole)) else 'never mentioned'
        runc[lab] += 1; out[(lab, 'right' if r['passed'] else 'wrong')] += 1
    print(c, 'per warned step, text right after:', dict(cnt))
    print(c, 'per reached run:', dict(runc))
    print(c, 'per reached run x outcome:', {f'{a} / {b}': v for (a, b), v in sorted(out.items())})
# env-update notes in B (harness artifact)
for c in 'BMG':
    n = 0
    for k, r in R[c].items():
        txt = open(r['dir'] + '/events.jsonl').read()
        n += bool(re.search(r'[Ee]nvironment update', txt))
    print(c, 'runs whose log contains "Environment update":', n)
random.seed(1); random.shuffle(samples)
print('\n--- dev samples (text right after a delivered warning) ---')
seen = collections.Counter()
for c, k, lab, p, t in samples:
    if seen[(c, lab)] >= 3 or not t.strip(): continue
    seen[(c, lab)] += 1
    print(f'[{c}] {k[0]} {k[1]} | {lab} | final {"right" if p else "wrong"}\n   {t}\n')

# ---------- cost: cache behaviour
print('\n=== cost / cache ===')
def usage(root):
    tot = collections.Counter(); n = 0
    for ds in sorted(os.listdir(root)):
        for q in sorted(os.listdir(f'{root}/{ds}')):
            p = f'{root}/{ds}/{q}/events.jsonl'
            if not os.path.exists(p): continue
            res = [e for e in jl(p) if e.get('type') == 'result']
            if not res: continue
            e = res[-1]; u = e.get('usage', {}); n += 1
            tot['input'] += u.get('input_tokens', 0); tot['cache_write'] += u.get('cache_creation_input_tokens', 0)
            tot['cache_read'] += u.get('cache_read_input_tokens', 0); tot['output'] += u.get('output_tokens', 0)
            tot['cost_x1000'] += int(1000 * (e.get('total_cost_usd') or 0)); tot['turns'] += e.get('num_turns', 0)
            tot['api_s'] += int(e.get('duration_api_ms', 0) / 1000); tot['wall_s'] += int(e.get('duration_ms', 0) / 1000)
    allin = tot['input'] + tot['cache_write'] + tot['cache_read']
    return n, dict(tot), f"cache_read share {100*tot['cache_read']/max(allin,1):.1f}%", f"total_cost_usd(sum of last result) ${tot['cost_x1000']/1000:.2f}"
for c in 'BMG': print(c, usage(f'{A}/{DIRS[c]}/trial1/runs'))
for nov in ('haiku-claude-sqlverify-104x3', 'haiku-claude-docetl-104x3'):
    p = f'{A}/{nov}/trial1/runs'
    if os.path.exists(p): print(nov, '(Nov 5, --bare):', usage(p))
r = json.load(open(R['B'][('imdb', 'query3')]['dir'] + '/result.json'))
print('result.json keys:', sorted(r.keys())[:60])
print({k: r[k] for k in r if 'cost' in k.lower() or 'token' in k.lower() or 'usage' in k.lower()})
