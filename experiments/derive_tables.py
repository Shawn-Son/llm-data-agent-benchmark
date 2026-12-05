"""Tables derived by the program search, for the `tools` condition of experiments/live_probe.py.

    python experiments/derive_tables.py cve DEPS_DEV_V1 krama yelp       # writes ~/dab-live/derived/<dataset>/{derived.sqlite,README.md}

Each table applies a program that the search found and checked on the data, without the questions' answers:
  cve           the key decoders of dabcheck.keysearch (learned from the KEV notes): noisy key -> CVE, for every key column;
                needs experiments/exp_cve_keysearch.py to have run (it saves the readings and the calibrated cutoff)
  DEPS_DEV_V1   star, fork and issue counts read out of project_info.Project_Information (dabcheck.extractsearch)
  krama         per MSA report row: report counts and rates per 100K for fraud and identity theft, and the date; the
                metropolitan population table; per bacterial sample: date, indicator level, and the violation label from
                the learned level thresholds; beach water temperature in Celsius with a parsed date
  yelp          business categories read out of the descriptions; review and user dates parsed
  civic_unstructured
                per agenda report: its date (the header date, or the date of the latest event the text reports as past
                when that is later); per project and report: section type and status; one key per project over the
                funding names and agenda titles (agency suffixes and leading years dropped, one-letter typos, renames
                whose project descriptions match)
The README says how each column was made and how much of the data it covers, so that the agent can judge it.
"""
from __future__ import annotations
import json, os, pickle, re, sqlite3, statistics, sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live'))
OUT = LIVE / 'derived'
DAB = Path(os.environ.get('DAB_ROOT', Path.home() / 'DataAgentBench'))


def _write(ds: str, tables: dict, readme: str) -> None:
    d = OUT / ds; d.mkdir(parents=True, exist_ok=True)
    path = d / 'derived.sqlite'; tmp = d / 'derived.part'
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    for name, (cols, rows) in tables.items():
        con.execute(f'CREATE TABLE {name} (' + ', '.join(cols) + ')')
        con.executemany(f'INSERT INTO {name} VALUES (' + ', '.join('?' * len(cols)) + ')', rows)
    con.commit(); con.close(); tmp.replace(path)
    (d / 'README.md').write_text(readme)
    print(f'{ds}: ' + ', '.join(f'{n} {len(r)} rows' for n, (_, r) in tables.items()))


HEAD = ('DERIVED TABLES (database derived_db in db_config.yaml, SQLite file derived/derived.sqlite). They were computed before '
        'this run by programs that a search found and checked on this data; they are not the answer, and they can be wrong '
        'for some rows. Use them where they help and check them where it matters.\n')


# ---------------------------------------------------------------------------------------------------------------- cve

def cve() -> None:
    # the run that also learned from pairs mined from the description documents, when it exists (experiments/exp_cve_keysearch.py --extra-desc)
    desc = (HERE / 'results' / 'cve_keysearch_desc.json').exists() and (LIVE / 'cve' / 'readings_desc.pkl').exists()
    res = json.loads((HERE / 'results' / ('cve_keysearch_desc.json' if desc else 'cve_keysearch.json')).read_text())
    readings = pickle.load(open(LIVE / 'cve' / ('readings_desc.pkl' if desc else 'readings.pkl'), 'rb'))
    if 'heldout_with_desc' in res: res['heldout'] = res['heldout_with_desc']
    ratio = res.get('ratio', 0.5)
    src = {'cves.cve_id': 'vulns_db.cves.cve_id', 'cvss_metadata.cve_id': 'vulns_db.cvss_metadata.cve_id',
           'cpe_matches.cve_id': 'cpe_db.cpe_matches.cve_id', 'kev_entries.cve_ref': 'kev_db.kev_entries.cve_ref'}
    rows = []
    for col, rd in readings.items():
        for key, r in rd.items():
            if not r: continue
            top = max(r.values())
            for c, w in sorted(r.items(), key=lambda kv: -kv[1]):
                if w >= ratio * top: rows.append((src[col], key, c, round(w / top, 3)))
    from exp_cve_keysearch import kev_db, NVD
    kev = kev_db()
    cited = []
    for ref, notes in kev.execute('SELECT cve_ref, notes FROM kev_entries'):
        ids = set(NVD.findall(notes or ''))
        if len(ids) == 1: cited.append((ref, ids.pop()))
    ho = res['heldout']; n = ho['test']
    cov = {c: v for c, v in res['columns'].items()}
    lines = [HEAD, '- key_map(source_column, noisy_key, cve_id, confidence): the canonical CVE id each noisy key decodes to, for '
             'every key column of the four databases. A key can have more than one row when two readings are close; '
             'confidence is the reading\'s weight relative to the key\'s best reading (1.0 = best). Keys with no reading are absent.',
             '- kev_cited(cve_ref, cve_id): KEV entries whose notes cite exactly one NVD page (https://nvd.nist.gov/vuln/detail/CVE-...); '
             'the id is taken from that citation.', '',
             'How key_map was made: decoders for about 40 key encodings (reversed digits, offsets, base-36 and hexadecimal, '
             'interleaving, OCR letters, inserted fragments) were learned from the KEV entries whose notes cite their CVE, '
             'and applied to every key.',
             f'Accuracy on KEV keys held out from learning: {ho.get("right", 0)} of {n} decoded to their cited CVE, '
             f'{ho.get("wrong", 0)} to another id, {ho.get("none", 0)} not decoded.',
             'Coverage: ' + '; '.join(f'{src[c]} {v["one"] + v["several"]} of {v["keys"]} keys' for c, v in cov.items()) + '.']
    _write('cve', {'key_map': (['source_column TEXT', 'noisy_key TEXT', 'cve_id TEXT', 'confidence REAL'], rows),
                   'kev_cited': (['cve_ref TEXT', 'cve_id TEXT'], cited)}, '\n'.join(lines) + '\n')


# ---------------------------------------------------------------------------------------------------------------- DEPS

def deps() -> None:
    import duckdb
    import exp_extract_search as X
    from dabcheck import extractsearch as es
    d = X.dataset('DEPS_DEV_V1')
    pc = duckdb.connect(str(d / 'project_query.db'), read_only=True)
    texts = [r[0] or '' for r in pc.execute('SELECT Project_Information FROM project_info').fetchall()]
    vocab = [r[0] for r in pc.execute('SELECT DISTINCT ProjectName FROM project_packageversion WHERE ProjectName IS NOT NULL').fetchall()]
    names = es.vocab_lookup(texts, vocab)['names']
    fields = es.search_numeric_fields(texts, ['stars', 'forks', 'issues'])
    rows = [(t, n, fields['stars']['program'].extract(t), fields['forks']['program'].extract(t), fields['issues']['program'].extract(t))
            for t, n in zip(texts, names)]
    got = {a: sum(1 for r in rows if r[i] is not None) for a, i in (('stars', 2), ('forks', 3), ('issues', 4))}
    lines = [HEAD, '- project_counts(Project_Information, project_name, stars, forks, open_issues): one row per row of '
             'project_database.project_info. Project_Information is the original text (join on it); project_name is the '
             '"owner/repo" token of the text that also appears in project_packageversion.ProjectName.', '',
             'How it was made: the phrasings that carry each count were learned from the column itself ("73,499 stars", '
             '"a stars count of 57779", "starred by 1835 users", "forked 12282 times"), with thousands separators; a number '
             'read by two of the three counts is a conflict and was resolved by the search.',
             f'Coverage: stars {got["stars"]}, forks {got["forks"]}, open_issues {got["issues"]} of {len(rows)} rows; project_name '
             f'{sum(1 for r in rows if r[1])} of {len(rows)}.']
    _write('DEPS_DEV_V1', {'project_counts': (['Project_Information TEXT', 'project_name TEXT', 'stars INTEGER', 'forks INTEGER', 'open_issues INTEGER'],
                                              [(t, n, *(int(x) if x is not None else None for x in v)) for t, n, *v in rows])}, '\n'.join(lines) + '\n')


# ---------------------------------------------------------------------------------------------------------------- krama

def krama() -> None:
    import exp_extract_search as X
    from dabcheck import extractsearch as es
    msa, bact = X.krama_docs()
    # MSA report rows: date, two (count, rate) pairs, which one is identity theft
    texts = [t for _, t in msa]
    toks = [m.group(0) for t in texts for m in es.DATE_RX.finditer(t)]
    dp = es.search_date_formats(toks)
    dates = [[(sp, d) for sp, _, d in dp.find(t) if d] for t in texts]
    excl = [[sp for sp, _ in x] for x in dates]
    recs = es.search_ratio_records(texts, excl)
    pop = X.metro_population()
    chosen, _ = X._choose_pairings(msa, recs, pop, recs['grammar'], excl)
    msa_rows = []
    for (name, t), x, r in zip(msa, dates, chosen):
        day = '%04d-%02d-%02d' % x[0][1] if x else None
        if not r: msa_rows.append((name, day, None, None, None, None, t)); continue
        low = t.lower(); i_f, i_i = low.find('fraud'), low.find('identity')
        idt = 1 if (0 <= i_f < i_i) else 0 if (0 <= i_i < i_f) else None
        if idt is None: msa_rows.append((name, day, None, None, None, None, t)); continue
        f, i = r['pairs'][1 - idt], r['pairs'][idt]
        msa_rows.append((name, day, f[0], f[1], i[0], i[1], t))
    pop_rows = [(v[0], v[1], v[2]) for v in pop.values()]
    # bacterial samples: date from the location text, level, violation label from the learned per-indicator thresholds
    q6 = X.krama_q6(bact)
    labels = q6['result_templates']
    ind_rx = re.compile(r'(?i)enterococci|e\.\s?coli')
    tpl = lambda s: re.sub(r'\d+(?:\.\d+)?', 'N', ind_rx.sub('IND', s))
    locs = [l[2] for l in bact]
    bdp = es.search_date_formats([m.group(0) for t in locs for m in es.DATE_RX.finditer(t)])
    bact_rows = []
    for l in bact:
        ds_ = [d for _, _, d in bdp.find(l[2]) if d]
        m = ind_rx.search(l[3]); lv = re.search(r'\d+(?:\.\d+)?', ind_rx.sub('IND', l[3]))
        bact_rows.append((l[0], l[1], l[2], l[3], '%04d-%02d-%02d' % ds_[0] if ds_ else None, m.group(0) if m else None,
                          float(lv.group(0)) if lv else None, labels.get(tpl(l[3]))))
    con = sqlite3.connect(f"file:{X.dataset('krama') / 'us_geo.db'}?mode=ro", uri=True)
    temp = con.execute('SELECT beach_name, sample_date, water_temp FROM beach_water_temperature').fetchall()
    tdp = es.search_date_formats([sd for _, sd, _ in temp if sd])
    temp_rows = []
    for b, sd, wt in temp:
        m = re.fullmatch(r'\s*(-?\d+(?:\.\d+)?)\s*(.*?)\s*', wt or '')
        c = X._celsius(float(m.group(1)), m.group(2)) if m else None
        d = tdp.parse(sd or '')
        temp_rows.append((b, sd, '%04d-%02d-%02d' % d if d else None, wt, round(c, 3) if c is not None else None))
    paired = sum(1 for r in msa_rows if r[2] is not None)
    lines = [HEAD,
             '- msa_reports(msa, report_date, fraud_reports, fraud_rate_per_100k, identity_theft_reports, identity_theft_rate_per_100k, text): '
             'one row per line of the metropolitan-area report documents in domain_docs.',
             '- metro_population(msa, population_2024, population_2020): the metropolitan statistics table in domain_assets.',
             '- bacteria_samples(community_code, county_code, location, result, sample_date, indicator, level, label): one row per '
             'line of the bacterial sampling documents; label is violation / compliant.',
             '- beach_temperature(beach_name, sample_date_text, sample_date, water_temp_text, water_temp_c): us_geo.beach_water_temperature '
             'with parsed dates and the temperature converted to Celsius.', '',
             f'How msa_reports was made: numbers are read with the number grammar that makes count / rate give one population per row '
             f'(space-grouped thousands such as "2 793" included); the pairing of counts and rates was checked against the population '
             f'table and the phrasing of each row; fraud vs identity theft follows the order of the two words in the row. '
             f'Paired: {paired} of {len(msa_rows)} rows.',
             'How the dates were read: one field order per date shape (e.g. compact 12- and 14-digit stamps as year-month-day), chosen '
             'from the distribution of the values.',
             f'How label was made: per indicator and water type, the level threshold that puts every wording of the result text on one '
             f'side (learned thresholds: {", ".join(f"{k} {v.get("threshold")}" for k, v in q6["label_thresholds"].items() if v.get("threshold"))}); '
             f'it agrees with a negation-aware reading of the words in {q6["label_vs_keyword_reading_agree"]} wordings.']
    _write('krama', {'msa_reports': (['msa TEXT', 'report_date TEXT', 'fraud_reports REAL', 'fraud_rate_per_100k REAL', 'identity_theft_reports REAL',
                                      'identity_theft_rate_per_100k REAL', 'text TEXT'], msa_rows),
                     'metro_population': (['msa TEXT', 'population_2024 INTEGER', 'population_2020 INTEGER'], pop_rows),
                     'bacteria_samples': (['community_code TEXT', 'county_code TEXT', 'location TEXT', 'result TEXT', 'sample_date TEXT',
                                           'indicator TEXT', 'level REAL', 'label TEXT'], bact_rows),
                     'beach_temperature': (['beach_name TEXT', 'sample_date_text TEXT', 'sample_date TEXT', 'water_temp_text TEXT', 'water_temp_c REAL'], temp_rows)},
           '\n'.join(lines) + '\n')


# ---------------------------------------------------------------------------------------------------------------- yelp

def yelp() -> None:
    import bson, duckdb
    import exp_extract_search as X
    from dabcheck import extractsearch as es
    d = X.dataset('yelp')
    biz = list(bson.decode_file_iter(open(d / 'yelp_business' / 'yelp_db' / 'business.bson', 'rb')))
    texts = [b.get('description') or '' for b in biz]
    prog = es.search_labels(texts)['program']
    cat_rows = [(b['business_id'], c) for b, t in zip(biz, texts) for c in dict.fromkeys(prog.extract(t))]
    con = duckdb.connect(str(d / 'yelp_user.db'), read_only=True)
    reviews = con.execute('SELECT review_id, user_id, business_ref, date FROM review').fetchall() if 'review_id' in \
        [r[0] for r in con.execute('DESCRIBE review').fetchall()] else [(None,) + tuple(r) for r in con.execute('SELECT user_id, business_ref, date FROM review').fetchall()]
    users = con.execute('SELECT user_id, yelping_since FROM user').fetchall()
    rdp = es.search_date_formats([r[3] for r in reviews if r[3]]); udp = es.search_date_formats([u[1] for u in users if u[1]])
    iso = lambda p: '%04d-%02d-%02d' % p[:3] if p else None
    rev_rows = [(rid, u, b, dt, iso(rdp.parse(dt or ''))) for rid, u, b, dt in reviews]
    user_rows = [(u, s, iso(udp.parse(s or ''))) for u, s in users]
    lines = [HEAD, '- business_categories(business_id, category): the categories named in each business description '
             '(businessinfo_database.business.description), one row per business and category. business_id is as in the business '
             'collection ("businessid_N"); reviews refer to businesses as "businessref_N".',
             '- review_dates(review_id, user_id, business_ref, date_text, date): user_database.review with the date parsed (YYYY-MM-DD).',
             '- user_since(user_id, yelping_since_text, yelping_since): user_database.user with the date parsed.', '',
             f'How the categories were read: a label program chosen among {12} candidates by coverage, by how often a label recurs in '
             f'other descriptions and by how label-like the items are; it reads categories in '
             f'{sum(1 for b, t in zip(biz, texts) if prog.extract(t))} of {len(biz)} descriptions.',
             f'Dates: one field order per date shape; unread review dates {sum(1 for r in rev_rows if r[3] and not r[4])}, '
             f'unread user dates {sum(1 for r in user_rows if r[1] and not r[2])}.']
    _write('yelp', {'business_categories': (['business_id TEXT', 'category TEXT'], cat_rows),
                    'review_dates': (['review_id TEXT', 'user_id TEXT', 'business_ref TEXT', 'date_text TEXT', 'date TEXT'], rev_rows),
                    'user_since': (['user_id TEXT', 'yelping_since_text TEXT', 'yelping_since TEXT'], user_rows)}, '\n'.join(lines) + '\n')


# ------------------------------------------------------------------------------------------------- civic_unstructured

CIVIC_HEAD = re.compile(r'^(Capital Improvement(?: and Disaster Recovery)?|Disaster(?: Recovery)?) Projects?\s*\((Design|Construction|Completed|Not Started)\)', re.I)
AGENCY = re.compile(r'(?i)fema|caloes|caljpia')
DESC_STOP = set('the a an of and to at in on for this project consists includes will be is was with by from as that existing'.split())


def _civic_norm(s: str) -> str:
    return re.sub(r'_+', '_', re.sub(r'[^a-z0-9]+', '_', s.lower().replace('&', ''))).strip('_')


def _civic_base(name: str) -> str:
    """A name without its agency qualifier ('(FEMA/CalOES Project)', '_caljpia_project') and leading year."""
    n = re.sub(r'(_design)?_(fema|caloes|caljpia)(_(fema|caloes|caljpia))*(_project)?$', '', _civic_norm(name))
    return re.sub(r'^20\d\d_', '', n)


def _report_date(text: str):
    """(header date, date used, note). The header date is the 'Meeting date:'; when the text reports as past an event
    more than two weeks later (dabcheck.profile.stale_documents), the day after the latest such event is used instead."""
    import datetime as dt
    from dabcheck.profile import DATE_TEXT, PAST, FUTURE, _date
    m = re.search(r'Meeting date:\s*([A-Za-z]+)\.? (\d+), (\d{4})', text)
    stated = dt.datetime.strptime(f'{m.group(1)[:3]} {m.group(2)} {m.group(3)}', '%b %d %Y').date()
    later = []
    for mm in DATE_TEXT.finditer(text):
        d = _date(mm)
        if not d or (d - stated).days <= 14: continue
        a = max(text.rfind('. ', 0, mm.start()), text.rfind('\n\n', 0, mm.start())) + 1
        b = text.find('. ', mm.end()); b = len(text) if b < 0 else b
        sent = re.sub(r'\s+', ' ', text[a:b + 1]).strip()
        if PAST.search(sent) and not FUTURE.search(sent): later.append((d, sent))
    if not later: return stated.isoformat(), stated.isoformat(), ''
    d, sent = max(later)                            # an event the text reports as past was before the report: the day after
    return stated.isoformat(), (d + dt.timedelta(days=1)).isoformat(), f"header says {stated.isoformat()}, but the text reports as past: '{sent[:150]}'"


def civic() -> None:
    import bson
    from dabcheck.profile import _typo, _tokens
    ds = DAB / 'query_civic_unstructured' / 'query_dataset'
    docs = {d['report_id']: d['report_content'] for d in bson.decode_all((ds / 'civic_docs_dump' / 'civic_db' / 'civic_docs.bson').read_bytes())}
    fund = sqlite3.connect(f"file:{ds / 'funding.db'}?mode=ro", uri=True).execute(
        'SELECT fid, project_name, funding_source, grant_time, amount FROM Funding').fetchall()
    bases = {_civic_base(f[1]) for f in fund}
    reports = {rid: _report_date(t) for rid, t in docs.items()}
    # agenda titles: a line (or two, when a parenthesis is left open) under a status heading that names a funded project,
    # or that opens a project block (the next line is a bullet)
    seen = []                                       # (report_id, date, base, title, heading kind, status, description words)
    for rid, t in sorted(docs.items(), key=lambda x: (reports[x[0]][1], x[0])):
        lines = [l.strip() for l in t.splitlines() if l.strip()]
        sec = None
        for i, l in enumerate(lines):
            h = CIVIC_HEAD.match(l)
            if h: sec = (h.group(1).lower(), h.group(2).lower()); continue
            if sec is None or l.startswith('(cid') or l.startswith('Page ') or l.startswith('Agenda Item'): continue
            title = l + ' ' + lines[i + 1] if l.count('(') > l.count(')') and i + 1 < len(lines) else l
            nxt = next((x for x in lines[i + 1 + (title != l):] if not x.startswith('Page ') and not x.startswith('Agenda Item')), '')
            opens = nxt.startswith('(cid:190)') and len(title) < 100 and not title.endswith('.') and title[:1].isupper()
            if _civic_base(title) not in bases and not opens: continue
            body = ' '.join(lines[i + 1:i + 6])
            dm = re.search(r'Project Description:(.*?)(?:\(cid:190\)|$)', body)
            words = {w for w in re.findall(r'[a-z]+', dm.group(1).lower()) if w not in DESC_STOP and len(w) > 2} if dm else set()
            seen.append((rid, reports[rid][1], _civic_base(title), re.sub(r'\s+', ' ', title), sec[0], sec[1], words))
    # one key per project: base names; a misspelt word joins the other spelling; a rename joins the earlier name
    key, rule = {}, {}
    names = sorted(bases | {x[2] for x in seen})
    for i, a in enumerate(names):
        for b in names[:i]:
            if _typo(_tokens(a), _tokens(b)) and a not in key: key[a] = key.get(b, b); rule[a] = f'one letter apart from {b}'
    in_report = defaultdict(set); words = defaultdict(set); span = {}
    for rid, date, b, *_ , w in seen:
        in_report[b].add(rid); words[b] |= w; span[b] = (min(span.get(b, (date, date))[0], date), max(span.get(b, (date, date))[1], date))
    for a in names:
        for b in names:
            if a == b or a in key or not words[a] or not words[b] or in_report[a] & in_report[b] or span[b][1] >= span[a][0]: continue
            j = len(words[a] & words[b]) / len(words[a] | words[b])
            if j >= 0.7: key[a] = key.get(b, b); rule[a] = f'renamed from {b}: never in one report, project descriptions share {j:.0%} of their words'
    K = lambda b: key.get(b, b)
    # type: the heading; under a combined capital-and-disaster heading, the project's type in its previous report, else
    # disaster when the title names a disaster agency
    rows, last_type = [], {}
    for rid, date, b, title, kind, status, _ in seen:
        if kind == 'capital improvement': ty, tr = 'capital', 'heading'
        elif kind.startswith('disaster'): ty, tr = 'disaster', 'heading'
        elif K(b) in last_type: ty, tr = last_type[K(b)], 'combined heading: type in the previous report'
        else: ty, tr = ('disaster' if AGENCY.search(title) else 'capital'), 'combined heading: agency in the title'
        last_type[K(b)] = ty
        rows.append((rid, date, K(b), title, ty, status, tr))
    name_rows = []
    for n in sorted({f[1] for f in fund}):
        b = _civic_base(n)
        r = rule.get(b) or ('agency qualifier or leading year dropped' if b != _civic_norm(n) else 'as written')
        name_rows.append((n, 'funding', K(b), r))
    for t in sorted({x[3] for x in seen}):
        b = _civic_base(t); name_rows.append((t, 'agenda', K(b), rule.get(b) or ('agency qualifier or leading year dropped' if b != _civic_norm(t) else 'normalised')))
    fund_rows = [(f, n, K(_civic_base(n)), s, g, a) for f, n, s, g, a in fund]
    order = [(a, b) for a in names for b in names if a < b and sorted(_tokens(a)) == sorted(_tokens(b))]
    rep_rows = [(rid, st, used, note) for rid, (st, used, note) in sorted(reports.items())]
    renames = sorted((a, r) for a, r in rule.items() if r.startswith('renamed'))
    funded_never = sorted({K(_civic_base(n)) for _, n, *_ in fund} - {r[2] for r in rows})
    lines = [HEAD,
             '- reports(report_id, stated_date, report_date, date_note): one row per agenda in civic_docs. report_date is the date used '
             'below: the header date, or the day after the latest event the text reports as past when that is more than two weeks later.',
             '- project_reports(report_id, report_date, project_key, title, type, status, type_rule): one row per project listed under a '
             'status heading of an agenda ("Capital Improvement Projects (Design)" -> capital, design). A project missing from an agenda '
             'has no row for it.',
             '- name_map(name, source, project_key, rule): every Funding.project_name and every agenda title, with the project key it '
             'was given and why.',
             '- funding(fid, project_name, project_key, funding_source, grant_time, amount): funding_database.Funding with the key.', '',
             'Dates: ' + '; '.join(f'{rid}: {note}' for rid, _, _, note in rep_rows if note) + '.',
             'Keys: a name without its agency qualifier ("(FEMA Project)", "_caloes_project") and without a leading year '
             '("2021 Annual Street Maintenance") is the key; a name with one misspelt word takes the other spelling\'s key; '
             f'a project renamed between agendas takes the earlier key ({"; ".join(f"{a}: {r}" for a, r in renames)}).',
             'Not joined: names with the same words in another order (' + ', '.join(f'{a} / {b}' for a, b in order) + ') - '
             'the agendas list them as two projects; names that only share words, with no matching description (the 2023 agendas '
             'have no project descriptions, so a rename there is not visible).',
             f'Types under the combined "Capital Improvement and Disaster Recovery Projects" heading (the 2023 agendas): the '
             f'project\'s type in its previous agenda, else disaster when the title names FEMA, CalOES or CalJPIA.',
             f'Funding keys never listed in an agenda: {", ".join(funded_never)}.']
    _write('civic_unstructured', {
        'reports': (['report_id TEXT', 'stated_date TEXT', 'report_date TEXT', 'date_note TEXT'], rep_rows),
        'project_reports': (['report_id TEXT', 'report_date TEXT', 'project_key TEXT', 'title TEXT', 'type TEXT', 'status TEXT', 'type_rule TEXT'], rows),
        'name_map': (['name TEXT', 'source TEXT', 'project_key TEXT', 'rule TEXT'], name_rows),
        'funding': (['fid TEXT', 'project_name TEXT', 'project_key TEXT', 'funding_source TEXT', 'grant_time TEXT', 'amount INTEGER'], fund_rows)},
        '\n'.join(lines) + '\n')


if __name__ == '__main__':
    for name in sys.argv[1:] or ['cve', 'DEPS_DEV_V1', 'krama', 'yelp', 'civic_unstructured']:
        {'cve': cve, 'DEPS_DEV_V1': deps, 'krama': krama, 'yelp': yelp, 'civic_unstructured': civic}[name]()
