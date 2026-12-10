"""cve: learn the key decoders from pairs found in the data (dabcheck.keysearch), check them, and answer the questions.

    python experiments/exp_cve_keysearch.py --workers 32                 # full run (a Slurm node: about 20 CPU-minutes to learn)
    python experiments/exp_cve_keysearch.py --workers 4 --limit 300      # a quick look

1. Pairs: KEV notes cite the NVD page of the entry's CVE (https://nvd.nist.gov/vuln/detail/CVE-...), next to the entry's
   noisy key. Entries whose notes cite exactly one CVE give (noisy key, CVE) pairs.
2. Held-out accuracy: templates learned on 70% of the pairs decode the other 30%.
3. Templates learned on all pairs decode every key column of the dataset. Checked without labels: share of keys decoded
   to one CVE, to several, to none; CVEs that two keys of a column share (expected only where the hint says rows repeat).
4. Answers of the questions that turn on the key join, computed from the decoded keys, against the ground truth.
5. Evaluation only, never used to learn or decode: DAB ships the code that made the noisy keys
   (query_cve/manual_querycode/corrupt.py). It is called as a black box on (decoded CVE, key) to confirm a decoding
   (`reformat_cve_id(cve, '<source>-' + cve) == key`); its source is not read.
"""
from __future__ import annotations
import argparse, importlib.util, json, os, random, re, sqlite3, sys, time
from collections import Counter, defaultdict
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dabcheck import keysearch as ks

DAB = Path(os.environ.get('DAB_ROOT', Path.home() / 'DataAgentBench'))
Q = DAB / 'query_cve'
OUT = Path(__file__).resolve().parent / 'results'
CACHE = Path(os.environ.get('DABCHECK_PG_CACHE', Path.home() / '.cache' / 'dabcheck' / 'pg'))
NVD = re.compile(r'CVE-\d{4}-\d{4,7}')

_DEC = None


def _init(decoder):
    global _DEC
    _DEC = decoder


def _decode(keys):
    return [(k, _DEC.readings(k)) for k in keys]


def best(r: dict, allowed=None) -> list:
    """The highest-weight readings, after keeping only `allowed` identifiers when that leaves any."""
    if allowed is not None and any(c in allowed for c in r): r = {c: w for c, w in r.items() if c in allowed}
    if not r: return []
    top = max(r.values())
    return sorted(c for c, w in r.items() if w >= top - 1e-9)


def decode_all(decoder, keys, workers):
    keys = list(dict.fromkeys(keys))
    if workers <= 1:
        _init(decoder); return dict(_decode(keys))
    chunks = [keys[i:i + 2000] for i in range(0, len(keys), 2000)]
    out = {}
    with Pool(workers, initializer=_init, initargs=(decoder,)) as pool:
        for part in pool.imap_unordered(_decode, chunks): out.update(part)
    return out


def kev_db():
    from dabcheck.util.pgdump import load_pgdump
    src = Q / 'query_dataset' / 'kev.sql'
    path = CACHE / f'cve_kev_{src.stat().st_size}.sqlite'
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True); tmp = path.with_suffix('.part')
        load_pgdump(str(src), sqlite_path=str(tmp)).close(); tmp.rename(path)
    return sqlite3.connect(f'file:{path}?mode=ro', uri=True)


def desc_pairs():
    """(noisy key, CVE) pairs mined from cve_documents: the texts are reference URLs and descriptions."""
    import bson
    docs = bson.decode_all((Q / 'query_dataset' / 'descriptions' / 'cve_descriptions' / 'cve_documents.bson').read_bytes())
    rows = [(d['cve'], [r.get('url') or '' for r in d.get('references') or []] + [x.get('value') or '' for x in d.get('descriptions') or []])
            for d in docs if d.get('cve')]
    return ks.mine_examples(rows)[0]


def oracle():
    spec = importlib.util.spec_from_file_location('dab_cve_corrupt', Q / 'manual_querycode' / 'corrupt.py')
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod.reformat_cve_id


def confirmed(fn, key, cve, sources=('kev', 'vulns', 'cvss', 'cpe', 'nvd', 'desc', 'descriptions')):
    try: return any(fn(cve, f'{s}-{cve}') == key for s in sources)
    except Exception: return False


def score_first(text):
    m = re.search(r'\d+(?:\.\d+)?', text or '')
    return float(m.group()) if m else None


TRUTHY = {'1', 'true', 't', 'y', 'yes', 'vulnerable', 'v', 'affected'}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--limit', type=int, default=0, help='learn from this many pairs only and decode a sample of each column (quick look)')
    ap.add_argument('--min-support', type=int, default=3)
    ap.add_argument('--extra-desc', type=int, default=0, help='also learn from up to this many (key, CVE) pairs mined from '
                    'cve_documents (references and descriptions that name one CVE); kept only where the decoder learned '
                    'on the KEV training pairs has no reading or has the cited CVE among its readings')
    args = ap.parse_args()
    t0 = time.time(); log = lambda m: print(f'[{time.time() - t0:7.1f}s] {m}', flush=True)
    import duckdb
    kev = kev_db()
    vul = sqlite3.connect(f'file:{Q}/query_dataset/vulns.db?mode=ro', uri=True)
    cpe = duckdb.connect(str(Q / 'query_dataset' / 'cpe.duckdb'), read_only=True)

    # 1. examples mined from the KEV rows: identifier-like tokens in the row's other text columns, grouped by format;
    # nothing here says what a CVE id looks like
    cols = [r[1] for r in kev.execute('PRAGMA table_info(kev_entries)')]
    rows = [(r[0], [str(x) for x in r[1:] if x is not None]) for r in kev.execute('SELECT ' + ', '.join(f'"{c}"' for c in cols) + ' FROM kev_entries')]
    pairs, mined = ks.mine_examples(rows)
    log(f'mined examples: format {mined["chosen"]}, {len(pairs)} pairs; candidates {mined["formats"][:4]}')
    random.Random(0).shuffle(pairs)
    if args.limit: pairs = pairs[:args.limit]
    log(f'{len(pairs)} (key, CVE) pairs from KEV notes')
    res = {'pairs': len(pairs), 'mined': mined}

    # 2. held-out accuracy (no cross-table information: the decoder alone)
    cut = int(0.7 * len(pairs)); train, test = pairs[:cut], pairs[cut:]
    dec = ks.learn(train, min_support=args.min_support, workers=args.workers)
    raw = decode_all(dec, [k for k, _ in test], args.workers); got = {k: best(r) for k, r in raw.items()}
    tally = Counter('right' if got[k] == [c] else 'none' if not got[k] else 'several, right among them' if c in got[k] else 'wrong' for k, c in test)
    res['heldout'] = {'train': len(train), 'test': len(test), 'templates': len(dec.templates), **tally}
    log(f'held-out: {dict(tally)} with {len(dec.templates)} templates')
    res['heldout_misses'] = [(c, k, got[k]) for k, c in test if got[k] != [c]][:40]
    extra = []
    if args.extra_desc:
        # 2b. more examples: a document's references and descriptions often cite a CVE (sometimes another one than the
        # document's own); a pair the KEV-trained decoder reads as some other CVE is dropped as a wrong citation
        found = desc_pairs()
        random.Random(3).shuffle(found); found = found[:args.extra_desc]
        rd = decode_all(dec, [k for k, _ in found], args.workers)
        extra = [(k, c) for k, c in found if not rd.get(k) or c in rd[k]]
        res['extra_desc'] = {'mined': len(found), 'kept': len(extra), 'no_reading': sum(1 for k, _ in found if not rd.get(k)),
                             'dropped_other_reading': len(found) - len(extra)}
        log(f'description pairs: {res["extra_desc"]}')
        dec = ks.learn(train + extra, min_support=args.min_support, workers=args.workers)
        raw = decode_all(dec, [k for k, _ in test], args.workers); got = {k: best(r) for k, r in raw.items()}
        tally = Counter('right' if got[k] == [c] else 'none' if not got[k] else 'several, right among them' if c in got[k] else 'wrong' for k, c in test)
        res['heldout_with_desc'] = {'train': len(train) + len(extra), 'test': len(test), 'templates': len(dec.templates), **tally}
        log(f'held-out with description pairs: {dict(tally)} with {len(dec.templates)} templates')
        res['heldout_misses'] = [(c, k, got[k]) for k, c in test if got[k] != [c]][:40]

    # 3. all pairs -> every key column. The registry (cves) first, its readings limited to CVEs not newer than the row's
    # publication; the other columns then prefer readings the registry has (a CPE or CVSS row is about an NVD CVE).
    dec = ks.learn(pairs + extra, min_support=args.min_support, workers=args.workers, log=log)
    res['templates'] = [{'support': dec.support[t], 'template': str(t)} for t in dec.templates]
    published = {k: (p or '')[:4] for k, p in vul.execute('SELECT cve_id, published FROM cves')}
    cols = {'cves.cve_id': [r[0] for r in vul.execute('SELECT cve_id FROM cves')],
            'kev_entries.cve_ref': [r[0] for r in kev.execute('SELECT cve_ref FROM kev_entries')],
            'cvss_metadata.cve_id': [r[0] for r in vul.execute('SELECT cve_id FROM cvss_metadata')],
            'cpe_matches.cve_id': [r[0] for r in cpe.execute('SELECT DISTINCT cve_id FROM cpe_matches').fetchall()]}
    if args.limit: cols = {c: random.Random(1).sample(v, min(len(v), 3000)) for c, v in cols.items()}
    fn = oracle()
    decoded, readings, res['columns'] = {}, {}, {}
    registry = None
    for col, keys in cols.items():
        raw = decode_all(dec, keys, args.workers); readings[col] = raw
        if col == 'cves.cve_id':
            d = {}
            for k, r in raw.items():
                py = published.get(k, '')
                ok = {c for c in r if py and c[4:8] <= py}
                d[k] = best(r, ok)
            registry = {v[0] for v in d.values() if len(v) == 1}
        else: d = {k: best(r, registry) for k, r in raw.items()}
        decoded[col] = d
        one = {k: v[0] for k, v in d.items() if len(v) == 1}
        ids = Counter(one.values())
        sample = random.Random(2).sample(sorted(one), min(2000, len(one)))
        conf = sum(1 for k in sample if confirmed(fn, k, one[k]))
        res['columns'][col] = {'keys': len(d), 'one': len(one), 'several': sum(1 for v in d.values() if len(v) > 1),
                               'none': sum(1 for v in d.values() if not v), 'distinct_cves': len(set(one.values())),
                               'in_registry': sum(1 for c in set(one.values()) if c in registry) if col != 'cves.cve_id' else None,
                               'cves_shared_by_keys': sum(1 for n in ids.values() if n > 1), 'confirmed_in_sample': f'{conf}/{len(sample)}'}
        log(f'{col}: {res["columns"][col]}')
    kev_truth = dict(pairs)
    kd = decoded['kev_entries.cve_ref']
    res['kev_vs_notes'] = dict(Counter('right' if kd.get(k) == [c] else 'none' if not kd.get(k) else 'other' for k, c in kev_truth.items()))
    log(f'kev keys against their notes: {res["kev_vs_notes"]}')

    # how far below the best reading a reading may be and still count, chosen on the KEV keys (labelled by their notes,
    # not by any answer): the ratio with the best F1 between 'the cited CVE is among the kept readings' and 'kept readings
    # are the cited CVE'
    res['calibration'] = []
    best_r, best_f = 1.0, -1.0
    for r in (1.0, 0.9, 0.75, 0.6, 0.5, 0.4, 0.3, 0.2, 0.1, 0.05, 0.0):
        hit = kept = 0
        for k, c in kev_truth.items():
            rd = readings['kev_entries.cve_ref'].get(k) or {}
            if not rd: continue
            top = max(rd.values()); ks_ = {g for g, w in rd.items() if w >= r * top}
            hit += c in ks_; kept += len(ks_)
        rec, prec = hit / len(kev_truth), hit / max(kept, 1)
        f = 2 * rec * prec / max(rec + prec, 1e-9)
        res['calibration'].append({'ratio': r, 'recall': round(rec, 4), 'precision': round(prec, 4), 'f1': round(f, 4)})
        if f > best_f: best_r, best_f = r, f
    res['ratio'] = best_r
    log(f'calibration on KEV keys: {res["calibration"]} -> ratio {best_r}')
    import pickle
    Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live'), 'cve').mkdir(parents=True, exist_ok=True)
    with open(Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live'), 'cve', 'readings' + ('_desc' if extra else '') + '.pkl'), 'wb') as f: pickle.dump(readings, f)

    if not args.limit:
        res['answers'] = answers(kev, vul, cpe, readings, decoded, kev_truth, log, best_r)
    OUT.mkdir(exist_ok=True)
    name = 'cve_keysearch' + ('_quick' if args.limit else '') + ('_desc' if extra else '')
    (OUT / f'{name}.json').write_text(json.dumps(res, indent=1, default=str))
    log(f'wrote {OUT / name}.json')


def answers(kev, vul, cpe, readings, decoded, kev_truth, log, ratio=0.0):
    """The questions that turn on the key join. Every question asks about KEV CVEs, whose ids the KEV notes state, so a
    row of another table is matched to a KEV CVE when any reading of its key is that CVE (a membership test against a
    known set, which does not need one reading per key). KEV entries without a cited CVE use their best reading."""
    kev_cve = {}
    for ref, in kev.execute('SELECT cve_ref FROM kev_entries'):
        c = kev_truth.get(ref) or (decoded['kev_entries.cve_ref'].get(ref) or [None])[0]
        if c: kev_cve[ref] = c
    kev_ids = set(kev_cve.values())
    def index(col):
        idx = defaultdict(set)
        for k, r in readings[col].items():
            if not r: continue
            top = max(r.values())
            for c, w in r.items():
                if c in kev_ids and w >= ratio * top: idx[c].add(k)
        return idx
    in_cves, in_cvss, in_cpe = index('cves.cve_id'), index('cvss_metadata.cve_id'), index('cpe_matches.cve_id')
    out = {'kev_cves': len(kev_ids), 'kev_cves_in_cves': len(in_cves), 'kev_cves_in_cvss': len(in_cvss), 'kev_cves_in_cpe': len(in_cpe)}
    # q3: KEV entries whose CVE has no record in vulns_db
    out['q3'] = {'answer': sum(1 for ref, in kev.execute('SELECT cve_ref FROM kev_entries') if kev_cve.get(ref) not in in_cves), 'truth': 1262}
    # q9: KEV CVEs in more than one cves row, with conflicting attack vectors
    row = {k: (a, (p or '')[:4]) for k, a, p in vul.execute('SELECT cve_id, cvss3_attack_vector, published FROM cves')}
    out['q9'] = {'answer': sum(1 for c, ks_ in in_cves.items() if len(ks_) > 1 and len({row[k][0] for k in ks_} - {None}) > 1), 'truth': 8}
    # q9 counts rows, and a wrong reading of another row's key adds one: the same with each key's best reading only
    best_rows = defaultdict(set)
    for k, v in decoded['cves.cve_id'].items():
        if len(v) == 1 and v[0] in kev_ids: best_rows[v[0]].add(k)
    out['q9_best_reading'] = {'answer': sum(1 for c, ks_ in best_rows.items() if len(ks_) > 1 and len({row[k][0] for k in ks_} - {None}) > 1), 'truth': 8}
    out['q3_best_reading'] = {'answer': sum(1 for ref, in kev.execute('SELECT cve_ref FROM kev_entries') if kev_cve.get(ref) not in best_rows), 'truth': 1262}
    # q8 / q1: a vulnerable configuration of a vendor (criteria name an alias; vendor_aliases resolves it)
    alias = {a: v.lower() for a, v in cpe.execute('SELECT alias, canonical_vendor FROM vendor_aliases').fetchall()}
    def vendor(crit):
        c = crit or ''
        m = re.match(r'cpe:2\.3:[aoh]:([^:]+):', c) or re.match(r'([^/\s:@]+)[/ ]', c)
        v = m.group(1) if m else ''
        return alias.get(v, v).lower()
    cpe_rows = defaultdict(list)
    for k, crit, flag in cpe.execute('SELECT cve_id, criteria, vulnerable_flag FROM cpe_matches').fetchall(): cpe_rows[k].append((crit, flag))
    vuln_vendors = defaultdict(set)
    for c, ks_ in in_cpe.items():
        for k in ks_:
            for crit, flag in cpe_rows[k]:
                if str(flag).strip().lower() in TRUTHY: vuln_vendors[c].add(vendor(crit))
    score_of = {k: score_first(t) for k, t in vul.execute('SELECT cve_id, score_text FROM cvss_metadata')}
    score = {c: max((score_of[k] for k in ks_ if score_of.get(k) is not None), default=None) for c, ks_ in in_cvss.items()}
    out['q8'] = {'answer': sum(1 for c in kev_ids if 'microsoft' in vuln_vendors.get(c, ()) and (score.get(c) or 0) >= 7.0), 'truth': 58}
    year = {c: {row[k][1] for k in ks_} for c, ks_ in in_cves.items()}
    out['q1'] = {'answer': sum(1 for c in kev_ids if '2023' in year.get(c, ()) and 'apache' in vuln_vendors.get(c, ())), 'truth': 4}
    out['flags'] = Counter(str(f).strip().lower() for rows in list(cpe_rows.values())[:20000] for _, f in rows).most_common(20)
    out['vendors_of_kev_cves'] = Counter(v for vs in vuln_vendors.values() for v in vs).most_common(10)
    log(f'answers: {out}')
    return out


if __name__ == '__main__':
    main()
