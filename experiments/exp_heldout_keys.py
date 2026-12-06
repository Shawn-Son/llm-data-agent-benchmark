"""Key search on datasets it was not built on: what the frozen dabcheck.keysearch finds with a dataset name only.

    python experiments/exp_heldout_keys.py --workers 32                          # every held-out dataset
    python experiments/exp_heldout_keys.py --datasets crmarenapro imdb

Development datasets (the key search was designed on them): cve, DEPS_DEV_V1, krama, yelp, usaspending. Every other
dataset is held out. For each one, without the questions:
1. Key-like columns: mostly distinct values, short, holding digits.
2. Every pair of key-like columns from different tables whose values can be made to match: `search_join` chooses the
   canonical forms by invariants (keys matched, distinct keys kept distinct); where keys stay unmatched and look written
   differently from the matched ones, decoders are learned from the matched pairs and applied to them.
3. Every key-like column whose row's other text columns name identifiers of one format (`mine_examples`): the pairs
   found, and the decoders learned from them, scored on held-out pairs.
Then the failure review's identifier-join runs (results/failure-review, sub-issues J1/J5) of the held-out datasets are
listed next to what was found, so it can be read which failures the search reaches.
"""
from __future__ import annotations
import argparse, json, os, random, re, statistics, sys, time
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dabcheck import keysearch as ks
from dabcheck.dabdata import DABDataset
from dabcheck.stepcheck.probe import Executor, ProbeSkip

DAB = Path(os.environ.get('DAB_ROOT', Path.home() / 'DataAgentBench'))
DEV = {'cve', 'DEPS_DEV_V1', 'krama', 'yelp', 'usaspending'}
HELD_OUT = ['GITHUB_REPOS', 'PANCANCER_ATLAS', 'PATENTS', 'agnews', 'bookreview', 'civic_unstructured', 'crmarenapro',
            'googlelocal', 'imdb', 'music_brainz_20k', 'stockindex', 'stockmarket']
MAX = 200_000
PARTITIONS = 3
OUT = Path(os.environ['DAB_KEYS_DIR']) if os.environ.get('DAB_KEYS_DIR') else HERE / 'results' / 'heldout_keys'   # DAB_KEYS_DIR: another benchmark's results, kept apart


def columns(ds: DABDataset, ex: Executor):
    """{(table, column): ([distinct values as text], rows)} for every column, at most MAX values each."""
    out = {}
    # partitions of one table (stockmarket keeps one table per ticker with the same columns) are read as a sample of
    # PARTITIONS of them: they are one table to the agent, and pairing every partition with every other one is quadratic
    groups = defaultdict(list)
    for low, (alias, cols) in ex.catalog.tables.items(): groups[(alias, tuple(sorted(cols)))].append(low)
    keep = {low for lows in groups.values() for low in sorted(lows)[:PARTITIONS]}
    for low, (alias, cols) in ex.catalog.tables.items():
        if low not in keep: continue
        table = ex.catalog.real[low]
        if ds.kind(alias) == 'mongo':
            vals = defaultdict(set); n = Counter()
            try:
                for d in ds.documents(alias, table):
                    for c in cols:
                        v = d.get(c)
                        if isinstance(v, (str, int)):
                            n[c] += 1
                            if len(vals[c]) < MAX: vals[c].add(str(v))
            except Exception: continue
            for c in cols: out[(table, c)] = (sorted(vals[c]), n[c])
            continue
        try: total = ex.scalar(alias, f'SELECT COUNT(*) FROM "{table}"')
        except ProbeSkip: continue
        for c in cols:
            try: out[(table, c)] = ([str(r[0]) for r in ex.run(alias, f'SELECT DISTINCT "{c}" FROM "{table}" LIMIT {MAX}', MAX) if r[0] is not None], total)
            except ProbeSkip: continue
    return out


def key_like(vals, rows) -> bool:
    """Identifies rows: mostly distinct across the table's rows, short, holding digits, and not measurements (decimals)."""
    if len(vals) < 100 and (not rows or len(vals) < 0.5 * min(rows, MAX) or len(vals) < 20): return False
    some = vals[:2000]
    if sum(bool(re.fullmatch(r'-?\d+\.\d+', v)) for v in some) > 0.2 * len(some): return False
    if sum(bool(re.match(r'\s*(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})', v)) for v in some) > 0.5 * len(some): return False   # dates
    return statistics.median(len(v) for v in some) <= 48 and sum(any(ch.isdigit() for ch in v) for v in some) >= 0.8 * len(some)


def _tokens(name: str) -> set:
    return {t for t in re.split(r'[^a-z0-9]+', re.sub(r'([a-z])([A-Z])', r'\1_\2', name).lower()) if t and t not in ('id', 'c', 'key', 'ref', 'no', 'num')}


def plausible_pair(a, b, va, vb) -> bool:
    """Integer ids of unrelated tables overlap by range alone; such columns pair only when their names share a word
    (track_id ~ track_id, ContractID__c ~ Contract.Id). Keys that hold letters pair on their values."""
    ints = lambda v: sum(x.isdigit() for x in v[:500]) > 0.9 * min(len(v), 500)
    if ints(va) and ints(vb): return names_agree(a, b)     # refined with the uniqueness of each side in run_dataset
    return True


def names_agree(a, b) -> bool:
    """The column names share a word with each other or with the other table's name (track_id ~ track_id,
    movie_keyword.keyword_id ~ keyword.id), not only a table-name word on both sides."""
    ta, ca, tb, cb = _tokens(a[0]), _tokens(a[1]), _tokens(b[0]), _tokens(b[1])
    return bool((ta | ca) & (tb | cb)) and bool(ca & (tb | cb) or cb & (ta | ca))


_REF = re.compile(r'(?:^|[_\W]|(?<=[a-z]))(?:id|ref|key|code|no|num|nr)s?$', re.I)


def int_pair_ok(a, b, a_unique: bool, b_unique: bool) -> bool:
    """Integer keys pair by range alone, so the names have to say it: they share a word, and the side that refers to
    the other (the one that does not identify its rows; both when both do) is named like a reference (..._id, ...Ref,
    ...Key): review.review_id ~ user.review_count is a count that overlaps ids, not a join."""
    if not names_agree(a, b): return False
    refs = [c for c, u in ((a, a_unique), (b, b_unique)) if not u] or [a, b]
    return all(_REF.search(c[1]) for c in refs)


def digits(canon: dict) -> bool:
    """The canonical keys of a column are nearly all plain integers."""
    some = list(canon)[:500]
    return bool(some) and sum(k.isdigit() for k in some) > 0.9 * len(some)


def rows_of(ds, ex, table, key_col, limit=5000):
    """(key, other text values) for the rows of a table."""
    alias = ex.catalog.tables[table.lower()][0]; cols = ex.catalog.tables[table.lower()][1]
    if ds.kind(alias) == 'mongo':
        out = []
        for d in ds.documents(alias, table):
            if d.get(key_col) is None: continue
            out.append((str(d[key_col]), [str(d[c]) for c in cols if c != key_col and isinstance(d.get(c), str)]))
            if len(out) >= limit: break
        return out
    sel = ', '.join(f'"{c}"' for c in cols)
    try: rs = ex.run(alias, f'SELECT {sel} FROM "{table}" LIMIT {limit}', limit)
    except ProbeSkip: return []
    i = cols.index(key_col)
    return [(str(r[i]), [str(x) for j, x in enumerate(r) if j != i and isinstance(x, str)]) for r in rs if r[i] is not None]


def shape(v: str) -> str:
    return re.sub(r'(.)\1+', r'\1', ''.join('A' if c.isalpha() else '9' if c.isdigit() else c for c in v))


def review_joins():
    out = defaultdict(list)
    for f in sorted((HERE.parent / 'results' / 'failure-review').glob('*.json')):
        for q in json.loads(f.read_text()):
            for run, v in (q.get('runs') or {}).items():
                if v.get('passed') is False and set(v.get('sub_issues') or []) & {'J1', 'J5'}:
                    out[q['dataset']].append({'query': q['query'], 'run': run, 'sub_issues': v.get('sub_issues'), 'narrative': (v.get('narrative') or '')[:300]})
    return out


def run_dataset(name: str, workers: int, log) -> dict:
    ds = DABDataset(DAB, name); ex = Executor(ds, timeout=60)
    cols = columns(ds, ex)
    keys = {k: v[0] for k, v in cols.items() if key_like(*v)}
    primary = {k for k, v in cols.items() if k in keys and len(v[0]) >= 0.5 * min(v[1] or 1, MAX)}
    log(f'{name}: {len(cols)} columns, {len(keys)} key-like: {sorted(f"{t}.{c}" for t, c in keys)[:20]}')
    res = {'dataset': name, 'columns': len(cols), 'key_like': sorted(f'{t}.{c}' for t, c in keys), 'joins': [], 'mined': []}
    names = sorted(keys)
    maps = {k: ks.canonical_maps(keys[k]) for k in names}                     # once per column, not once per pair
    def unique(k):
        """The column identifies its table's rows. A column read only up to MAX distinct values is counted in SQL."""
        vals, rows = cols[k]
        if len(vals) < MAX or not rows or rows <= MAX: return len(vals) >= 0.95 * max(rows or 1, 1)
        if k not in counted:
            alias = ex.catalog.tables[k[0].lower()][0]
            try: counted[k] = ex.scalar(alias, f'SELECT COUNT(DISTINCT "{k[1]}") FROM "{k[0]}"') or 0
            except ProbeSkip: counted[k] = len(vals)
        return counted[k] >= 0.95 * rows
    counted = {}
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            # a join links a foreign key to a primary key: one side must identify its rows
            if a[0] == b[0] or not (a in primary or b in primary) or not plausible_pair(a, b, keys[a], keys[b]): continue
            r = ks.search_join(keys[a], keys[b], learn_decoders=False, a_maps=maps[a], b_maps=maps[b], a_unique=unique(a), b_unique=unique(b))
            small = min(r['a_keys'], r['b_keys'])
            if r['matches'] < max(20, 0.2 * small): continue
            # keys that become plain integers overlap by range alone (aka_name.id ~ keyword.id once 'kwd..2905' is read
            # as 2905): such a pair needs the names to agree, as integer columns do in plausible_pair
            if digits(maps[a][1][r['form_a']][0]) and digits(maps[b][1][r['form_b']][0]) and not int_pair_ok(a, b, unique(a), unique(b)): continue
            row = {'a': f'{a[0]}.{a[1]}', 'b': f'{b[0]}.{b[1]}', **{k: v for k, v in r.items() if not k.startswith('_')}}
            # unmatched keys of A written like the matched ones are a coverage gap; written differently, a decoding job
            ma = maps[a][1][r['form_a']][0]; bset = maps[b][1][r['form_b']][0].keys()
            matched = [v for k, vs in ma.items() if k in bset for v in vs]; unmatched = [v for k, vs in ma.items() if k not in bset for v in vs]
            sm, su = Counter(map(shape, matched)), Counter(map(shape, unmatched))
            novel = sum(n for s, n in su.items() if s not in sm) / max(len(unmatched), 1)
            row['unmatched_written_differently'] = round(novel, 3)
            if unmatched and novel >= 0.3 and len(matched) >= 30:
                r2 = ks.search_join(keys[a], keys[b], learn_decoders=True, workers=workers, a_maps=maps[a], b_maps=maps[b], a_unique=unique(a), b_unique=unique(b))
                row.update({k: v for k, v in r2.items() if not k.startswith('_') and k not in row})
            res['joins'].append(row)
            log(f'  join {row["a"]} ~ {row["b"]}: raw {r["raw_matches"]}, {r["form_a"]} / {r["form_b"]} -> {r["matches"]} of {small}'
                + (f'; decoded {row.get("decoded_unmatched")} more' if 'decoded_unmatched' in row else ''))
    for (t, c) in names:
        rows = rows_of(ds, ex, t, c)
        if not rows: continue
        pairs, rep = ks.mine_examples(rows)
        if len(pairs) < 40: continue
        # pairs that are the same id written the same way teach nothing: only keys that differ from their named id
        diff = [(k, v) for k, v in pairs if ks.CANONICAL_FORMS['letters and digits only, lower case'](k) != ks.CANONICAL_FORMS['letters and digits only, lower case'](v)]
        item = {'column': f'{t}.{c}', 'format': rep['chosen'], 'pairs': len(pairs), 'pairs_written_differently': len(diff)}
        if len(diff) >= 40:
            random.Random(0).shuffle(diff); cut = int(0.7 * len(diff))
            dec = ks.learn(diff[:cut], min_support=3, workers=workers)
            test = diff[cut:]
            right = sum(1 for k, v in test if dec.decode(k) == {v})
            item.update(templates=[str(x) for x in dec.templates][:10], heldout_right=right, heldout=len(test))
        res['mined'].append(item)
        log(f'  mined {t}.{c}: {item}')
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--datasets', nargs='*', default=HELD_OUT)
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--report', action='store_true', help='only merge the per-dataset results into heldout_keys.{json,md}')
    args = ap.parse_args()
    t0 = time.time(); log = lambda m: print(f'[{time.time() - t0:7.1f}s] {m}', flush=True)
    rev = review_joins()
    OUT.mkdir(parents=True, exist_ok=True)
    for name in ([] if args.report else args.datasets):
        if not (DAB / f'query_{name}').exists(): continue
        try: r = run_dataset(name, args.workers, log)
        except Exception as e: r = {'dataset': name, 'error': f'{type(e).__name__}: {e}'[:300]}; log(f'{name}: {r["error"]}')
        r['held_out'] = name not in DEV
        r['review_join_failures'] = rev.get(name, [])
        r['seconds'] = round(time.time() - t0, 1)
        (OUT / f'{name}.json').write_text(json.dumps(r, indent=1, default=str))       # each dataset kept as it finishes
    if os.environ.get('DAB_KEYS_DIR'): return      # the merged report covers DAB only
    out = [json.loads((OUT / f'{n}.json').read_text()) for n in HELD_OUT + sorted(DEV) if (OUT / f'{n}.json').exists()]
    (HERE / 'results' / 'heldout_keys.json').write_text(json.dumps(out, indent=1, default=str))
    md = ['# Key search on held-out datasets', '', 'Frozen `dabcheck.keysearch`, a dataset name as the only input (`experiments/exp_heldout_keys.py`).', '',
          '| Dataset | Key-like columns | Joins found (raw -> canonical; decoded) | Mined examples | Review: J1/J5 wrong runs |', '|---|---|---|---|---|']
    for r in out:
        if 'error' in r: md.append(f"| {r['dataset']} | error: {r['error'][:80]} | | | {len(r['review_join_failures'])} |"); continue
        joins = '<br>'.join(f"{j['a']} ~ {j['b']}: {j['raw_matches']} -> {j['matches']} ({j['form_a']} / {j['form_b']})"
                            + (f"; +{j['decoded_unmatched']} decoded" if 'decoded_unmatched' in j else '') for j in r['joins']) or '-'
        mined = '<br>'.join(f"{m['column']}: {m['pairs']} pairs as {m['format']}" + (f", held-out {m['heldout_right']}/{m['heldout']}" if 'heldout' in m else '')
                            for m in r['mined']) or '-'
        md.append(f"| {r['dataset']} | {len(r['key_like'])} | {joins} | {mined} | {len(r['review_join_failures'])} |")
    (HERE / 'results' / 'heldout_keys.md').write_text('\n'.join(md) + '\n')
    log('wrote results/heldout_keys.{json,md}')


if __name__ == '__main__':
    main()
