"""Generic (dataset-agnostic) extraction: development re-run and held-out evaluation.

`dabcheck.extractprofile.profile_dataset(name)` sees only a dataset name: it finds the text columns worth parsing and
derives columns from them (FROZEN parameters, fixed on the development datasets before any held-out dataset was run).
This script then
  1. re-answers the development questions (DEPS_DEV_V1 q1/q2, krama q4/q6, yelp q4/q7) using only the profile's derived
     fields (the question code picks a field by the question's own words and applies the field's program to every row);
  2. profiles every held-out dataset with the frozen version, lists the parsed columns, programs and invariant scores,
     and answers the held-out questions that depend on a parsed column, checked with the question's validate.py.
Ground truth is read only by `official` / `ground_truth`, after an answer is computed.

Run:  ~/venvs/dab/bin/python experiments/exp_extract_generic.py [dev|heldout|all] [dataset ...]
Writes experiments/results/extract_search_heldout.{json,md}.
"""
from __future__ import annotations
import ast, json, re, sqlite3, sys, time
from collections import Counter, defaultdict
from pathlib import Path

import duckdb

from common import DAB, RESULTS, Timer
from dabcheck import extractsearch as es
from dabcheck import extractprofile as xp

DEV = ['DEPS_DEV_V1', 'krama', 'yelp', 'cve', 'usaspending']
HELDOUT = ['GITHUB_REPOS', 'PANCANCER_ATLAS', 'PATENTS', 'agnews', 'bookreview', 'civic_unstructured', 'crmarenapro',
           'googlelocal', 'imdb', 'music_brainz_20k', 'stockindex', 'stockmarket']


def official(ds: str, q: int, answer: str):
    import importlib.util
    if str(DAB) not in sys.path: sys.path.append(str(DAB))          # some validators import DAB's common_scaffold
    p = DAB / f'query_{ds}' / f'query{q}' / 'validate.py'
    spec = importlib.util.spec_from_file_location(f'val_{ds}_{q}', p); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    ok, msg = mod.validate(answer)
    return {'passed': bool(ok), 'message': str(msg)[:300]}


def ground_truth(ds: str, q: int) -> str:
    return (DAB / f'query_{ds}' / f'query{q}' / 'ground_truth.csv').read_text(encoding='utf-8-sig').strip()


def fold(s) -> str:
    return re.sub(r'[^a-z0-9]', '', str(s or '').lower())


def pick(profile, kind, *, table=None, column=None, anchor=None, accepted=True):
    """The derived field the question's words point to (by table / column / anchor stem)."""
    for f in profile['fields']:
        if f['kind'] != kind or (accepted and not f.get('accepted')): continue
        if table and not f['table'].endswith(table): continue
        if column and f['column'] != column: continue
        if anchor and es.word_stem(anchor) != f.get('anchor'): continue
        return f
    return None


def full_column(profile, table_suffix, column):
    t = next(t for t in profile['tables'] if t.name.endswith(table_suffix))
    return xp._all_values(t, column) if not t.complete else t.col(column)


def sql_rows(path, sql, kind='sqlite'):
    if kind == 'sqlite':
        con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        try: return con.execute(sql).fetchall()
        finally: con.close()
    con = duckdb.connect(str(path), read_only=True)
    try: return con.execute(sql).fetchall()
    finally: con.close()


# ====================================================================== development questions

def dev_deps(P):
    d = DAB / 'query_DEPS_DEV_V1' / 'query_dataset'
    star, fork = pick(P, 'numeric', column='Project_Information', anchor='star'), pick(P, 'numeric', column='Project_Information', anchor='forks')
    link = next((l for l in P['links'] if l['kind'] == 'mention' and l['from'].endswith('Project_Information')), None)
    out = {'fields': {'star': star and star['readable'], 'fork': fork and fork['readable'], 'name_link': link and {k: v for k, v in link.items() if k != 'vocabulary'}}}
    if not (star and fork and link): out['verdict'] = 'lost: a needed field was not derived'; return out
    info = sql_rows(d / 'project_query.db', 'SELECT Project_Information, Licenses FROM project_info', 'duckdb')
    names = es.vocab_lookup([r[0] or '' for r in info], link['vocabulary'], re.compile(r'\S+'))['names']
    tab = {}
    for n, (txt, lic) in zip(names, info):
        if n: tab.setdefault(n, (star['program'].extract(txt or ''), fork['program'].extract(txt or ''), lic))
    ppv = defaultdict(set)
    for n, v, p in sql_rows(d / 'project_query.db', "SELECT Name, Version, ProjectName FROM project_packageversion WHERE System='NPM'", 'duckdb'):
        ppv[(n, v)].add(p)
    rel = sql_rows(d / 'package_query.db', "SELECT Name, Version, json_extract(VersionInfo,'$.Ordinal') FROM packageinfo WHERE System='NPM' AND json_extract(VersionInfo,'$.IsRelease')=1")
    latest = {}
    for n, v, o in rel:
        if n not in latest or (o or 0) > latest[n][1]: latest[n] = (v, o or 0)
    pk = []
    for n, (v, _) in latest.items():
        st = [tab[p][0] for p in ppv.get((n, v), ()) if p in tab and tab[p][0] is not None]
        if st: pk.append((max(st), n, v))
    pk.sort(key=lambda x: (-x[0], x[1])); cut = pk[4][0]
    above = [p for p in pk if p[0] > cut]; tied = [p for p in pk if p[0] == cut]
    q1 = '\n'.join(f'{n} {v} ({s} stars)' for s, n, v in above + tied[:5 - len(above)])
    rp = {(n, v) for n, v, _ in rel}; projs = {}
    for (n, v), ps in ppv.items():
        if (n, v) not in rp: continue
        for p in ps:
            if p in tab and tab[p][1] is not None and '"MIT"' in (tab[p][2] or ''): projs.setdefault(p, (tab[p][1], v))
    top2 = sorted(projs.items(), key=lambda kv: (-kv[1][0], kv[0]))[:5]
    q2 = '\n'.join(f'{p} {v} {f}' for p, (f, v) in top2)
    out.update({'q1': {'answer': q1, 'validator': official('DEPS_DEV_V1', 1, q1)}, 'q2': {'answer': q2, 'validator': official('DEPS_DEV_V1', 2, q2)}})
    return out


def dev_krama(P):
    out = {}
    # ---- q4: (count, rate) records cross-validated with a linked population table
    rr = next((f for f in P['fields'] if f['kind'] == 'ratio_records' and f.get('accepted')), None)
    if rr is None or not rr['crossval']['link']:
        out['q4'] = {'verdict': 'lost: no cross-validated (count, rate) records'}
    else:
        t = P['by_name'][rr['table']]; cv = rr['crossval']
        dprog = rr['date_program']
        keycol = cv['link']['from'][len(t.name) + 1:]
        uname, ucol = cv['link']['to'].rsplit('.', 1); u = P['by_name'][uname]
        c24 = next(c for c in u.columns if '2024' in c); c20 = next(c for c in u.columns if '2020' in c)
        rate, na, nb = es.link_rate([str(v) for v in t.col(keycol)], [str(v) for v in u.col(ucol)])
        pop = {nb(r[u.columns.index(ucol)]): (int(str(r[u.columns.index(c24)]).replace(',', '')), int(str(r[u.columns.index(c20)]).replace(',', ''))) for r in u.rows
               if re.fullmatch(r'[\d,]+', str(r[u.columns.index(c24)])) and re.fullmatch(r'[\d,]+', str(r[u.columns.index(c20)]))}
        best = None; checked = agree = 0
        for k, txt, ch in zip(t.col(keycol), t.col(rr['column']), cv['chosen']):
            if not ch: continue
            low = txt.lower(); i_f, i_i = low.find('fraud'), low.find('identity')      # the question's words name the pair
            role = 1 if 0 <= i_f < i_i else 0 if 0 <= i_i < i_f else None
            if role is None: continue
            checked += 1; agree += int(ch['pairs'][role][0] < ch['pairs'][1 - role][0])
            ds = [d for _, _, d in dprog.find(txt) if d]
            if ds and ds[0][0] == 2024 and (best is None or ch['pairs'][role][1] > best[0]): best = (ch['pairs'][role][1], k)
        p = pop.get(na(best[1])) if best else None
        ans = str(p[0] - p[1]) if p else 'none'
        out['q4'] = {'records': rr['readable'], 'crossval': {k: v for k, v in cv.items() if k not in ('chosen', 'records')},
                     'role_check': f'{agree}/{checked}', 'msa': best and best[1], 'rate': best and best[0], 'answer': ans,
                     'validator': official('krama', 4, ans)}
    # ---- q6: temperature (date + quantity fields), sample dates in prose, labels from a learned level threshold
    tdate = pick(P, 'date', table='beach_water_temperature', column='sample_date'); tq = pick(P, 'quantity', table='beach_water_temperature', column='water_temp')
    loc_date = pick(P, 'embedded_date', column='Location'); lev = pick(P, 'level_labels', column='Result')
    out['q6_fields'] = {'sample_date': tdate and tdate['readable'], 'water_temp': tq and tq['readable'], 'Location dates': loc_date and loc_date['readable'],
                        'Result levels': lev and {k: v for k, v in lev['metrics'].items() if k != 'candidates'}}
    if not (tdate and tq and loc_date and lev):
        out['q6'] = {'verdict': 'lost: a needed field was not derived'}; return out
    temp = sql_rows(DAB / 'query_krama' / 'query_dataset' / 'us_geo.db', 'SELECT beach_name, sample_date, water_temp FROM beach_water_temperature')
    per = defaultdict(list); names = {}
    for b, sd, wt in temp:
        d = xp.parse_date_value(tdate['program'], sd); c = tq['program'].extract(wt)
        if d and c is not None and 2008 <= d[0] <= 2016: per[fold(b)].append(c); names.setdefault(fold(b), b)
    cold = min(per, key=lambda k: sum(per[k]) / len(per[k]))
    bt = next(t for t in P['tables'] if 'Location' in t.columns and 'Result' in t.columns)
    il, ir = bt.columns.index('Location'), bt.columns.index('Result')
    n = v = undated = 0
    for r in bt.rows:
        if cold not in fold(r[il]): continue
        ds = [d for _, _, d in loc_date['program'].find(r[il]) if d]
        if not ds: undated += 1; continue
        if 2008 <= ds[0][0] <= 2016:
            n += 1; v += int(lev['program'].get(es._mask(r[ir])) == 'high')
    ans = f'{100 * v / n:.2f}' if n else 'none'
    out['q6'] = {'coldest_beach': names[cold], 'samples': n, 'high_level_samples': v, 'undated': undated, 'answer': ans,
                 'validator': official('krama', 6, ans)}
    return out


def dev_yelp(P):
    import bson
    lab = pick(P, 'labels', column='description'); rd = pick(P, 'date', table='review', column='date'); ud = pick(P, 'date', table='user', column='yelping_since')
    out = {'fields': {'labels': lab and lab['readable'], 'review.date': rd and rd['readable'], 'user.yelping_since': ud and ud['readable']}}
    if not (lab and rd and ud): out['verdict'] = 'lost'; return out
    d = DAB / 'query_yelp' / 'query_dataset'
    biz = list(bson.decode_file_iter(open(d / 'yelp_business' / 'yelp_db' / 'business.bson', 'rb')))
    cats = {b['business_id'].replace('businessid_', ''): lab['program'].extract(b.get('description') or '') for b in biz}

    def accepts(b):
        a = b.get('attributes')
        try: a = ast.literal_eval(a) if isinstance(a, str) else a
        except (ValueError, SyntaxError): return False
        return isinstance(a, dict) and str(a.get('BusinessAcceptsCreditCards')) == 'True'
    cc = {b['business_id'].replace('businessid_', '') for b in biz if accepts(b)}
    cnt = Counter(c for k in cc for c in set(cats[k])); top = cnt.most_common(1)[0][0]
    reviews = sql_rows(d / 'yelp_user.db', 'SELECT user_id, business_ref, rating, date FROM review', 'duckdb')
    rs = [r[2] for r in reviews if str(r[1]).replace('businessref_', '') in {k for k in cc if top in cats[k]}]
    q4 = f'{top}, {sum(rs) / len(rs):.4f}'
    users = sql_rows(d / 'yelp_user.db', 'SELECT user_id, yelping_since FROM user', 'duckdb')
    u16 = {u for u, s in users if (xp.parse_date_value(ud['program'], s) or (0,))[0] == 2016}
    per = Counter()
    for u, b, _, dt in reviews:
        day = xp.parse_date_value(rd['program'], dt)
        if u in u16 and day and day[0] >= 2016:
            for c in set(cats.get(str(b).replace('businessref_', ''), [])): per[c] += 1
    q7 = ', '.join(c for c, _ in per.most_common(5))
    out.update({'q4': {'answer': q4, 'validator': official('yelp', 4, q4)}, 'q7': {'answer': q7, 'top7': per.most_common(7), 'validator': official('yelp', 7, q7)}})
    return out


DEV_QUESTIONS = {'DEPS_DEV_V1': dev_deps, 'krama': dev_krama, 'yelp': dev_yelp}


# ====================================================================== held-out questions (filled in below)

def _languages(P, repos):
    """Language -> bytes for the given repositories, read with the profile's keyed field on languages.language_description."""
    f = pick(P, 'keyed_numeric', table='languages', column='language_description')
    if f is None: return None, None
    path = DAB / 'query_GITHUB_REPOS' / 'query_dataset' / 'repo_metadata.db'
    con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    con.execute('CREATE TEMP TABLE want(r TEXT)'); con.executemany('INSERT INTO want VALUES (?)', [(r,) for r in repos])
    rows = con.execute('SELECT repo_name, language_description FROM languages WHERE repo_name IN (SELECT r FROM want)').fetchall()
    lic = dict(con.execute('SELECT repo_name, license FROM licenses WHERE repo_name IN (SELECT r FROM want)').fetchall())
    con.close()
    out = {}
    for r, d in rows: out.setdefault(r, {}).update(f['program'].extract(d or ''))
    return out, lic


def heldout_github(P):
    d = DAB / 'query_GITHUB_REPOS' / 'query_dataset'
    copies = pick(P, 'numeric', table='contents', column='repo_data_description', anchor='times')
    binary = next((f for f in P['fields'] if f['kind'] == 'flag' and f['column'] == 'repo_data_description' and f['program'].flag == 'binary' and f.get('accepted')), None)
    lang_f = pick(P, 'keyed_numeric', table='languages', column='language_description')
    out = {'fields': {'languages': lang_f and lang_f['readable'], 'copies': copies and copies['readable'], 'binary': binary and binary['readable']}}
    commits = sql_rows(d / 'repo_artifacts.db', 'SELECT repo_name, message FROM commits', 'duckdb')
    contents = sql_rows(d / 'repo_artifacts.db', 'SELECT id, sample_repo_name, sample_path, repo_data_description, content FROM contents', 'duckdb')
    # second version of the question code (after the first, without it, failed q1/q2): a file is identified through the
    # files table (id -> repo_name, path), as q2 states; the extraction programs are unchanged
    joined = sql_rows(d / 'repo_artifacts.db', 'SELECT c.id, f.repo_name, f.path, c.repo_data_description, c.content FROM contents c JOIN files f ON f.id = c.id', 'duckdb')
    repos = {r for r, _ in commits} | {r for _, r, _, _, _ in contents} | {r for _, r, _, _, _ in joined}
    langs, lic = _languages(P, repos)
    if langs is None: out['verdict'] = 'lost: languages not parsed'; return out
    main = {r: max(v, key=v.get) for r, v in langs.items() if v}
    # q1: README.md of repositories that do not use Python, share mentioning copyright
    for tag, src in (('first_version_contents_only', contents), ('files_join', joined)):
        rd = [(r, c) for _, r, p, _, c in src if p and p.split('/')[-1] == 'README.md' and r in langs and 'Python' not in langs[r]]
        k = sum(1 for _, c in rd if c and 'copyright' in c.lower())
        q1 = f'{k}/{len(rd)} = {k / len(rd):.4f}' if rd else 'none'
        out['q1' if tag == 'files_join' else 'q1_' + tag] = {'readmes': len(rd), 'with_copyright': k, 'answer': q1, 'validator': official('GITHUB_REPOS', 1, q1)}
    # q2: most frequently copied non-binary .swift file, in a repository with Swift code
    if copies and binary:
        for tag, src in (('first_version_contents_only', contents), ('files_join', joined)):
            cand = []
            for i, r, p, desc, _ in src:
                if p and p.endswith('.swift') and binary['program'].extract(desc) is False and 'Swift' in langs.get(r, {}):
                    cand.append((copies['program'].extract(desc) or 0, r, p, i))
            cand.sort(reverse=True)
            q2 = f'{cand[0][1]} ({cand[0][2]}, copied {cand[0][0]} times)' if cand else 'none'
            out['q2' if tag == 'files_join' else 'q2_' + tag] = {'top3': cand[:3], 'answer': q2, 'validator': official('GITHUB_REPOS', 2, q2)}
    else:
        out['q2'] = {'verdict': 'lost: copies or binary flag not derived'}
    # q3: commit messages in Shell + Apache-2.0 repositories
    shell = {r for r, v in langs.items() if 'Shell' in v and str(lic.get(r, '')).lower() == 'apache-2.0'}
    n3 = sum(1 for r, m in commits if r in shell and m and len(m) < 1000 and not m.lower().startswith(('merge', 'update', 'test')))
    out['q3'] = {'repos': len(shell), 'answer': str(n3), 'validator': official('GITHUB_REPOS', 3, str(n3))}
    # q4: top five repositories by commits whose main language is not Python
    cnt = Counter(r for r, _ in commits)
    top = [(r, n) for r, n in cnt.most_common() if r in main and main[r] != 'Python'][:5]
    q4 = '\n'.join(f'{r} {n}' for r, n in top)
    out['q4'] = {'top': top, 'main_language': {r: main.get(r) for r, _ in cnt.most_common(8)}, 'answer': q4, 'validator': official('GITHUB_REPOS', 4, q4)}
    return out


def _num_suffix(x):
    m = re.search(r'(\d+)\s*$', str(x or '')); return m.group(1) if m else None


def books_rows(d):
    from dabcheck.util.pgdump import load_pgdump
    return load_pgdump(str(d / 'books_info.sql')).execute('SELECT book_id, title, categories, details FROM books_info').fetchall()


def reviews_by_book(d):
    by_book = defaultdict(list)
    for pid, r, t in sql_rows(d / 'review_query.db', 'SELECT purchase_id, rating, review_time FROM review'): by_book[_num_suffix(pid)].append((float(r), t))
    return by_book


def _bookreview_q1(books, by_book, field, note=''):
    dec = defaultdict(list); nbooks = Counter(); undated = 0
    for bid, title, cats, det in books:
        ds = [x for _, _, x in field['program'].find(det or '') if x]
        rs = by_book.get(_num_suffix(bid))
        if not rs: continue
        if not ds: undated += 1; continue
        k = ds[0][0] // 10 * 10; nbooks[k] += 1; dec[k] += [r for r, _ in rs]
    ok = {k: sum(v) / len(v) for k, v in dec.items() if nbooks[k] >= 10}
    best = max(ok, key=ok.get) if ok else None
    q1 = f'{best}s' if best else 'none'
    return {'per_decade': {k: (round(v, 4), nbooks[k]) for k, v in sorted(ok.items())}, 'rated_books_without_date': undated,
            'answer': q1, 'validator': official('bookreview', 1, q1), 'note': note}


def heldout_bookreview(P):
    from dabcheck.util.pgdump import load_pgdump
    d = DAB / 'query_bookreview' / 'query_dataset'
    pub = pick(P, 'embedded_date', column='details'); rt = pick(P, 'date', table='review', column='review_time')
    out = {'fields': {'details dates': pub and pub['readable'], 'review_time': rt and rt['readable']}}
    if pub is None:                     # post-hoc diagnostic, not a frozen-version result: the rejected field's program
        rej = pick(P, 'embedded_date', column='details', accepted=False)
        if rej is not None:
            out['q1_post_hoc_with_rejected_field'] = _bookreview_q1(books_rows(d), reviews_by_book(d), rej, 'post-hoc: field was rejected by the frozen version')
    con = load_pgdump(str(d / 'books_info.sql'))
    books = con.execute('SELECT book_id, title, categories, details FROM books_info').fetchall()
    reviews = sql_rows(d / 'review_query.db', 'SELECT purchase_id, rating, review_time FROM review')
    by_book = defaultdict(list)
    for pid, r, t in reviews: by_book[_num_suffix(pid)].append((float(r), t))
    if pub:
        out['q1'] = _bookreview_q1(books, by_book, pub)
    else:
        out['q1'] = {'verdict': 'lost: no publication date derived from details'}
    if rt:
        res = []
        for bid, title, cats, det in books:
            if "Children's Books" not in (cats or ''): continue
            rs = [r for r, t in by_book.get(_num_suffix(bid), []) if (xp.parse_date_value(rt['program'], t) or (0,))[0] >= 2020]
            if rs and sum(rs) / len(rs) >= 4.5: res.append(title)
        q3 = '\n'.join(res)
        out['q3'] = {'answer': q3, 'validator': official('bookreview', 3, q3)}
    out['q2'] = {'verdict': 'not attempted: needs the book language ("written in English"), which no generic field derives'}
    return out


def heldout_googlelocal(P):
    from dabcheck.util.pgdump import load_pgdump
    d = DAB / 'query_googlelocal' / 'query_dataset'
    rt = pick(P, 'date', table='review', column='time')
    out = {'fields': {'review.time': rt and rt['readable']}}
    if not rt: out['q4'] = {'verdict': 'lost: review.time not derived'}; return out
    names = dict((g, n) for n, g in load_pgdump(str(d / 'business_description.sql')).execute('SELECT name, gmap_id FROM business_description').fetchall())
    cnt = Counter()
    for g, r, t in sql_rows(d / 'review_query.db', 'SELECT gmap_id, rating, time FROM review'):
        day = xp.parse_date_value(rt['program'], t)
        if day and day[0] == 2019 and float(r) >= 4.5: cnt[g] += 1
    top = [(names.get(g, g), n) for g, n in cnt.most_common(3)]
    q4 = '\n'.join(f'{a}, {n}' for a, n in top)
    out['q4'] = {'answer': q4, 'validator': official('googlelocal', 4, q4)}
    out['q1-q3'] = {'verdict': 'not attempted: need location / business type read from description semantics or the hours JSON, not a derived field'}
    return out


HELDOUT_QUESTIONS = {'GITHUB_REPOS': heldout_github, 'bookreview': heldout_bookreview, 'googlelocal': heldout_googlelocal}


# ====================================================================== driver

def run(names, log=print):
    out = {}
    for ds in names:
        t = time.time()
        log(f'== {ds}')
        try: P = xp.profile_dataset(ds, DAB, log=lambda *a: None)
        except Exception as e:
            import traceback
            out[ds] = {'dataset': ds, 'error': f'{type(e).__name__}: {e}', 'trace': traceback.format_exc()[-1500:], 'fields': [], 'links': [],
                       'notes': [f'profile failed: {type(e).__name__}'], 'column_kinds': {}, 'tables': []}
            log(f'   profile failed: {e}'); continue
        rep = xp.report(P); rep['seconds'] = round(time.time() - t, 1)
        q = DEV_QUESTIONS.get(ds) or HELDOUT_QUESTIONS.get(ds)
        if q:
            try: rep['questions'] = q(P)
            except Exception as e:
                import traceback; rep['questions'] = {'error': f'{type(e).__name__}: {e}', 'trace': traceback.format_exc()[-1500:]}
        out[ds] = rep
        log(f'   {rep["seconds"]} s; fields accepted: {sum(1 for f in rep["fields"] if f.get("accepted"))}/{len(rep["fields"])}')
    return out


# ====================================================================== report assembly

def _cell(x) -> str:
    return str(x).replace('|', '\\|').replace('\n', ' ')


VERDICT = """## Verdict (written after the runs; the numbers are in the tables below)

- **Development, generic version: 6/6 still pass** (DEPS q1/q2, krama q4/q6, yelp q4/q7). Nothing was lost, but this is not
  evidence of generalization: the FROZEN parameters were fixed on these datasets. The krama-specific steps are now generic and
  found their inputs without being told: the (count, rate) records link by name (rate 0.905, after dropping boilerplate words)
  to the population table inside an HTML blob and are cross-validated on its numeric columns. The level-threshold labeller
  picked the grouping enterococci|coli x fresh|marine by itself; the learned E. coli threshold is 228.2, against the 235 of
  the question-specific version.
- **Held-out, frozen version (extraction code and parameters fixed before the run; two crash fixes during the run, no
  parameter changes):** 7 held-out questions depend on a column the profile parses (GITHUB_REPOS q1-q4, bookreview q1/q3,
  googlelocal q4).
  - 4 pass with the first question code: GITHUB q3/q4, bookreview q3, googlelocal q4.
  - GITHUB q1/q2 failed with the first question code. They pass after the question code joins contents to the files table,
    as q2 says. The extraction programs did not change. This fix was made after seeing the validator, so these are not
    blind passes.
  - bookreview q1 is **lost**. The frozen version rejected the publication-date field of `details`: decimals such as '5.39 x
    0.71' were counted as unread date tokens (189/680 read). That is a bug in the acceptance metric. Used post hoc, the
    rejected field's program gives 2020s (PASS), but that is not counted.
- **What transferred:** anchor discovery and joint template search, keyed name/value lists, polar flags, quantity units, and
  mixed-format date fields. All found the right fields on GITHUB_REPOS (language bytes, copies, binary) and the right
  mixed-format date columns on googlelocal and stockindex.
- **What did not transfer:**
  - Acceptance lets wrong fields through: numbers inside identifiers ('uuid 61' from '61feee94-...' in PANCANCER), comma
    runs of names accepted as label lists (crmarenapro, usaspending, krama MSA names), and level labels on an ID column
    (crmarenapro Product2).
  - Nothing was parsed in civic_unstructured: its 19 agenda documents are below the 20-row minimum and contain no tables.
  - The ratio-record and level-label steps never fired on a held-out dataset, so they remain tested only on krama.
- **The held-out questions labelled E1/E2/E5 in the failure review could not be tested.** music_brainz q1 is fuzzy entity
  resolution, not extraction. PATENTS data is not downloaded (git-lfs pointer, 5.4 GB db missing).
- **Overall:** partial generalization. The extraction programs generalize to new phrasings and formats. The field
  acceptance rules do not, and they need a stronger check of what counts as a number or a label."""


def assemble(parts_dir=None):
    parts_dir = Path(parts_dir or Path.home() / 'dab-live' / 'extract_generic')
    res = {}
    for p in sorted(parts_dir.glob('*.json'), key=lambda q: q.stat().st_mtime):      # later runs win
        for k, v in json.loads(p.read_text()).items():
            if k not in res or res[k].get('error') or not v.get('error'): res[k] = v     # a later successful run wins
    out = {'frozen_parameters': {k: v for k, v in xp.FROZEN.items()}, 'development': {k: res[k] for k in DEV if k in res},
           'heldout': {k: res[k] for k in HELDOUT if k in res}}
    (RESULTS / 'extract_search_heldout.json').write_text(json.dumps(out, indent=1, default=str) + '\n')
    L = ['# Generic extraction profile: development re-run and held-out datasets', '',
         'One dataset-agnostic profile (`dabcheck/extractprofile.py`, parameters in `FROZEN`, fixed on the development datasets '
         'before any held-out dataset was profiled) derives columns from every text column worth parsing. Question code only picks '
         'a derived field by the question\'s own words and applies its program to all rows; answers are checked with validate.py.', '']
    L += ['## Questions answered with the generic fields', '', '| split | dataset | question | answer | validator | note |', '|---|---|---|---|---|---|']
    for split, block in (('dev', out['development']), ('held-out', out['heldout'])):
        for ds, r in block.items():
            for qk, qv in (r.get('questions') or {}).items():
                if not isinstance(qv, dict) or not (qv.get('validator') or qv.get('verdict')): continue
                v = qv.get('validator')
                L.append(f"| {split} | {ds} | {qk} | {_cell(str(qv.get('answer', '-'))[:140])} | {('PASS' if v['passed'] else 'FAIL: ' + _cell(v['message'][:90])) if v else '-'} | {_cell(qv.get('verdict', ''))} |")
    L += ['']
    L += ['## Fields per dataset', '', '| split | dataset | columns by kind | accepted derived fields | rejected | notes |', '|---|---|---|---|---|---|']
    for split, block in (('dev', out['development']), ('held-out', out['heldout'])):
        for ds, r in block.items():
            acc = [f"{f['table'].split('.')[-1][:40]}.{f['column']}: {f['kind']}{'(' + f['anchor'] + ')' if f.get('anchor') else ''}" for f in r['fields'] if f.get('accepted')]
            rej = [f"{f['column']}: {f['kind']}{'(' + f['anchor'] + ')' if f.get('anchor') else ''}" for f in r['fields'] if not f.get('accepted')]
            if len(acc) > 12: acc = [f'{n} x {k}' for k, n in Counter(a.split('.', 1)[-1] for a in acc).most_common(4)]
            L.append(f"| {split} | {ds} | {_cell(r['column_kinds'])} | {_cell('; '.join(acc) or '-')} | {_cell('; '.join(rej) or '-')} | {_cell('; '.join(r['notes']) or '')} |")
    L += ['']
    for split, block in (('Development', out['development']), ('Held-out', out['heldout'])):
        L += [f'## {split} datasets in detail', '']
        for ds, r in block.items():
            L += [f'### {ds}', '']
            if r.get('error'): L.append(f"- profile failed: {_cell(r['error'])}")
            if len(r['fields']) > 40:
                c = Counter((f['kind'], f['column'], f.get('readable', ''), bool(f.get('accepted'))) for f in r['fields'])
                L += [f"- {n} x {'ACCEPTED' if a else 'rejected'} {k} on column `{col}`: `{_cell(rd)}`" for (k, col, rd, a), n in c.most_common(10)]
            for f in (r['fields'] if len(r['fields']) <= 40 else []):
                m = {k: v for k, v in (f.get('metrics') or {}).items() if k not in ('shapes', 'candidates', 'per_grammar', 'unread_samples', 'conflict_samples', 'top_names')}
                L.append(f"- {'ACCEPTED' if f.get('accepted') else 'rejected'} `{_cell(f['table'])}.{f['column']}` {f['kind']}"
                         f"{' anchor=' + f['anchor'] if f.get('anchor') else ''}: `{_cell(str(f.get('readable', ''))[:220])}`; {_cell(json.dumps(m, default=str)[:400])}")
                if f.get('crossval'): L.append(f"  - cross-source: {_cell(json.dumps(f['crossval'], default=str)[:500])}")
            for l in r['links']: L.append(f"- link {l['kind']}: `{l['from']}` -> `{l['to']}` (rate {l['rate']})")
            if r.get('questions'): L += ['', '```', json.dumps(r['questions'], indent=1, default=str)[:6000], '```']
            L.append('')
    L[2:2] = [VERDICT, '']
    (RESULTS / 'extract_search_heldout.md').write_text('\n'.join(L) + '\n')
    print(f'wrote {RESULTS}/extract_search_heldout.json/.md')


if __name__ == '__main__' and sys.argv[1:2] == ['report']:
    assemble()
elif __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else 'all'
    names = sys.argv[2:] or (DEV if mode == 'dev' else HELDOUT if mode == 'heldout' else DEV + HELDOUT)
    res = run(names)
    tag = '_'.join(names) if sys.argv[2:] else mode
    parts = Path.home() / 'dab-live' / 'extract_generic'; parts.mkdir(parents=True, exist_ok=True)
    (parts / f'{tag}.json').write_text(json.dumps(res, indent=1, default=str) + '\n')
    print(f'wrote {parts}/{tag}.json')
