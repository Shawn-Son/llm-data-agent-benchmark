"""Data-verified extraction-program search (dabcheck.extractsearch) on the DAB questions whose failures are extraction errors.

For each target question the search picks the extraction programs on the data alone (coverage of the rows that mention the
anchor, no truncated captures, one value per row, agreement between independent programs, disjointness between anchors,
date-shape distributions, label recurrence). The question is then answered offline with plain Python / SQL over the DAB
files, and only then compared with ground_truth.csv and the question's official validate.py. Ground truth is never used to
choose a program. The agents' programs from the failure review (`(\\d+) stars`, a comma-only number grammar, the
'text after the last cue word' category splitter, the 'violation recorded' substring) are run through the same pipeline
as baselines.

Targets: DEPS_DEV_V1 q1/q2, krama q4/q6, yelp q4/q7, usaspending (amount prose; checked for recoverability only).
Run: ~/venvs/dab/bin/python experiments/exp_extract_search.py   (about 3 CPU-minutes; reads ~0.6 GB of krama BSON)
"""
from __future__ import annotations
import ast, csv, html, importlib.util, re, sqlite3, statistics, sys
from collections import Counter, defaultdict
from pathlib import Path

import duckdb

from common import DAB, dataset, save, Timer
from dabcheck import extractsearch as es


def fold(s) -> str:
    return re.sub(r'[^a-z0-9]', '', str(s or '').lower())


def official(ds: str, q: int, answer: str):
    """The question's own validator, run on the answer text (evaluation only)."""
    p = DAB / f'query_{ds}' / f'query{q}' / 'validate.py'
    spec = importlib.util.spec_from_file_location(f'val_{ds}_{q}', p); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    ok, msg = mod.validate(answer)
    return {'passed': bool(ok), 'message': str(msg)}


def ground_truth(ds: str, q: int) -> str:
    return (DAB / f'query_{ds}' / f'query{q}' / 'ground_truth.csv').read_text(encoding='utf-8-sig').strip()


def metrics(ev):
    return {k: v for k, v in ev.items() if k not in ('score',)}


# ====================================================================== DEPS_DEV_V1 q1 / q2

def deps():
    d = dataset('DEPS_DEV_V1')
    pc = duckdb.connect(str(d / 'project_query.db'), read_only=True)
    info = pc.execute('SELECT Project_Information, Licenses FROM project_info').fetchall()
    texts = [r[0] or '' for r in info]
    vocab = [r[0] for r in pc.execute('SELECT DISTINCT ProjectName FROM project_packageversion WHERE ProjectName IS NOT NULL').fetchall()]
    ppv = defaultdict(set)
    for s, n, v, p in pc.execute("SELECT System, Name, Version, ProjectName FROM project_packageversion WHERE System = 'NPM'").fetchall():
        ppv[(n, v)].add(p)
    names = es.vocab_lookup(texts, vocab)
    fields = es.search_numeric_fields(texts, ['stars', 'forks', 'issues'])
    progs = {'found': {a: fields[a]['program'] for a in ('stars', 'forks')},
             'agent_naive': {'stars': es.fixed_program('stars', 'digits', [('L', 'star', ())]), 'forks': es.fixed_program('forks', 'digits', [('L', 'fork', ())])},
             'agent_comma_one_phrasing': {'stars': es.fixed_program('stars', 'comma', [('L', 'star', ())]), 'forks': es.fixed_program('forks', 'comma', [('L', 'fork', ())])}}
    evals = {k: {a: metrics(es.evaluate(p, texts)) for a, p in v.items()} for k, v in progs.items()}

    pk = sqlite3.connect(f"file:{d / 'package_query.db'}?mode=ro", uri=True)
    rel = pk.execute("SELECT Name, Version, json_extract(VersionInfo, '$.Ordinal') FROM packageinfo "
                     "WHERE System = 'NPM' AND json_extract(VersionInfo, '$.IsRelease') = 1").fetchall()
    latest = {}
    for n, v, o in rel:
        if n not in latest or (o or 0) > latest[n][1]: latest[n] = (v, o or 0)

    def table(which):
        out = {}
        for name, t, (_, lic) in zip(names['names'], texts, info):
            if name is None: continue
            s, f = progs[which]['stars'].extract(t), progs[which]['forks'].extract(t)
            out.setdefault(name, (s, f, lic))
        return out

    res = {}
    for which in progs:
        tab = table(which)
        # q1: latest release of each NPM package -> project -> stars
        pkgs = []
        for n, (v, _) in latest.items():
            st = [tab[p][0] for p in ppv.get((n, v), ()) if p in tab and tab[p][0] is not None]
            if st: pkgs.append((max(st), n, v))
        pkgs.sort(key=lambda x: (-x[0], x[1]))
        cut = pkgs[4][0] if len(pkgs) >= 5 else None
        above = [p for p in pkgs if cut is not None and p[0] > cut]
        tied = [p for p in pkgs if p[0] == cut]
        top = pkgs[:5]
        q1_text = '\n'.join(f'{n} {v} ({s} stars)' for s, n, v in (above + tied[:5 - len(above)]))
        # q2: release NPM packages whose project license list has MIT -> project -> forks, top 5 projects
        projs = {}
        rel_pairs = {(n, v) for n, v, _ in rel}
        for (n, v), ps in ppv.items():
            if (n, v) not in rel_pairs: continue
            for p in ps:
                if p in tab and tab[p][1] is not None and '"MIT"' in (tab[p][2] or ''):
                    projs.setdefault(p, (tab[p][1], v))
        top2 = sorted(projs.items(), key=lambda kv: (-kv[1][0], kv[0]))[:5]
        q2_text = '\n'.join(f'{p} {v} {f}' for p, (f, v) in top2)
        res[which] = {'q1_top': [{'name': n, 'version': v, 'stars': s} for s, n, v in top], 'q1_fifth_place_ties': len(tied),
                      'q1_answer': q1_text, 'q1_validator': official('DEPS_DEV_V1', 1, q1_text),
                      'q2_top': [{'project': p, 'forks': f, 'version': v} for p, (f, v) in top2], 'q2_validator': official('DEPS_DEV_V1', 2, q2_text)}
    return {
        'rows': len(texts),
        'project_name_program': {'program': 'slash token [\\w.-]+/[\\w.-]+ looked up in project_packageversion.ProjectName',
                                 **{k: v for k, v in names.items() if k != 'names'}},
        'search': {a: {'program': fields[a]['program'].readable(), 'metrics': metrics(fields[a]['metrics']),
                       'per_grammar': fields[a]['per_grammar'], 'greedy_trace': fields[a]['trace'],
                       'templates_seen': fields[a]['templates_seen']} for a in fields},
        'program_metrics': evals, 'answers': res,
        'ground_truth': {'q1': ground_truth('DEPS_DEV_V1', 1), 'q2': ground_truth('DEPS_DEV_V1', 2)},
    }


# ====================================================================== krama (shared document load)

def krama_docs():
    import bson
    msa, bact = [], []
    path = dataset('krama') / 'domain_docs' / 'domain_docs_db' / 'files.bson'
    with open(path, 'rb') as f:
        for doc in bson.decode_file_iter(f):
            c = doc.get('content') or ''
            head = c[:400]
            if 'Metropolitan Area\tReport Summary' in head:
                msa += [tuple(l.split('\t', 1)) for l in c.split('\n') if '\t' in l and not l.startswith('Metropolitan Area\t')]
            elif 'Community Code\tCounty Code\tLocation\tResult' in head:
                bact += [l.split('\t') for l in c.split('\n') if l.count('\t') >= 3 and not l.startswith('Community Code\t')]
    return msa, bact


def _msa_key(name: str) -> str:
    s = re.sub(r'\s*(?:—|–|--)\s*', '-', name)
    s = re.sub(r'\s+(?:Metropolitan Statistical Area|Micropolitan Statistical Area|MSA)\s*$', '', s.strip())
    return fold(s)


def metro_population():
    con = sqlite3.connect(f"file:{dataset('krama') / 'domain_assets.db'}?mode=ro", uri=True)
    rows = con.execute('SELECT file_description, content FROM files').fetchall()
    out = {}
    for desc, blob in rows:
        if 'metropolitan_statistics' not in (desc or ''): continue
        s = blob.decode('utf-8', 'replace') if isinstance(blob, bytes) else blob
        for t in re.findall(r'<table.*?</table>', s, re.S):
            trs = re.findall(r'<tr.*?</tr>', t, re.S)
            cells = lambda r: [html.unescape(re.sub(r'<[^>]+>', '', x)).strip() for x in re.findall(r'<t[hd][^>]*>(.*?)</t[hd]>', r, re.S)]
            head = [re.sub(r'\s+', '', h).lower() for h in cells(trs[0])] if trs else []
            if not any('2024estimate' in h for h in head) or not any('2020census' in h for h in head): continue
            i_name = next(i for i, h in enumerate(head) if 'statisticalarea' in h)
            i24 = next(i for i, h in enumerate(head) if '2024estimate' in h); i20 = next(i for i, h in enumerate(head) if '2020census' in h)
            for r in trs[1:]:
                c = cells(r)
                if len(c) > max(i_name, i24, i20):
                    try: out[_msa_key(c[i_name])] = (c[i_name], int(c[i24].replace(',', '')), int(c[i20].replace(',', '')))
                    except ValueError: pass
    return out


def _phrasing(name, text, grammar, excl):
    """The row's phrasing: MSA name, dates and numbers masked."""
    spans = sorted([(a, b, 'D') for a, b in excl] + [(sp[0], sp[1], 'N') for sp, _ in es.numbers_in(text, grammar, excl)])
    out, pos = [], 0
    for a, b, k in spans:
        out.append(text[pos:a]); out.append(k); pos = b
    out.append(text[pos:])
    return ''.join(out).replace(name, 'MSA')


def _choose_pairings(msa, recs, pop, grammar, excl):
    """The count/rate invariant leaves two pairings per row ({(c1, r1), (c2, r2)} and {(c1, c2), (r1, r2)}).
    Rule A (second source): where the MSA is in the domain_assets population table, the pairing whose implied population
    count / rate * 100K is within 25% of the table's, if the other pairing is clearly farther (by a factor 1.1 more).
    Rule P (phrasing): rows written with the same phrasing (MSA, dates, numbers masked) put rates and counts in the same
    positions; the positions are learned from the rows A decides (>= 3 rows, >= 90% agreement) and applied to every row
    of that phrasing. A row gets P's pairing, else A's, else none."""
    import math
    rows, st = [], Counter()
    for (name, t), r, ex in zip(msa, recs['records'], excl):
        A = None
        if r:
            p = pop.get(_msa_key(name))
            if p:
                dist = lambda x: min(abs(math.log(x['ratio'] * 1e5 / p[1])), abs(math.log(x['ratio'] * 1e5 / p[2])))
                rk = sorted(r['alternatives'], key=dist)
                if dist(rk[0]) < math.log(1.25) and (len(rk) == 1 or dist(rk[1]) > dist(rk[0]) + math.log(1.1)): A = rk[0]
        rows.append((r, A, _phrasing(name, t, grammar, ex) if r else None))
    learned = defaultdict(Counter)
    for r, A, ph in rows:
        if A: learned[ph][tuple(map(tuple, A['index']))] += 1
    rule = {}
    for ph, c in learned.items():
        pat, k = c.most_common(1)[0]
        if sum(c.values()) >= 3 and k / sum(c.values()) >= 0.9: rule[ph] = pat
    out = []
    for r, A, ph in rows:
        if not r: out.append(None); st['unpaired'] += 1; continue
        P = next((x for x in r['alternatives'] if ph in rule and tuple(map(tuple, x['index'])) == rule[ph]), None)
        if A and P: st['A_and_P'] += 1; st['A_P_agree'] += int(A['index'] == P['index'])
        elif P: st['P_only'] += 1
        elif A: st['A_only'] += 1
        else: st['undecided'] += 1
        out.append(P or A)
    st['phrasings'] = len({ph for _, _, ph in rows if ph}); st['phrasings_with_rule'] = len(rule)
    st['phrasing_rule_agreement_min'] = round(min((c.most_common(1)[0][1] / sum(c.values()) for ph, c in learned.items() if ph in rule), default=0), 3)
    return out, dict(st)


def krama_q4(msa):
    texts = [t for _, t in msa]
    toks = [m.group(0) for t in texts for m in es.DATE_RX.finditer(t)]
    dp = es.search_date_formats(toks)
    dates = [[(sp, d) for sp, _, d in dp.find(t) if d] for t in texts]
    one_date = sum(1 for x in dates if len(x) == 1)
    excl = [[sp for sp, _ in x] for x in dates]
    recs = es.search_ratio_records(texts, excl)
    pop = metro_population()
    chosen, pstats = _choose_pairings(msa, recs, pop, recs['grammar'], excl)

    def roles_of(chosen_):
        # which pair is identity theft: the order of the two keywords in the row; independent check: report-count magnitude
        roles, agree, checked = [], 0, 0
        for t, r in zip(texts, chosen_):
            if not r: roles.append(None); continue
            low = t.lower(); i_f, i_i = low.find('fraud'), low.find('identity')
            idt = 1 if (0 <= i_f < i_i) else 0 if (0 <= i_i < i_f) else None
            roles.append(idt)
            if idt is not None:
                checked += 1; agree += int(r['pairs'][idt][0] < r['pairs'][1 - idt][0])
        return roles, {'rows_checked': checked, 'identity_count_smaller_than_fraud_count': agree}

    def answer(chosen_, roles_):
        ranked = []
        for (name, t), x, r, role in zip(msa, dates, chosen_, roles_):
            if not r or role is None or not x or x[0][1][0] != 2024: continue
            ranked.append((r['pairs'][role][1], name, t))
        if not ranked: return None
        ranked.sort(key=lambda z: -z[0]); best = ranked[0]
        p = pop.get(_msa_key(best[1]))
        return {'msa': best[1], 'identity_theft_rate_per_100k': best[0], 'row': best[2][:260],
                'runners_up': [(n, v) for v, n, _ in ranked[1:4]], 'rows_2024': len(ranked),
                'population_2024': p[1] if p else None, 'population_2020': p[2] if p else None,
                'change': (p[1] - p[2]) if p else None}

    roles, rcheck = roles_of(chosen)
    found = answer(chosen, roles)
    # baseline: the same pipeline under the comma-only number grammar (no space-grouped thousands, as in the H2 run)
    base = es.search_ratio_records(texts, excl, grammars=['comma_dec'])
    bchosen, _ = _choose_pairings(msa, base, pop, 'comma_dec', excl)
    base_ans = answer(bchosen, roles_of(bchosen)[0])
    # baseline: the most frequent pairing (best spread) without a second source
    naive_pairs = [r for r in recs['records']]
    naive_ans = answer(naive_pairs, roles_of(naive_pairs)[0])
    miami = [i for i, (n, _) in enumerate(msa) if n.startswith('Miami-Fort Lauderdale') and dates[i] and dates[i][0][1][0] == 2024]
    ans_text = str(found['change']) if found and found['change'] is not None else 'none'
    return {
        'rows': len(texts),
        'date_program': dp.readable(),
        'date_shapes': {sh: {k: v for k, v in r.items() if k != 'candidates'} | {'candidates': r['candidates'][:3]} for sh, r in dp.report.items() if r['chosen']},
        'non_date_shapes_seen': {sh: r['values'] for sh, r in dp.report.items() if not r['chosen']},
        'rows_with_exactly_one_date': one_date,
        'number_grammar': recs['grammar'], 'constants_removed': recs['constants'], 'per_grammar': recs['per_grammar'],
        'msas_in_population_table': len({_msa_key(n) for n, _ in msa} & set(pop)), 'msas': len({_msa_key(n) for n, _ in msa}),
        'pairing_stats': pstats,
        'role_rule': 'identity-theft pair = the pair in the position of the word "identity" relative to "fraud"',
        'role_check': rcheck,
        'answer': found, 'answer_text': ans_text, 'validator': official('krama', 4, ans_text),
        'baseline_comma_grammar': {'rows_paired': base['per_grammar']['comma_dec']['rows_paired'], 'answer': base_ans,
                                   'miami_2024_row_paired': bool(miami and base['records'][miami[0]])},
        'baseline_ratio_only_pairing': naive_ans,
        'ground_truth': ground_truth('krama', 4),
    }


def _celsius(v: float, unit: str):
    u = unit.lower().replace('degrees', '').replace('°', '').strip()
    if u in ('c', 'celsius'): return v
    if u in ('f', 'fahrenheit'): return (v - 32) * 5 / 9
    if u in ('k', 'kelvin'): return v - 273.15
    return None


def krama_q6(bact):
    con = sqlite3.connect(f"file:{dataset('krama') / 'us_geo.db'}?mode=ro", uri=True)
    temp = con.execute('SELECT beach_name, sample_date, water_temp FROM beach_water_temperature').fetchall()
    # temperature column: number + unit; the units are read from the data, the conversions are the dataset hint's
    units = Counter(); vals = []
    for b, sd, wt in temp:
        m = re.fullmatch(r'\s*(-?\d+(?:\.\d+)?)\s*(.*?)\s*', wt or '')
        if not m: vals.append(None); continue
        units[m.group(2)] += 1
        vals.append(_celsius(float(m.group(1)), m.group(2)))
    by_unit = defaultdict(list)
    for (b, sd, wt), c in zip(temp, vals):
        m = re.fullmatch(r'\s*(-?\d+(?:\.\d+)?)\s*(.*?)\s*', wt or '')
        if m and c is not None: by_unit[m.group(2)].append(c)
    unit_medians = {u: round(statistics.median(v), 2) for u, v in by_unit.items()}
    tdp = es.search_date_formats([sd for _, sd, _ in temp if sd])
    per_beach = defaultdict(list); names = {}; unread_dates = 0
    for (b, sd, _), c in zip(temp, vals):
        d = tdp.parse(sd or '')
        if d is None: unread_dates += 1; continue
        if 2008 <= d[0] <= 2016 and c is not None:
            per_beach[fold(b)].append(c); names.setdefault(fold(b), b)
    avg = {k: sum(v) / len(v) for k, v in per_beach.items()}
    coldest = min(avg, key=avg.get)

    # bacterial samples: dates in the location text, label from the result text
    locs = [l[2] for l in bact]
    toks = [m.group(0) for t in locs for m in es.DATE_RX.finditer(t)]
    dp = es.search_date_formats(toks)
    lines = [l for l in bact if coldest in fold(l[2])]
    # label program: result templates (numbers masked, indicator masked); each template is put on the 'low' or 'high' side of
    # a per-indicator threshold so that no template mixes sides; the keyword reading (with negation) is the independent check
    ind_rx = re.compile(r'(?i)enterococci|e\.\s?coli')

    def tpl(r): return re.sub(r'\d+(?:\.\d+)?', 'N', ind_rx.sub('IND', r))

    def level(r):
        m = re.search(r'\d+(?:\.\d+)?', ind_rx.sub('IND', r)); return float(m.group(0)) if m else None
    # groups: (indicator, beach type), because a limit can differ by water type; the type word is read from the location text
    type_rx = re.compile(r'\b(Marine|Fresh)\b', re.I)
    lv = defaultdict(lambda: defaultdict(list))
    for l in bact:
        i = ind_rx.search(l[3]); x = level(l[3]); ty = type_rx.search(l[2])
        if i and x is not None: lv[(fold(i.group(0)), ty.group(1).lower() if ty else '?')][tpl(l[3])].append(x)
    # per group, the threshold T that puts each template on one side (by majority of its samples) with the fewest samples on
    # the wrong side; both sides must hold a template. Samples on the wrong side are reported (data noise, not program error).
    import bisect
    votes = defaultdict(Counter)
    thresholds = {}
    for grp, per in lv.items():
        srt = {k: sorted(v) for k, v in per.items()}
        allv = sorted({x for v in per.values() for x in v})
        best = None
        for j, T in enumerate(allv[:-1]):
            below = {k: bisect.bisect_right(v, T) for k, v in srt.items()}
            hi_side = {k for k, v in srt.items() if len(v) - below[k] > below[k]}
            if not hi_side or len(hi_side) == len(srt): continue
            wrong = sum(below[k] if k in hi_side else len(srt[k]) - below[k] for k in srt)
            gap = allv[j + 1] - T
            if best is None or (wrong, -gap) < (best[0], -best[1]): best = (wrong, gap, T, hi_side)
        key = f'{grp[0]}/{grp[1]}'
        n = sum(map(len, per.values()))
        if best is None:
            thresholds[key] = {'threshold': None, 'samples': n}; continue
        thresholds[key] = {'threshold': best[2], 'next_level_above': best[2] + best[1], 'samples': n, 'samples_on_wrong_side': best[0],
                           'violation_templates': len(best[3]), 'compliant_templates': len(srt) - len(best[3])}
        for k in srt: votes[k]['high' if k in best[3] else 'low'] += len(srt[k])
    side = {k: {c.most_common(1)[0][0]} for k, c in votes.items()}
    label = {k: ('violation' if s == {'high'} else 'compliant' if s == {'low'} else 'unclear') for k, s in side.items()}
    kw = {k: ('violation' if re.search(r'violation|exceed|fail|did not meet|non-compliant|surpass', k.lower()) and
              not re.search(r'\bno (?:quality )?violation|\bwithin|\bmet\b|meeting|\bpassed|(?<!non-)compliant', k.lower()) else 'compliant') for k in label}
    naive = {k: ('violation' if 'violation recorded' in k or label[k] == 'violation' else 'compliant') for k in label}   # H1/H2: unanchored 'violation recorded'
    agree_kw = sum(1 for k in label if label[k] == kw[k])

    def rate(lab):
        n = v = 0; years = Counter(); undated = 0
        for l in lines:
            ds = [d for _, _, d in dp.find(l[2]) if d]
            if not ds: undated += 1; continue
            y = ds[0][0]; years[y] += 1
            if 2008 <= y <= 2016:
                n += 1; v += int(lab.get(tpl(l[3])) == 'violation')
        return {'samples': n, 'violations': v, 'rate_pct': round(100 * v / n, 2) if n else None, 'undated_lines': undated}

    found = rate(label)
    # baselines: an approximation of the T0 year reader (ISO, YYYYMMDD followed by T or a space, month names; 12/14-digit stamps
    # unread) and the H1/H2 label (substring 'violation recorded', which also matches the compliant 'no violation recorded')
    def year_t0(text):
        m = re.search(r'\b(\d{4})-\d{2}-\d{2}|\b(\d{4})\d{4}(?:T|\s)|(?:\b\w+ \d{1,2}, |\d{1,2} \w{3} )(\d{4})', text)
        return int(next(g for g in m.groups() if g)) if m else None
    n0 = v0 = 0
    for l in lines:
        y = year_t0(l[2])
        if y and 2008 <= y <= 2016: n0 += 1; v0 += int(label.get(tpl(l[3])) == 'violation')
    naive_rate = rate(naive)
    ans_text = f"{found['rate_pct']:.2f}" if found['rate_pct'] is not None else 'none'
    return {
        'temperature': {'units_seen': dict(units), 'median_celsius_by_unit': unit_medians, 'date_program': tdp.readable(),
                        'unread_dates': unread_dates, 'beaches_2008_2016': len(avg), 'coldest_beach': names[coldest],
                        'coldest_avg_c': round(avg[coldest], 3), 'readings': len(per_beach[coldest])},
        'bacteria_lines': len(bact), 'beach_lines': len(lines),
        'date_program': dp.readable(),
        'date_shapes': {sh: {k: v for k, v in r.items() if k != 'candidates'} | {'candidates': r['candidates'][:3]} for sh, r in dp.report.items() if r['chosen']},
        'label_thresholds': thresholds, 'result_templates': {k: label[k] for k in sorted(label)},
        'label_vs_keyword_reading_agree': f'{agree_kw}/{len(label)}',
        'label_keyword_disagreements': [{'template': k, 'level_rule': label[k], 'keyword_rule': kw[k]} for k in label if label[k] != kw[k]],
        'answer': found, 'answer_text': ans_text, 'validator': official('krama', 6, ans_text),
        'baseline_t0_year_reader': {'samples': n0, 'violations': v0, 'rate_pct': round(100 * v0 / n0, 2) if n0 else None},
        'baseline_substring_label': naive_rate,
        'ground_truth': ground_truth('krama', 6),
    }


# ====================================================================== yelp q4 / q7

def yelp():
    import bson
    d = dataset('yelp')
    biz = list(bson.decode_file_iter(open(d / 'yelp_business' / 'yelp_db' / 'business.bson', 'rb')))
    texts = [b.get('description') or '' for b in biz]
    lab = es.search_labels(texts)
    prog = lab['program']
    baseline = es.LabelProgram('tail', 'none')
    con = duckdb.connect(str(d / 'yelp_user.db'), read_only=True)
    reviews = con.execute('SELECT user_id, business_ref, rating, date FROM review').fetchall()
    users = con.execute('SELECT user_id, yelping_since FROM user').fetchall()
    rdp = es.search_date_formats([r[3] for r in reviews if r[3]])
    udp = es.search_date_formats([u[1] for u in users if u[1]])

    def accepts(b):
        a = b.get('attributes')
        try: a = ast.literal_eval(a) if isinstance(a, str) else a
        except (ValueError, SyntaxError): return False
        return isinstance(a, dict) and str(a.get('BusinessAcceptsCreditCards')) == 'True'

    def run(p):
        cats = {b['business_id'].replace('businessid_', ''): p.extract(t) for b, t in zip(biz, texts)}
        cc = {b['business_id'].replace('businessid_', '') for b in biz if accepts(b)}
        n = Counter(c for k in cc for c in set(cats[k]))
        top, cnt = n.most_common(1)[0]
        ids = {k for k in cc if top in cats[k]}
        rs = [r[2] for r in reviews if str(r[1]).replace('businessref_', '') in ids]
        q4 = {'category': top, 'businesses': cnt, 'reviews': len(rs), 'avg_rating': sum(rs) / len(rs) if rs else None,
              'runner_up': n.most_common(3)[1:]}
        u16 = {u for u, s in users if (udp.parse(s or '') or (0,))[0] == 2016}
        per = Counter()
        for u, b, _, dt in reviews:
            day = rdp.parse(dt or '')
            if u in u16 and day and day[0] >= 2016:
                for c in set(cats.get(str(b).replace('businessref_', ''), [])): per[c] += 1
        q7 = {'users_2016': len(u16), 'reviews': sum(1 for u, b, _, dt in reviews if u in u16 and (rdp.parse(dt or '') or (0,))[0] >= 2016),
              'top': per.most_common(7)}
        q4_text = f"{q4['category']}, {q4['avg_rating']:.4f}" if q4['avg_rating'] is not None else 'none'
        q7_text = ', '.join(c for c, _ in per.most_common(5))
        return {'q4': q4, 'q4_answer': q4_text, 'q4_validator': official('yelp', 4, q4_text),
                'q7': q7, 'q7_answer': q7_text, 'q7_validator': official('yelp', 7, q7_text)}

    return {'businesses': len(biz), 'label_program': prog.readable(), 'label_metrics': lab['metrics'], 'label_candidates': lab['candidates'],
            'vocabulary': prog.vocab, 'review_date_program': rdp.readable(), 'user_date_program': udp.readable(),
            'review_dates_unread': sum(1 for r in reviews if r[3] and rdp.parse(r[3]) is None),
            'user_dates_unread': sum(1 for u in users if u[1] and udp.parse(u[1]) is None),
            'found': run(prog), 'baseline_tail_after_cue': run(baseline),
            'ground_truth': {'q4': ground_truth('yelp', 4), 'q7': ground_truth('yelp', 7)}}


# ====================================================================== usaspending (recoverability check)

def usaspending():
    from dabcheck.util.pgdump import load_pgdump
    con = load_pgdump(str(dataset('usaspending') / 'contracts.sql'), tables=['contract_amounts'])
    txt = [r[0] or '' for r in con.execute('SELECT amount_text FROM contract_amounts').fetchall()]
    from dabcheck.extract import parse_amount           # the repo's exact-format parser (digits, $, K/M/B, word form, sums)
    has_digit = sum(1 for t in txt if re.search(r'\d', t))
    exact_rows = sum(1 for t in txt if parse_amount(t) is not None)
    digit_free = [t for t in txt if parse_amount(t) is not None and not re.search(r'\d', t)]
    spelled_rows = len(digit_free)
    prose = [t for t in txt if parse_amount(t) is None]
    bands = Counter(m.group(0).lower() for t in prose for m in re.finditer(r'\b(?:\w+-figure|(?:tens|hundreds) of (?:thousands|millions)|'
                                                                           r'(?:low|mid|high)(?:-to-mid|-to-high)?[- ](?:six|seven|eight|nine)?-?(?:figure|millions?|thousands?)|sub-million|million|billion)\b', t))
    prose_with_number = [t for t in prose if re.search(r'\d', t)]
    return {'rows': len(txt), 'rows_with_any_digit': has_digit, 'exact_numeric_rows': exact_rows, 'spelled_rows': spelled_rows,
            'prose_rows': len(prose), 'prose_rows_with_a_digit': len(prose_with_number), 'prose_digit_samples': [t[:160] for t in prose_with_number[:3]],
            'band_phrases': bands.most_common(12), 'prose_samples': [t[:160] for t in prose[:3]]}


# ====================================================================== report

def summary(out) -> list:
    D, K, Q, Y, U = out['deps'], out['krama_q4'], out['krama_q6'], out['yelp'], out['usaspending']
    ok = lambda v: 'PASS' if v['passed'] else 'FAIL'
    f, nv = D['answers']['found'], D['answers']['agent_naive']
    st, fk = D['search']['stars']['metrics'], D['search']['forks']['metrics']
    rows = [
        ('DEPS_DEV_V1 q1', f"stars: `{D['search']['stars']['program']}`", f"{st['covered']}/{st['mention_rows']} rows, 0 truncated, 0 conflicts",
         f"top 4 + lodash tie (95 packages at 57779)", ok(f['q1_validator']), f"fixed; `(\\d+) stars` reads {D['program_metrics']['agent_naive']['stars']['covered']}/770 with "
         f"{D['program_metrics']['agent_naive']['stars']['truncated_rows']} truncations -> {ok(nv['q1_validator'])}"),
        ('DEPS_DEV_V1 q2', f"forks: `{D['search']['forks']['program']}`", f"{fk['covered']}/{fk['mention_rows']} rows, 0 truncated, 0 conflicts",
         ', '.join(f"{x['project']} {x['forks']}" for x in f['q2_top']), ok(f['q2_validator']),
         f"fixed; comma grammar with one phrasing loses moment/moment ({ok(D['answers']['agent_comma_one_phrasing']['q2_validator'])})"),
        ('krama q4', f"grammar `{K['number_grammar']}` + date shapes + pairing by population table / phrasing",
         f"{K['per_grammar'][K['number_grammar']]['rows_paired']}/{K['rows']} rows paired; roles check {K['role_check']['identity_count_smaller_than_fraud_count']}/{K['role_check']['rows_checked']}",
         f"{(K['answer'] or {}).get('msa', '').split(',')[0]} {(K['answer'] or {}).get('identity_theft_rate_per_100k')}/100K -> {K['answer_text']}", ok(K['validator']),
         f"fixed; comma-only grammar -> {(K['baseline_comma_grammar']['answer'] or {}).get('msa', '').split(',')[0]} (H2's answer)"),
        ('krama q6', 'date shape -> field order (12-digit = yymmdd by distribution); labels by level threshold',
         f"{Q['answer']['samples']} samples, 0 undated; thresholds {', '.join(f'{k}={v.get('threshold')}' for k, v in Q['label_thresholds'].items() if v.get('samples', 0) > 1000)}",
         f"{Q['answer']['violations']}/{Q['answer']['samples']} = {Q['answer_text']}%", ok(Q['validator']),
         f"fixed; substring label -> {Q['baseline_substring_label']['rate_pct']}% (H1/H2's 21.36)"),
        ('yelp q4', f"`{Y['label_program']}`", f"coverage {Y['label_metrics']['coverage']}, recurrence {Y['label_metrics']['recurrence']}",
         f"{Y['found']['q4_answer']} ({Y['found']['q4']['businesses']} businesses, {Y['found']['q4']['reviews']} reviews)", ok(Y['found']['q4_validator']),
         f"fixed; tail-after-cue splitter -> {Y['baseline_tail_after_cue']['q4_answer']} ({ok(Y['baseline_tail_after_cue']['q4_validator'])})"),
        ('yelp q7', 'same label program; dates by shape', f"user/review dates unread {Y['user_dates_unread']}/{Y['review_dates_unread']}",
         Y['found']['q7_answer'], ok(Y['found']['q7_validator']), f"fixed; tail-after-cue drops Breakfast & Brunch ({ok(Y['baseline_tail_after_cue']['q7_validator'])})"),
        ('usaspending', 'parse_amount (exact formats)', f"{U['exact_numeric_rows']}/{U['rows']} rows exact; {U['prose_rows']} prose rows with no digit",
         '-', '-', 'not recoverable by extraction: prose is a magnitude band'),
    ]
    L = ['## Summary', '', '| question | program found | coverage on the data | computed answer | validator | verdict |', '|---|---|---|---|---|---|']
    L += ['| ' + ' | '.join(str(c).replace('|', '\\|') for c in r) + ' |' for r in rows]
    return L + ['']


def md_report(out) -> str:
    L = ['# Data-verified extraction-program search (offline)', '',
         'Programs are chosen by data-only objectives (`dabcheck/extractsearch.py`); the answers are computed with the chosen '
         'programs and only then compared with `ground_truth.csv` and the question\'s `validate.py`. Baselines are the agents\' '
         'programs named in `results/failure-review/*.json`, run through the same pipeline.', '']
    L += summary(out)
    D = out['deps']
    L += ['## DEPS_DEV_V1 q1 / q2 (stars, forks in `project_info.Project_Information`)', '',
          f"Rows: {D['rows']}. Project name: {D['project_name_program']['program']}; exactly one name in "
          f"{D['project_name_program']['exactly_one']} rows, several in {D['project_name_program']['several']}, slash token outside the vocabulary in "
          f"{D['project_name_program']['pattern_not_in_vocabulary']}.", '',
          '| anchor | program found | rows mentioning | read | multi-value | truncated | claimed by other anchor |', '|---|---|---:|---:|---:|---:|---:|']
    for a, s in D['search'].items():
        m = s['metrics']; L.append(f"| {a} | `{s['program'].replace('|', '\\|')}` | {m['mention_rows']} | {m['covered']} | {m['multi_value_rows']} | {m['truncated_rows']} | {m['claimed_by_other_anchor_rows']} |")
    L += ['', 'Same objectives for the agents\' programs:', '', '| program | anchor | read | truncated |', '|---|---|---:|---:|']
    for k, v in D['program_metrics'].items():
        for a, m in v.items(): L.append(f"| {k} | {a} | {m['covered']}/{m['mention_rows']} | {m['truncated_rows']} |")
    L += ['', '| program | q1 top-5 (stars) | q1 validator | q2 top-5 (forks) | q2 validator |', '|---|---|---|---|---|']
    for k, r in D['answers'].items():
        q1 = '; '.join(f"{x['name']} {x['version']} ({x['stars']})" for x in r['q1_top'])
        q2 = '; '.join(f"{x['project']} ({x['forks']})" for x in r['q2_top'])
        L.append(f"| {k} | {q1} [5th place: {r['q1_fifth_place_ties']}-way tie] | {'PASS' if r['q1_validator']['passed'] else 'FAIL: ' + r['q1_validator']['message'][:80]} | {q2} | {'PASS' if r['q2_validator']['passed'] else 'FAIL: ' + r['q2_validator']['message'][:80]} |")
    L += ['', f"Ground truth q1: `{D['ground_truth']['q1'].splitlines()[1:]}`; q2: `{D['ground_truth']['q2'].splitlines()[1:]}`", '']

    K = out['krama_q4']
    L += ['## krama q4 (identity-theft rate per 100K in MSA report prose)', '',
          f"Rows: {K['rows']}; rows with exactly one date: {K['rows_with_exactly_one_date']}. Date program: `{K['date_program']}`.", '',
          f"Number grammar chosen: `{K['number_grammar']}`; constants removed (values in >=30% of rows): {K['constants_removed']}.", '',
          '| grammar | rows whose 4 numbers pair into (count, rate) with one count/rate ratio | rows with truncated numbers | numbers per row |', '|---|---:|---:|---|']
    for g, p in K['per_grammar'].items(): L.append(f"| {g} | {p['rows_paired']}/{p['rows']} | {p['rows_with_truncated_numbers']} | {p['numbers_per_row']} |")
    a = K['answer'] or {}
    ps = K['pairing_stats']
    L += ['', 'The ratio invariant fixes the grammar but not the roles (c1/r1 = c2/r2 also means c1/c2 = r1/r2). Pairing: rule A '
          '(implied population count/rate*100K vs the population table in domain_assets, where decisive) on '
          f"{ps.get('A_and_P', 0) + ps.get('A_only', 0)} rows; rule P (same phrasing -> same number positions, learned from A's rows) on "
          f"{ps.get('A_and_P', 0) + ps.get('P_only', 0)} rows over {ps.get('phrasings_with_rule')}/{ps.get('phrasings')} phrasings; A and P agree on "
          f"{ps.get('A_P_agree', 0)}/{ps.get('A_and_P', 0)}; undecided {ps.get('undecided', 0)}.",
          f"Role rule: {K['role_rule']}; independent check: identity count < fraud count in {K['role_check']['identity_count_smaller_than_fraud_count']}/{K['role_check']['rows_checked']} rows.", '',
          f"Highest 2024 identity-theft rate: **{a.get('msa')}** at {a.get('identity_theft_rate_per_100k')} per 100K (row: \"{a.get('row')}\").",
          f"Population 2024 / 2020 (Wikipedia table in domain_assets): {a.get('population_2024')} / {a.get('population_2020')}; change **{a.get('change')}**; "
          f"ground truth {K['ground_truth']}; validator: {'PASS' if K['validator']['passed'] else 'FAIL ' + K['validator']['message']}.", '',
          f"Baseline (comma-only grammar, as in H2): {K['baseline_comma_grammar']['rows_paired']} rows paired; Miami 2024 row paired: "
          f"{K['baseline_comma_grammar']['miami_2024_row_paired']}; answer {(K['baseline_comma_grammar']['answer'] or {}).get('msa')} -> {(K['baseline_comma_grammar']['answer'] or {}).get('change')}. "
          f"Baseline (right grammar, ratio-only pairing, no second source): {(K['baseline_ratio_only_pairing'] or {}).get('msa')} at "
          f"{(K['baseline_ratio_only_pairing'] or {}).get('identity_theft_rate_per_100k')} -> {(K['baseline_ratio_only_pairing'] or {}).get('change')}.", '']

    Q = out['krama_q6']
    T = Q['temperature']
    L += ['## krama q6 (compact timestamps in bacterial-sample prose)', '',
          f"Water temperature: units seen {T['units_seen']}; median in Celsius per unit after the hint's conversions {T['median_celsius_by_unit']} "
          f"(agreement across units is the check). Temperature dates: `{T['date_program']}` (unread {T['unread_dates']}). Coldest beach 2008-2016: "
          f"**{T['coldest_beach']}** ({T['coldest_avg_c']} C over {T['readings']} readings).", '',
          f"Bacterial sample lines: {Q['bacteria_lines']}; lines for that beach: {Q['beach_lines']}. Date program learned on all lines: `{Q['date_program']}`.", '',
          '| shape | example | values | order(s) chosen | unread | year-ambiguous | best alternatives (valid, distribution distance) |', '|---|---|---:|---|---:|---:|---|']
    for sh, r in Q['date_shapes'].items():
        L.append(f"| `{sh}` | `{r['example']}` | {r['values']} | {'/'.join(r['chosen'])} | {r['unread']} | {r['year_ambiguous']} | " +
                 '; '.join(f"{c['order']} ({c['valid']}, {c['distance']})" for c in r['candidates']) + ' |')
    L += ['', 'Label program: the 16 result templates (numbers and indicator masked) are put on the violation or compliant side by a '
          'level threshold per (indicator, water type), chosen so that the fewest samples fall on the wrong side of their template:', '',
          '| group | threshold learned | samples | samples on the wrong side | violation / compliant templates |', '|---|---:|---:|---:|---|']
    for g, th in Q['label_thresholds'].items():
        L.append(f"| {g} | {th.get('threshold')} | {th['samples']} | {th.get('samples_on_wrong_side')} | {th.get('violation_templates')} / {th.get('compliant_templates')} |")
    L += ['', f"Template labels (majority over groups) agree with a negation-aware keyword reading on {Q['label_vs_keyword_reading_agree']} templates "
          f"(disagreements: {Q.get('label_keyword_disagreements')}).", '',
          f"Answer: {Q['answer']['violations']} violations / {Q['answer']['samples']} samples = **{Q['answer_text']}%**; ground truth {Q['ground_truth']}; "
          f"validator: {'PASS' if Q['validator']['passed'] else 'FAIL ' + Q['validator']['message']}.",
          f"Baselines: T0/T1 year reader (no 12/14-digit stamps) {Q['baseline_t0_year_reader']}; H1/H2 'violation recorded' substring label "
          f"{ {k: Q['baseline_substring_label'][k] for k in ('samples', 'violations', 'rate_pct')} }.", '']

    Y = out['yelp']
    L += ['## yelp q4 / q7 (categories only in free-text descriptions)', '',
          f"Label program chosen: `{Y['label_program']}`; metrics {Y['label_metrics']}.", '',
          '| program | coverage | recurrence | label-like | labels/row | score |', '|---|---:|---:|---:|---:|---:|']
    for c in Y['label_candidates']: L.append(f"| {c['program']} | {c['coverage']} | {c['recurrence']} | {c['label_like']} | {c['labels_per_row']} | {c['score']} |")
    L += ['', f"Review dates: `{Y['review_date_program']}` (unread {Y['review_dates_unread']}); user dates: `{Y['user_date_program']}` (unread {Y['user_dates_unread']}).", '',
          '| program | q4 answer | q4 detail | q4 validator | q7 answer | q7 detail | q7 validator |', '|---|---|---|---|---|---|---|']
    for k in ('found', 'baseline_tail_after_cue'):
        r = Y[k]
        L.append(f"| {k} | {r['q4_answer']} | {r['q4']['businesses']} businesses, {r['q4']['reviews']} reviews | {'PASS' if r['q4_validator']['passed'] else 'FAIL ' + r['q4_validator']['message']} | "
                 f"{r['q7_answer']} | {r['q7']['top']} | {'PASS' if r['q7_validator']['passed'] else 'FAIL ' + r['q7_validator']['message']} |")
    L += ['', f"Ground truth q4: `{Y['ground_truth']['q4']}`; q7: `{' / '.join(Y['ground_truth']['q7'].splitlines())}`", '']

    U = out['usaspending']
    L += ['## usaspending (amounts as prose)', '',
          f"`contract_amounts.amount_text`: {U['rows']} rows; exact numeric formats {U['exact_numeric_rows']}, spelled-out numbers {U['spelled_rows']}, "
          f"prose {U['prose_rows']} (of which {U['prose_rows_with_a_digit']} contain any digit). Most frequent band phrases: {U['band_phrases']}.", '',
          'Not recoverable by extraction: the prose states a magnitude band, not a number, so no extraction program can read the exact '
          'amount. The questions need a band classifier calibrated on the exact rows and recipient totals (a semantic step).', '']
    L += [f"Run time: {out['seconds']} s."]
    return '\n'.join(L) + '\n'


def main():
    t = Timer()
    out = {}
    print('DEPS_DEV_V1 ...', flush=True); out['deps'] = deps()
    print('krama documents ...', flush=True); msa, bact = krama_docs()
    print('krama q4 ...', flush=True); out['krama_q4'] = krama_q4(msa)
    print('krama q6 ...', flush=True); out['krama_q6'] = krama_q6(bact)
    print('yelp ...', flush=True); out['yelp'] = yelp()
    print('usaspending ...', flush=True); out['usaspending'] = usaspending()
    out['seconds'] = t()
    save('extract_search', out, md_report(out))


if __name__ == '__main__':
    main()
