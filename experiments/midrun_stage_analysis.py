"""Stage-by-stage analysis of midrun trial 1 (read-only; prints aggregates).

Part 1: per-question table (pass pattern over B M G P S, steps, would-warns, delivered warnings).
Part 2: funnel per condition (steps -> operations -> verdicts -> would-warn -> delivered), warning position,
        hook latency, answer shape, and round 1 vs round 2 for P and S.
Part 3: which questions changed grade in round 2, and what the SQL verifier selected and rejected.

Usage (on the cluster): python experiments/midrun_stage_analysis.py --artifacts $S/dab-artifacts
Only one dev example of a round-2 prompt is printed; no held-out card or answer text is printed.
"""
import argparse
_ap = argparse.ArgumentParser()
_ap.add_argument('--artifacts', required=True)
A = _ap.parse_args().artifacts


# ---------------- PART 1: per-question overview ----------------
print('\n######## PART 1: per-question overview ########')
import json, os, collections
DIRS={"B":"haiku-claude-midrun-7be5a1b4-104x3","M":"haiku-claude-midrun-1c82f63a-104x3","G":"haiku-claude-midrun-aeca4f68-104x3","P":"haiku-claude-midrun-146ca5d0-104x3","S":"haiku-claude-midrun-525d4280-104x3"}
DEV={"GITHUB_REPOS","PANCANCER_ATLAS","PATENTS","bookreview","googlelocal","imdb","stockmarket","yelp"}
def jl(p): return [json.loads(l) for l in open(p) if l.strip()] if os.path.exists(p) else []
rows={}
root=f'{A}/{DIRS["M"]}/trial1/runs'
for ds in sorted(os.listdir(root)):
    for q in sorted(os.listdir(f'{root}/{ds}'), key=lambda s:int(s[5:])):
        r={}
        for c,d in DIRS.items():
            p=f'{A}/{d}/trial1/runs/{ds}/{q}'
            res=json.load(open(p+'/result.json')); ch=[x for x in jl(p+'/midrun_checks.jsonl') if x.get('round',1)==1]
            r[c]=dict(ok=bool(res.get('passed')),steps=res.get('tool_calls'),ww=sum(1 for x in ch if x.get('would_warn')),dl=sum(1 for x in ch if x.get('delivered')),
                      fields=sorted({x.get('field') for x in ch if x.get('delivered')}), r2=res.get('round2_ran'), dur=int(res.get('duration_s') or 0), cost=res.get('estimated_cost_usd') or 0)
        rows[(ds,q)]=r
print('dataset q | B M G P S | steps B/M | M would-warn/delivered | M warned fields | B would-warn')
for (ds,q),r in rows.items():
    pat=''.join(c if r[c]['ok'] else '-' for c in 'BMGPS')
    print(f"{ds:20s}{q[5:]:>3} {'D' if ds in DEV else 'H'} | {pat} | {r['B']['steps']}/{r['M']['steps']} | {r['M']['ww']}/{r['M']['dl']} | {','.join(r['M']['fields'])} | {r['B']['ww']}")
# aggregates
for c in 'BMGPS':
    xs=[r[c] for r in rows.values()]
    st=sorted(x['steps'] or 0 for x in xs); du=sorted(x['dur'] for x in xs)
    print(c,'correct',sum(x['ok'] for x in xs),'median steps',st[52],'median duration s',du[52],'total cost',round(sum(x['cost'] for x in xs),2))
# M: outcome by number of delivered warnings
by=collections.defaultdict(lambda:[0,0,0])
for r in rows.values():
    k=r['M']['dl']; by[k][0]+=1; by[k][1]+=r['M']['ok']; by[k][2]+=r['B']['ok']
print('M delivered count -> n, M right, B right:',dict(sorted(by.items())))
# transitions among reached
t=collections.Counter()
for k,r in rows.items():
    if r['M']['dl']: t[('B right' if r['B']['ok'] else 'B wrong','M right' if r['M']['ok'] else 'M wrong')]+=1
print('reached questions B->M:',dict(t))
print('reached, B wrong -> M right:',[f'{k[0]} {k[1][5:]}' for k,r in rows.items() if r['M']['dl'] and not r['B']['ok'] and r['M']['ok']])
print('reached, B right -> M wrong:',[f'{k[0]} {k[1][5:]}' for k,r in rows.items() if r['M']['dl'] and r['B']['ok'] and not r['M']['ok']])
print('not reached, differ:',[f'{k[0]} {k[1][5:]} {"B" if r["B"]["ok"] else "M"}-only' for k,r in rows.items() if not r['M']['dl'] and r['B']['ok']!=r['M']['ok']])

# ---------------- PART 2: funnel ----------------
print('\n######## PART 2: funnel ########')
import json, os, collections, statistics as st, re
DIRS={"B":"haiku-claude-midrun-7be5a1b4-104x3","M":"haiku-claude-midrun-1c82f63a-104x3","G":"haiku-claude-midrun-aeca4f68-104x3","P":"haiku-claude-midrun-146ca5d0-104x3","S":"haiku-claude-midrun-525d4280-104x3"}
DEV={"GITHUB_REPOS","PANCANCER_ATLAS","PATENTS","bookreview","googlelocal","imdb","stockmarket","yelp"}
def jl(p): return [json.loads(l) for l in open(p) if l.strip()] if os.path.exists(p) else []
def J(p):
    try: return json.load(open(p))
    except Exception: return None
def runs(c):
    root=f'{A}/{DIRS[c]}/trial1/runs'
    for ds in sorted(os.listdir(root)):
        for q in sorted(os.listdir(f'{root}/{ds}')):
            yield ds,q,f'{root}/{ds}/{q}'
def rate(a,b): return f'{a}/{b} ({100*a/b:.0f}%)' if b else '0/0'
print('=== STAGE FUNNEL (round 1) ===')
for c in 'BMG':
    T=collections.Counter(); lat=[]; pos=[]; hitcap=0; firstpos=[]; perq_lat=[]; lastchk=0; ndl_runs=0
    lost_after_cap=0; lost_dedup=0; fields=collections.Counter(); kinds=collections.Counter(); src=collections.Counter()
    for ds,q,d in runs(c):
        ch=[x for x in jl(d+'/midrun_checks.jsonl') if x.get('round',1)==1]
        if not ch: continue
        steps=sorted({x['step'] for x in ch}); n=max(steps)
        T['steps']+=len(steps)
        bystep=collections.defaultdict(list)
        for x in ch: bystep[x['step']].append(x)
        ql=0
        for s,xs in bystep.items():
            if any('verdict' in x for x in xs): T['steps_checked']+=1
            elif any(x.get('unchecked')=='no_ops' for x in xs): T['steps_no_ops']+=1
            else: T['steps_other']+=1
            l=sum(x.get('latency_s') or 0 for x in xs); ql+=l
            if any('verdict' in x for x in xs): lat.append(l)
        perq_lat.append(ql)
        delivered=0; seen=set()
        for x in ch:
            if 'verdict' in x: T['ops']+=1; T['v_'+x['verdict']]+=1; kinds[x.get('kind')]+=1
            if x.get('error'): T['err_'+str(x['error'])[:12]]+=1
            if x.get('would_warn'):
                T['ww']+=1; src[x.get('source')]+=1
                key=(x.get('field'),x.get('used'))
                if x.get('delivered'):
                    delivered+=1; T['delivered']+=1; fields[x.get('field')]+=1; pos.append(x['step']/n)
                    if delivered==1: firstpos.append(x['step']/n)
                else:
                    if key in seen: lost_dedup+=1
                    elif delivered>=3: lost_after_cap+=1
                    else: T['ww_undelivered_other']+=1
                seen.add(key)
        if delivered>=3: hitcap+=1
        if delivered: ndl_runs+=1
        chk=[s for s,xs in bystep.items() if any('verdict' in x for x in xs)]
        if chk and any(x.get('would_warn') for x in bystep[max(chk)]): lastchk+=1
    print(f'\n[{c}] steps={T["steps"]} | with ops (checked)={rate(T["steps_checked"],T["steps"])} | no ops={T["steps_no_ops"]}')
    print(f'    ops judged={T["ops"]} | consistent={rate(T["v_consistent"],T["ops"])} unclear={rate(T["v_unclear"],T["ops"])} mismatch={rate(T["v_mismatch"],T["ops"])} | op kinds={dict(kinds.most_common(6))}')
    print(f'    errors: { {k:v for k,v in T.items() if k.startswith("err_")} } | would-warn source={dict(src)}')
    print(f'    would-warn={T["ww"]} -> delivered={T["delivered"]} | not delivered: duplicate of earlier (field,used)={lost_dedup}, after cap of 3={lost_after_cap}, other={T["ww_undelivered_other"]}')
    print(f'    runs with delivery={ndl_runs} | runs that hit the cap of 3={hitcap} | runs with a would-warn on the last checked step={lastchk}')
    if pos:
        print(f'    delivered position in run (step/total): median={st.median(pos):.2f}, in first half={rate(sum(p<=0.5 for p in pos),len(pos))}, in last 20%={rate(sum(p>0.8 for p in pos),len(pos))} | first delivery median={st.median(firstpos):.2f}')
        print(f'    delivered by field={dict(fields.most_common())}')
    print(f'    hook latency per checked step: median={st.median(lat):.1f}s p90={sorted(lat)[int(.9*len(lat))]:.1f}s | per question total median={st.median(perq_lat):.0f}s')

# answer shape
print('\n=== ANSWER SHAPE ===')
for c in 'BMGPS':
    L=[]; lastshort=0; n=0
    for ds,q,d in runs(c):
        r=J(d+'/result.json') or {}; a=(r.get('answer') or '')
        if not a:
            ev=[e for e in jl(d+'/events.jsonl' if not os.path.exists(d+'/events_round2.jsonl') else d+'/events_round2.jsonl') if e.get('type')=='result']
            a=(ev[-1].get('result') if ev else '') or ''
        n+=1; L.append(len(a)); last=[l for l in a.strip().split('\n') if l.strip()]
        lastshort+= bool(last) and len(last[-1])<=60
    print(c,'answer chars median',int(st.median(L)),'| last line <=60 chars',rate(lastshort,n))

# P: round 1 vs final
print('\n=== P (post-run delivery) ===')
t=collections.Counter(); r1=0; fin=0; nor2=collections.Counter(); steps2=[]; changed=0; dev_examples=[]
for ds,q,d in runs('P'):
    g=J(d+'/grading.json') or {}; g1=J(d+'/grading_round1.json'); res=J(d+'/result.json') or {}
    f=bool(g.get('passed')); fin+=f
    if g1 is not None and os.path.exists(d+'/events_round2.jsonl'):
        a=bool(g1.get('passed')); r1+=a
        t[('r1 right' if a else 'r1 wrong','final right' if f else 'final wrong')]+=1
        ev=jl(d+'/events_round2.jsonl'); steps2.append(sum(1 for e in ev if e.get('type')=='assistant' for b in e['message']['content'] if b.get('type')=='tool_use'))
        if a!=f and ds in DEV: dev_examples.append((ds,q,a,f))
    else:
        r1+=f; nor2['right' if f else 'wrong']+=1
print('round-1 correct over all 104 (a second baseline replicate):',r1,'| final correct:',fin)
print('round 2 ran:',sum(t.values()),dict(t),'| no round 2:',dict(nor2))
print('round-2 tool calls median:',st.median(steps2) if steps2 else None)
print('dev questions whose grade changed in round 2:',dev_examples)
ex=f'{A}/{DIRS["P"]}/trial1/runs/imdb/query3/prompt_round2.txt'
p=open(ex).read(); p1=open(ex.replace('prompt_round2','prompt')).read()
i=0
while i<min(len(p),len(p1)) and p[i]==p1[i]: i+=1
print('round-2 prompt adds (imdb q3, dev):',re.sub(r'\s+',' ',p[i:])[:1500])

# S: sqlverify bridge
print('\n=== S (sqlverify bridge) ===')
t=collections.Counter(); vstat=collections.Counter(); r1=0; fin=0; keys=None
for ds,q,d in runs('S'):
    g=J(d+'/grading.json') or {}; g1=J(d+'/grading_round1.json'); v=J(d+'/verify.json'); f=bool(g.get('passed')); fin+=f
    if v is not None:
        if keys is None: keys=(list(v.keys()) if isinstance(v,dict) else type(v).__name__); sample=json.dumps(v)[:700]
        if isinstance(v,dict):
            vstat[str(v.get('status') or v.get('verdict') or v.get('decision') or ('n_sql=%s'%len(v.get('sqls',v.get('statements',[])))))]+=1
    else: vstat['no verify.json']+=1
    if g1 is not None and os.path.exists(d+'/events_round2.jsonl'):
        a=bool(g1.get('passed')); r1+=a; t[('r1 right' if a else 'r1 wrong','final right' if f else 'final wrong')]+=1
    else: r1+=f
print('verify.json keys:',keys); print('sample:',sample)
print('verify status:',dict(vstat))
print('round-1 correct over all 104:',r1,'| final:',fin,'| round 2 ran:',sum(t.values()),dict(t))

# ---------------- PART 3: round 2 ----------------
print('\n######## PART 3: round 2 ########')
import json, os, collections
DIRS={"B":"haiku-claude-midrun-7be5a1b4-104x3","P":"haiku-claude-midrun-146ca5d0-104x3","S":"haiku-claude-midrun-525d4280-104x3"}
def J(p):
    try: return json.load(open(p))
    except Exception: return None
def jl(p): return [json.loads(l) for l in open(p) if l.strip()] if os.path.exists(p) else []
for c in 'PS':
    root=f'{A}/{DIRS[c]}/trial1/runs'; ch=[]; agg=collections.Counter(); r2steps=[]; r1steps=[]
    for ds in sorted(os.listdir(root)):
        for q in sorted(os.listdir(f'{root}/{ds}')):
            d=f'{root}/{ds}/{q}'; g=J(d+'/grading.json') or {}; g1=J(d+'/grading_round1.json'); res=J(d+'/result.json') or {}
            b=J(f'{A}/{DIRS["B"]}/trial1/runs/{ds}/{q}/grading.json') or {}
            if c=='S':
                v=J(d+'/verify.json') or {}
                agg['runs']+=1; agg['sql_found>0']+=bool(v.get('sql_found')); agg['single_db>0']+=bool(v.get('sql_single_database'))
                agg['answer-level SQL selected']+=any(s.get('answer_query') for s in v.get('selection',[]))
                agg['queries_checked>0']+=bool(v.get('queries_checked')); agg['any_rejected']+=bool(v.get('any_rejected'))
            if g1 is not None and os.path.exists(d+'/events_round2.jsonl'):
                a=bool(g1.get('passed')); f=bool(g.get('passed'))
                if a!=f: ch.append(f'{ds} {q[5:]}: {"wrong->right" if f else "right->wrong"} (B {"right" if b.get("passed") else "wrong"})')
                agg['r2']+=1
                w2=[x for x in jl(d+'/midrun_checks.jsonl') if x.get('round')==2 and x.get('would_warn')]
                agg['r2 runs with new would-warn']+=bool(w2)
    print(c,'changed in round 2:',ch); print(c,dict(agg))
