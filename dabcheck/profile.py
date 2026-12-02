"""Data profile for the prompt: what a sample of every column looks like, before the agent writes any query.

    text = profile_text('PANCANCER_ATLAS', dab_root, joins=[...])

The agent is given the database description, which says what the columns mean, not what their values look like.
Several failures turn on that difference (a placeholder like '[Not Available]' that lives in one column and not in
the one the agent groups by; an amount column whose values are mostly prose; keys written several ways). The profile
states, per column and only when it is notable: placeholder values and how often they occur, the few values of a
low-cardinality column, mixed spellings (value shapes), a quantity-named column whose values are mostly not numbers,
free text, names that look like variants of one another (a qualifier or a leading year added, one character apart,
the same words in another order), and documents whose text reports as past an event dated after the document's own
date. Joins whose keys match only after a canonical rewrite (the key search) are listed too. Computed from the
data alone (a sample of FROZEN['sample'] rows per table, extractprofile.load_tables); no question is read.
"""
from __future__ import annotations
import datetime as dt
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import extractprofile as xp
from .derive import distinct_values

PLACEHOLDER = re.compile(r'(?i)^\s*(?:\[[^\]]{2,40}\]|n/?a|none|null|nan|unknown|unspecified|not available|not applicable|-+|\?+|tbd|missing)\s*$')
QUANTITY_NAME = re.compile(r'(?i)amount|price|cost|total|value|count|number|qty|quantity|revenue|salary|budget|score|rating|stars|forks|size|weight')
NUMBER = re.compile(r'^\s*[-+$€£]?\s*\d[\d,]*(?:\.\d+)?\s*(?:%|[kKmMbB])?\s*$')
MAX_CHARS = 14000
FULL_SCAN_ROWS = 200_000          # tables up to this size are scanned in full for rare placeholders


def _shape(v: str) -> str:
    return re.sub(r'(.)\1+', r'\1', ''.join('A' if c.isalpha() else '9' if c.isdigit() else c for c in v.strip()))[:24]


def column_facts(name: str, vals: Sequence[Any], n_rows: Optional[int], every: Sequence[Any] = ()) -> List[str]:
    """The notable facts of one column, in short phrases (empty when nothing is notable)."""
    facts: List[str] = []
    n = len(vals)
    if n == 0: return facts
    strs = [v for v in vals if isinstance(v, str)]
    empty = sum(1 for v in vals if v is None or (isinstance(v, str) and not v.strip()))
    if empty >= 0.10 * n: facts.append(f'{round(100 * empty / n)}% empty or null')
    ph = Counter(v.strip() for v in strs if PLACEHOLDER.match(v))
    for v in every:                                   # rare placeholders the sample missed, from the column's distinct values
        if isinstance(v, str) and PLACEHOLDER.match(v) and v.strip() not in ph: ph[v.strip()] = 0
    if ph:
        facts.append('placeholders ' + ', '.join(f"'{k}' ({round(100 * c / n)}%)" if c >= 0.01 * n else f"'{k}'" for k, c in ph.most_common(4)))
    distinct = Counter(str(v) for v in vals if v is not None and str(v).strip())
    if 2 <= len(distinct) <= 8 and n >= 20:
        facts.append('values ' + ', '.join(f"'{k[:40]}'" for k, _ in distinct.most_common(8)))
    if strs:
        kind = xp.column_kind(vals)
        num = sum(1 for v in strs if NUMBER.match(v))
        if QUANTITY_NAME.search(name) and num < 0.5 * len(strs) and kind not in ('date', 'json', 'document'):
            ex = next((v for v in strs if not NUMBER.match(v) and not PLACEHOLDER.match(v)), '')
            facts.append(f"only {round(100 * num / len(strs))}% of values are numbers; the rest are text like '{ex[:70]}'")
        if kind in ('key', 'date') and len(distinct) > 8 and num < 0.9 * len(strs):     # numbers differ in length, not in spelling
            shapes = Counter(_shape(v) for v in strs if v.strip() and not PLACEHOLDER.match(v))
            top = [(s, c) for s, c in shapes.most_common(4) if c >= 0.03 * len(strs)]
            if len(top) >= 2 and top[1][1] >= 0.05 * len(strs):
                ex = {s: next(v for v in strs if _shape(v) == s) for s, _ in top}
                facts.append('written several ways: ' + ', '.join(f"'{ex[s][:30]}' ({round(100 * c / len(strs))}%)" for s, c in top))
        if kind == 'prose': facts.append(f'free text (median {sorted(len(v) for v in strs)[len(strs) // 2]} characters)')
        elif kind == 'document': facts.append('long documents')
    return facts


YEAR = re.compile(r'^(?:19|20)\d\d$')
MAX_QUALIFIER = 3                 # tokens a qualifier may add ('fema', 'caloes', 'project')
QUALIFIER_SEEN = 3                # names a tail must be added to before it counts as a qualifier


def _tokens(v: str) -> tuple:
    return tuple(t for t in re.split(r'[^0-9a-z]+', v.lower()) if t)


def name_variants(values: Sequence[Any]) -> Dict[str, List[tuple]]:
    """Pairs of distinct values that may name one thing: one is the other with up to MAX_QUALIFIER trailing tokens or a
    leading year added ('qualifier'); one character apart in a long value ('typo'); the same tokens in another order
    ('order'). Only for columns of 20 to 5000 distinct short names."""
    vals = sorted({v.strip() for v in values if isinstance(v, str) and v.strip()})
    out: Dict[str, List[tuple]] = {'qualifier': [], 'typo': [], 'order': []}
    if not 20 <= len(vals) <= 5000: return out
    toks = {v: _tokens(v) for v in vals}
    # names made of words (project, place, product names); paths, URLs, refs and dotted identifiers are left out
    wordy = sum(1 for v, t in toks.items() if not re.search(r'[/.:@]', v) and 2 <= len(t) <= 12
                and sum(1 for w in t if w.isalpha() and len(w) >= 3) >= 2)
    if wordy < 0.8 * len(vals): return out
    toks = {v: t for v, t in toks.items() if len(t) >= 2}           # one-word names, and scripts other than Latin: left out
    core = {v: t[1:] if len(t) > 2 and YEAR.match(t[0]) else t for v, t in toks.items()}
    by_core = defaultdict(list)
    for v, c in core.items(): by_core[c].append(v)
    tails, years = defaultdict(list), []
    for v, c in core.items():
        for k in range(max(2, len(c) - MAX_QUALIFIER), len(c)):
            if c[:k] in by_core: tails[c[k:]].append((by_core[c[:k]][0], v)); break
        else:
            if by_core[c][0] != v: years.append((by_core[c][0], v))
    # a qualifier is a tail the column adds to several names ('fema project'), not one name's own last words
    out['qualifier'] = years + [p for t, ps in sorted(tails.items(), key=lambda x: -len(x[1])) if len(ps) >= QUALIFIER_SEEN for p in ps]
    by_bag = defaultdict(list)
    for v, t in toks.items():
        if len(t) >= 2: by_bag[tuple(sorted(t))].append(v)
    out['order'] = [(g[0], w) for g in by_bag.values() for w in g[1:] if toks[w] != toks[g[0]]]
    buckets = defaultdict(list)
    for v in toks:
        if len(v) >= 12: buckets[(v[:4].lower(), len(_tokens(v)))].append(v)
    for b in buckets.values():
        for i, a in enumerate(b):
            for c in b[i + 1:]:
                if abs(len(a) - len(c)) <= 1 and core[a] != core[c] and _typo(toks[a], toks[c]): out['typo'].append((a, c))
    return out


def _typo(ta: tuple, tb: tuple) -> bool:
    """One word misspelt: the same words but one, and that one (a word of 4+ letters, not a number) one edit apart."""
    diff = [(x, y) for x, y in zip(ta, tb) if x != y]
    return len(ta) == len(tb) and len(diff) == 1 and all(len(w) >= 4 and w.isalpha() for w in diff[0]) and _one_edit(*diff[0])


def _one_edit(a: str, b: str) -> bool:
    if a == b: return False
    if len(a) > len(b): a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]: i += 1
    return a[i + (len(a) == len(b)):] == b[i + 1:]


def variant_fact(pairs: Dict[str, List[tuple]], docs: Sequence[tuple] = ()) -> Optional[str]:
    """One profile phrase for the pairs of name_variants; a pair named separately in one document is marked so."""
    parts = []
    for kind, label in (('qualifier', 'with a qualifier or a leading year added'), ('typo', 'one character apart'),
                        ('order', 'the same words in another order')):
        ps = pairs.get(kind) or []
        if not ps: continue
        ex = ', '.join(f"'{a[:40]}' / '{b[:50]}'" for a, b in ps[:3])
        sep = [(a, b, d) for a, b in ps[:50] if (d := _apart_in(docs, a, b))]
        note = f"; listed as two items in one document: '{sep[0][0][:40]}' / '{sep[0][1][:40]}' ({sep[0][2]})" if sep else ''
        parts.append(f'{len(ps)} {label} ({ex}{note})')
    if not parts: return None
    return 'values that may name one thing: ' + '; '.join(parts) + ' - decide which are one entity before grouping'


def _apart_in(docs: Sequence[tuple], a: str, b: str) -> Optional[str]:
    """The id of a document that names both a and b (word order kept), each outside the other."""
    ta, tb = ' '.join(_tokens(a)), ' '.join(_tokens(b))
    for did, text in docs:
        if ta in text and tb in text and ta not in tb and tb not in ta: return str(did)
    return None


MONTH = r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?'
DATE_TEXT = re.compile(r'\b' + MONTH + r'\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:19|20)\d\d)\b')
STATED = re.compile(r'(?i)\b(?:meeting|report|issue|publication|filing|prepared|letter)\s+date[d]?\s*:?\s*$|(?:^|\n)\s*date\s*:\s*$')
HEAD_CHARS = 600                  # a document's own date is stated in its head
PAST = re.compile(r'(?i)\b(was|were|had|has been|have been)\b|\b(?:held|approved|awarded|received|completed|adopted|accepted|'
                  r'directed|executed|issued|released|signed|opened|met|submitted)\b')
FUTURE = re.compile(r'(?i)\b(will|shall|scheduled|anticipated|expected|planned|estimated|tentative\w*|deadline|due|until|'
                    r'through|extend\w*|by|pending|proposed|upcoming|future)\b')


def _date(m) -> Optional[dt.date]:
    try: return dt.datetime.strptime(f'{m.group(1)[:3]} {m.group(2)} {m.group(3)}', '%b %d %Y').date()
    except ValueError: return None


def stale_documents(docs: Sequence[tuple], slack_days: int = 14) -> List[str]:
    """Documents whose own date (the first date after a 'date:' label, else the first date) is earlier than an event the
    text reports as past: a sentence that names a later date in the past tense, with no word of plan or deadline."""
    out = []
    for did, text in docs:
        ms = [(m, _date(m)) for m in DATE_TEXT.finditer(text)]
        ms = [(m, d) for m, d in ms if d]
        if not ms: continue
        own = next((d for m, d in ms if m.start() < HEAD_CHARS and STATED.search(text[max(0, m.start() - 30):m.start()])), None)
        if own is None: continue                      # no stated date of its own (a log of dated records, an article)
        for m, d in ms:
            if (d - own).days <= slack_days: continue
            a = max(text.rfind('. ', 0, m.start()), text.rfind('\n\n', 0, m.start())) + 1
            b = text.find('. ', m.end()); b = len(text) if b < 0 else b
            sent = re.sub(r'\s+', ' ', text[a:b + 1]).strip()
            if PAST.search(sent) and not FUTURE.search(sent):
                out.append(f"{did}: dated {own.isoformat()}, but reports as past: '{sent[:160]}'"); break
    return out


def long_texts(tables, name: str, root, max_docs: int = 5000) -> Dict[tuple, List[tuple]]:
    """{(table, column): [(document id, text)]} for the long text fields: Mongo fields that load_tables keeps out of its
    sample rows (read again from the dump, with the document's own '...id' field as its id) and document columns of the
    other tables (every row when the table is small, else the sample)."""
    import glob, yaml
    out: Dict[tuple, List[tuple]] = defaultdict(list)
    d = Path(root) / f'query_{name}'
    cfg = yaml.safe_load((d / 'db_config.yaml').read_text())['db_clients']
    for alias, c in cfg.items():
        if c['db_type'] != 'mongo': continue
        folder = d / (c.get('dump_folder') or c.get('db_path') or '')
        import bson
        for f in sorted(glob.glob(str(folder / '*.bson')) + glob.glob(str(folder / '*' / '*.bson'))):
            with open(f, 'rb') as fh:
                for n, doc in enumerate(bson.decode_file_iter(fh)):
                    if n >= max_docs: break
                    did = next((v for k, v in doc.items() if k != '_id' and re.search(r'(?i)id$', k) and isinstance(v, (str, int))), n)
                    for k, v in doc.items():
                        if isinstance(v, str) and len(v) >= xp.FROZEN['doc_min_len']: out[(f'{alias}.{Path(f).stem}', k)].append((did, v))
    for t in tables:
        if t.source == 'mongo': continue
        for c in xp._doc_columns(t):
            out[(t.name, c)] = [(k, v) for k, v in enumerate(xp._all_values(t, c)[:max_docs]) if isinstance(v, str)]
    return out


def profile_text(name: str, root, joins: Sequence[Dict[str, Any]] = ()) -> str:
    tables, notes = xp.load_tables(name, Path(root))
    groups: Dict[tuple, List[Any]] = {}
    for t in tables: groups.setdefault(tuple(sorted(t.columns)), []).append(t)
    lines: List[str] = []
    texts = long_texts(tables, name, root)
    docs = [(did, ' '.join(_tokens(v))) for vs in texts.values() for did, v in vs]
    for cols, ts in groups.items():
        t = ts[0]
        sample = xp._sample(t.rows, xp.FROZEN['sample'], xp.FROZEN['seed'])
        per = []
        full = t.complete or (t.n_rows or 0) <= FULL_SCAN_ROWS
        for i, c in enumerate(t.columns):
            col = [r[i] for r in sample]
            every = distinct_values(t, c, 5000) if full and any(isinstance(v, str) for v in col) else ()
            long = texts.get((t.name, c))
            if long and t.source == 'mongo': col = [v for _, v in long]      # the rows hold None for a long field
            f = column_facts(c, col, t.n_rows, every)
            kind = xp.column_kind(col) if any(isinstance(v, str) for v in col) else ''
            if kind in ('key', 'name') and every:
                vf = variant_fact(name_variants(every), docs)
                if vf: f.append(vf)
            if long:
                stale = stale_documents(long)
                if stale: f.append(f'{len(stale)} document(s) report as past an event after their own date: ' + ' | '.join(stale[:3]))
            if f: per.append(f'  - {c}: ' + '; '.join(f))
        if not per: continue
        label = t.name if len(ts) == 1 else f'{t.name} (and {len(ts) - 1} more tables with the same columns)'
        lines.append(f'- {label}, {t.n_rows if t.n_rows is not None else "?"} rows:')
        lines += per
    gain = [j for j in joins if j.get('matches', 0) > j.get('raw_matches', 0)]
    if gain:
        lines.append('- keys that match only once rewritten (as written -> after the rewrite):')
        lines += [f"  - {j['a']} = {j['b']}: {j['raw_matches']} -> {j['matches']} ({j['form_a']} / {j['form_b']})" for j in gain[:12]]
    if not lines: return ''
    head = ('DATA PROFILE (computed from a sample of each table before any question was read; only notable columns are '
            'listed: placeholders, empty values, the values of small columns, columns written several ways, free text):\n')
    text = head + '\n'.join(lines)
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS].rsplit('\n', 1)[0] + '\n  ... (profile cut)'
