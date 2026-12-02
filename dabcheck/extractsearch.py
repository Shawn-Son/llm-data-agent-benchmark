"""Search for the programs that read numbers, dates and labels out of free text, chosen by invariants that hold in the data.

An agent that has to read "73,499 stars", "a stars count of 57779" and "starred by 1835 users" out of one text column writes
one regex, `(\\d+) stars`, and nothing tells it that the regex reads 499 from the first phrase and nothing from the other two.
The same happens with dates written in a dozen shapes ("20080729000000", "05-08-01 00-00-00", "Jun28, 2015") and with label
lists embedded in prose. `keysearch` searches decoders for identifier keys; this module does the same for extraction:

1. Learn the phrasings from the data. For a numeric field named by an anchor word ('stars'), every occurrence of the anchor
   (and its inflections: star, starred, ...) is paired with the closest number on each side, inside one clause and at most
   a few words away; the words in between form a template ("N stars", "stars count of N", "starred by N"). Dates are
   grouped by shape (digits -> 9, month names -> M) and every field order consistent with the shape's separators is a
   candidate format. Labels are the title-case items of comma lists.
2. Programs are alternations of templates (priority order) under a number grammar (plain digits, thousands separators,
   decimals, space-grouped thousands), a field order per date shape, or a list segmenter plus optional vocabulary pass.
3. Programs are chosen by objectives computed on the data alone, never on an answer:
   - coverage: the share of rows that mention the anchor and get a value;
   - no truncation: a capture must not be a piece of a longer number in the text ('522' of '30,522');
   - one value per row: the templates that fire in one row must agree;
   - disjointness: a number claimed by the 'stars' program must not also be claimed by the 'forks' program;
   - for dates, every value of a shape must parse, and the year/month distribution of an ambiguous shape must agree with
     the distribution of the values whose reading is unambiguous;
   - for labels, items must recur across rows and look like labels (title case, no digits, no state codes).
   Templates of all anchors of a column are added jointly and greedily, one (anchor, template) at a time, while the summed
   score (rows read - 2 x rows with a conflict) rises; ties go to the template with fewer words between number and anchor.

`numbers_in`, `constants`, `ratio_pairs` and `search_ratio_records` handle records with several unlabelled numbers (a count
and a rate per 100K for two kinds of report): the grammar is chosen by the invariant count / rate = population / 100K, the
same for both pairs of one row. That invariant cannot fix the roles (c1/r1 = c2/r2 is also c1/c2 = r1/r2), so every
consistent pairing is returned and the caller picks one with a second source (see experiments/exp_extract_search.py).

Numbers glued to letters ('r2', 'H2O') are identifiers, not quantities. Nothing here reads a benchmark answer.
"""
from __future__ import annotations
import calendar, itertools, math, re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# ------------------------------------------------------------------ number grammars

_LB = r'(?<![\dA-Za-z])(?<!\d[,.])'   # not inside a number, not glued to a word ('r2'); the naive grammar has no guard
GRAMMARS: Dict[str, str] = {
    'digits': r'\d+',                                                                     # what agents write: (\d+) stars
    'comma': _LB + r'(?:\d{1,3}(?:,\d{3})+|\d+)',
    'comma_dec': _LB + r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?',
    'comma_space_dec': _LB + r'(?:\d{1,3}(?:,\d{3})+|\d{1,3}(?: \d{3})+(?!\d)|\d+)(?:\.\d+)?',
}
GRAMMAR_ORDER = list(GRAMMARS)
# the widest reading of a number in text: used to detect truncated captures, whatever grammar a program uses
_WIDE = re.compile(r'(?<![\d.,A-Za-z])(?:\d{1,3}(?:,\d{3})+(?!\d)|\d{1,3}(?: \d{3})+(?!\d)|\d+)(?:\.\d+)?')
_SCALE = re.compile(r'\s?([kK])\b')


def parse_num(s: str) -> Optional[float]:
    s = s.replace(',', '').replace(' ', '')
    try: v = float(s)
    except ValueError: return None
    return int(v) if v.is_integer() else v


def wide_numbers(text: str) -> List[Tuple[int, int]]:
    return [m.span() for m in _WIDE.finditer(text)]


def truncated(span: Tuple[int, int], wide: Sequence[Tuple[int, int]]) -> bool:
    """A capture strictly inside a longer number of the text ('522' of '30,522', '793' of '2 793')."""
    a, b = span
    return any(x <= a and b <= y and (x, y) != (a, b) for x, y in wide)


def numbers_in(text: str, grammar: str = 'comma_space_dec', exclude: Sequence[Tuple[int, int]] = (), scale: bool = True) -> List[Tuple[Tuple[int, int], float]]:
    """Every number of `text` under `grammar`, outside the `exclude` spans; '100K' reads 100000 when `scale`."""
    out = []
    for m in re.finditer(GRAMMARS[grammar], text):
        a, b = m.span()
        if any(x < b and a < y for x, y in exclude): continue
        v = parse_num(m.group(0))
        if v is None: continue
        if scale:
            s = _SCALE.match(text, b)
            if s: v, b = v * 1000, s.end()
        out.append(((a, b), v))
    return out


def constants(rows: Sequence[Sequence[float]], share: float = 0.3) -> set:
    """Values present in at least `share` of the rows: units such as 'per 100K' / 'per 100,000', not data."""
    n = len(rows); c = Counter(v for r in rows for v in set(r))
    return {v for v, k in c.items() if n and k / n >= share}


def ratio_pairs(values: Sequence[float], n_pairs: int = 2, tol: float = 0.02) -> Optional[Dict[str, Any]]:
    """Split `values` into `n_pairs` (count, rate) pairs, count >= rate, whose ratios count/rate agree within `tol`
    (relative; the rounding of an integer rate r adds about 0.5 / r). Returns the best pairing {pairs: [(count, rate), ...]
    in text order of the count, index, ratio, spread, alternatives} or None.

    The invariant fixes the number grammar but not the roles: c1/r1 = c2/r2 is the same equation as c1/c2 = r1/r2, so
    with two pairs the pairing {(c1, c2), (r1, r2)} is always consistent too. `alternatives` lists every consistent pairing
    (best first); choosing among them needs a second source, e.g. the population that count / rate * 100K implies."""
    if len(values) != 2 * n_pairs: return None
    idx = list(range(len(values))); found = []
    for perm in itertools.permutations(idx):
        pairs = [(perm[2 * k], perm[2 * k + 1]) for k in range(n_pairs)]
        if any(values[c] < values[r] or values[r] <= 0 for c, r in pairs): continue
        if sorted(c for c, _ in pairs) != [c for c, _ in pairs]: continue           # canonical order: counts in text order
        ratios = [values[c] / values[r] for c, r in pairs]
        lo, hi = min(ratios), max(ratios)
        slack = tol + max(0.5 / values[r] for _, r in pairs)
        spread = (hi - lo) / hi
        if spread <= slack:
            found.append({'pairs': [(values[c], values[r]) for c, r in pairs], 'index': pairs, 'ratio': sum(ratios) / len(ratios), 'spread': spread})
    if not found: return None
    found.sort(key=lambda f: f['spread'])
    return {**found[0], 'alternatives': found}


def search_ratio_records(texts: Sequence[str], excludes: Optional[Sequence[Sequence[Tuple[int, int]]]] = None, n_pairs: int = 2,
                         grammars: Sequence[str] = GRAMMAR_ORDER, tol: float = 0.02) -> Dict[str, Any]:
    """Records that carry `n_pairs` (count, rate) pairs as unlabelled numbers. For each number grammar: drop the spans in
    `excludes` (dates), drop the constants (values in >= 30% of rows: 'per 100K'), and count the rows whose numbers split
    into pairs with one common count/rate ratio. The grammar with the most such rows wins (ties: the simpler grammar).
    Returns {'grammar', 'constants', 'records' (per row: ratio_pairs result + 'spans' or None), 'per_grammar'}."""
    excludes = excludes or [()] * len(texts)
    per, best = {}, None
    for g in grammars:
        found = [numbers_in(t or '', g, ex) for t, ex in zip(texts, excludes)]
        const = constants([[v for _, v in f] for f in found])
        recs, trunc = [], 0
        for t, f in zip(texts, found):
            f = [(sp, v) for sp, v in f if v not in const]
            wide = wide_numbers(t or '')
            if any(truncated(sp, wide) for sp, _ in f): trunc += 1
            r = ratio_pairs([v for _, v in f], n_pairs, tol)
            if r:
                for alt in [r] + r['alternatives']: alt['spans'] = [(f[c][0], f[k][0]) for c, k in alt['index']]
            recs.append(r)
        ok = sum(1 for r in recs if r)
        per[g] = {'rows_paired': ok, 'rows': len(texts), 'rows_with_truncated_numbers': trunc, 'constants': sorted(const),
                  'numbers_per_row': dict(Counter(len([1 for _, v in f if v not in const]) for f in found).most_common(6))}
        if best is None or ok > best[1]: best = (g, ok, const, recs)
    return {'grammar': best[0], 'constants': sorted(best[2]), 'records': best[3], 'per_grammar': per}


# ------------------------------------------------------------------ anchored numeric fields

_SUFFIXES = ('', 's', 'es', 'ed', 'red', 'd', 'ing', 'ring', 'gazers')
_TOK = re.compile(r'(?P<num>' + _WIDE.pattern + r')|(?P<word>[A-Za-z]+(?:[\'’][A-Za-z]+)?)|(?P<punct>[^\sA-Za-z\d])')


def stem(anchor: str) -> str:
    a = anchor.lower()
    return a[:-1] if a.endswith('s') and not a.endswith('ss') else a


def anchor_forms(anchor: str) -> str:
    """Regex of the anchor's inflections: stars -> star|stars|starred|starring|stargazers, forks -> fork|forks|forked."""
    s = re.escape(stem(anchor))
    return s + r'(?:' + '|'.join(x for x in _SUFFIXES if x) + r')?'


@dataclass(frozen=True)
class Template:
    side: str                  # 'L': number before the anchor ("N stars"); 'R': anchor then number ("stars count of N")
    form: str                  # the anchor word as written, plural folded ('star', 'starred', 'fork', 'forked')
    gap: Tuple[str, ...]       # lowercase words between number and anchor

    def _plural(self) -> bool:                       # a folded stem also reads its plural; an inflection is literal
        return not self.form.endswith(('ed', 'ing', 'gazers'))

    def readable(self) -> str:
        f = self.form + ('(s)' if self._plural() else '')
        parts = ['N', *self.gap, f] if self.side == 'L' else [f, *self.gap, 'N']
        out = parts[0]
        for a, b in zip(parts, parts[1:]): out += ('' if '-' in (a, b) else ' ') + b
        return out

    def regex(self, grammar: str) -> str:
        g = r'(?P<v>' + GRAMMARS[grammar] + r')'
        form = re.escape(self.form) + (r's?' if self._plural() else '')
        pieces = [re.escape(w) for w in self.gap]
        seq = [g, *pieces, form] if self.side == 'L' else [form, *pieces]
        raw = ['N', *self.gap, 'F'] if self.side == 'L' else ['F', *self.gap]
        rx = seq[0]
        for (a, b), piece in zip(zip(raw, raw[1:]), seq[1:]):    # a hyphen joins without spaces: '2526-byte'
            rx += (r'\s*' if '-' in (a, b) else r'\s+') + piece
        if self.side == 'L':
            return rx + r'\b'
        return r'\b' + rx + (r'\s*-\s*' if self.gap and self.gap[-1] == '-' else r'\s*:?\s+') + g + r'(?!\d)'


def _fold_form(word: str, st: str) -> Optional[str]:
    w = word.lower()
    if not w.startswith(st) or w[len(st):] not in _SUFFIXES: return None
    if w[len(st):] in ('s', 'es'): return st
    return w


def learn_templates(texts: Iterable[str], anchor: str, window: int = 3) -> Counter:
    """Templates seen around the anchor, with the number of rows each occurs in. A template joins an anchor word to the
    closest number on one side, at most `window` words away, without crossing punctuation or another number."""
    st = stem(anchor); out: Counter = Counter()
    for text in texts:
        toks = [(m.lastgroup, m.group(0)) for m in _TOK.finditer(text or '')]
        seen = set()
        for i, (kind, tok) in enumerate(toks):
            if kind != 'word': continue
            form = _fold_form(tok, st)
            if form is None: continue
            for side, step in (('L', -1), ('R', 1)):
                gap: List[str] = []; j = i + step
                while 0 <= j < len(toks) and len(gap) <= window:
                    k, t = toks[j]
                    if k == 'num':
                        key = Template(side, form, tuple(gap[::-1] if side == 'L' else gap))
                        if key not in seen: seen.add(key); out[key] += 1
                        break
                    if k == 'punct':                  # a template stays inside one clause; 'count: 12' and '2526-byte' are allowed
                        if side == 'R' and t == ':' and j + 1 < len(toks) and toks[j + 1][0] == 'num': j += step; continue
                        if side == 'L' and t == '-' and not gap and 0 <= j - 1 and toks[j - 1][0] == 'num': gap.append('-'); j += step; continue
                        break
                    if _fold_form(t, st) is not None: break
                    gap.append(t.lower()); j += step
    return out


@dataclass
class NumericProgram:
    anchor: str
    grammar: str
    templates: List[Template] = field(default_factory=list)

    def __post_init__(self):
        self._rx = [re.compile(t.regex(self.grammar), re.I) for t in self.templates]

    def readable(self) -> str:
        return f"[{self.grammar}] " + ' | '.join(t.readable() for t in self.templates)

    def captures(self, text: str) -> List[Tuple[int, Tuple[int, int], Any]]:
        out = []
        for k, rx in enumerate(self._rx):
            for m in rx.finditer(text or ''):
                v = parse_num(m.group('v'))
                if v is not None: out.append((k, m.span('v'), v))
        return out

    def extract(self, text: str) -> Optional[Any]:
        """The value of the highest-priority template that fires (first match in the text)."""
        caps = self.captures(text)
        if not caps: return None
        k0 = min(k for k, _, _ in caps)
        return min((sp[0], v) for k, sp, v in caps if k == k0)[1]


def evaluate(program: NumericProgram, texts: Sequence[str], others: Sequence[set] = ()) -> Dict[str, Any]:
    """Data-only objectives of a numeric program on a column. `others`: per row, spans claimed by other anchors' programs."""
    form_rx = re.compile(r'\b' + anchor_forms(program.anchor) + r'\b', re.I)
    mention = covered = multi = trunc = stolen = agree = 0
    unread, conflicts = [], []
    for i, t in enumerate(texts):
        t = t or ''
        if not form_rx.search(t): continue
        mention += 1
        caps = program.captures(t)
        if not caps:
            if len(unread) < 5: unread.append(t[:200])
            continue
        covered += 1
        vals = {v for _, _, v in caps}
        if len({k for k, _, _ in caps}) > 1 and len(vals) == 1: agree += 1
        if len(vals) > 1:
            multi += 1
            if len(conflicts) < 5: conflicts.append({'text': t[:200], 'values': sorted(vals)})
        wide = wide_numbers(t)
        if any(truncated(sp, wide) for _, sp, _ in caps): trunc += 1
        if others and any(sp in others[i] for _, sp, _ in caps): stolen += 1
    score = covered - 2 * (multi + trunc + stolen)
    return {'mention_rows': mention, 'covered': covered, 'coverage': covered / mention if mention else 0.0, 'multi_value_rows': multi,
            'truncated_rows': trunc, 'claimed_by_other_anchor_rows': stolen, 'agreeing_rows': agree, 'score': score,
            'unread_samples': unread, 'conflict_samples': conflicts}


class _Column:
    """Captures of every candidate template on a column under one grammar, computed once: row -> [(span, value, truncated)]."""

    def __init__(self, texts: Sequence[str], grammar: str, cands: Dict[str, List[Template]]):
        self.n = len(texts); self.grammar = grammar
        wide: Dict[int, List[Tuple[int, int]]] = {}
        self.caps: Dict[Tuple[str, Template], Dict[int, List[Tuple[Tuple[int, int], Any, bool]]]] = {}
        for a, ts in cands.items():
            for t in ts:
                rx = re.compile(t.regex(grammar), re.I); rows: Dict[int, list] = {}
                for i, txt in enumerate(texts):
                    got = []
                    for m in rx.finditer(txt):
                        v = parse_num(m.group('v'))
                        if v is None: continue
                        if i not in wide: wide[i] = wide_numbers(txt)
                        got.append((m.span('v'), v, truncated(m.span('v'), wide[i])))
                    if got: rows[i] = got
                self.caps[(a, t)] = rows
        self.mention = {a: [bool(re.search(r'\b' + anchor_forms(a) + r'\b', txt, re.I)) for txt in texts] for a in cands}


def _row_score(caps, others: set, mention: bool) -> int:
    """Per row: +1 when read, -2 for each of: several values, a truncated capture, a number another field also reads."""
    if not mention or not caps: return 0
    bad = (len({v for _, v, _ in caps}) > 1) + any(tr for _, _, tr in caps) + any(sp in others for sp, _, _ in caps)
    return 1 - 2 * bad


def _joint_greedy(col: _Column, cands: Dict[str, List[Template]], max_templates: int):
    """Add one (anchor, template) at a time, the one that raises the summed score of all anchors most (conflicts with the
    numbers other anchors claim count for both); ties go to an anchor that already has a template (fewer fields), then to the
    template with fewer words between number and anchor. Scores are updated on the rows a template reads only."""
    anchors = list(cands)
    prog: Dict[str, List[Template]] = {a: [] for a in anchors}
    pcaps: Dict[str, Dict[int, list]] = {a: {} for a in anchors}
    claims: Dict[str, Dict[int, set]] = {a: {} for a in anchors}

    def others_of(a, i, extra=None):
        s = set()
        for b in anchors:
            if b != a: s |= claims[b].get(i, set())
        if extra: s |= extra
        return s

    def delta(a, t):
        d = 0
        for i, new in col.caps[(a, t)].items():
            old = pcaps[a].get(i, [])
            oth = others_of(a, i)
            d += _row_score(old + new, oth, col.mention[a][i]) - _row_score(old, oth, col.mention[a][i])
            spans = {sp for sp, _, _ in new}
            for b in anchors:
                if b == a or not pcaps[b].get(i): continue
                ob = others_of(b, i)
                d += _row_score(pcaps[b][i], ob | spans, col.mention[b][i]) - _row_score(pcaps[b][i], ob, col.mention[b][i])
        return d
    cur = 0; trace = []
    while True:
        best = None
        for a in anchors:
            if len(prog[a]) >= max_templates: continue
            for t in cands[a]:
                if t in prog[a]: continue
                key = (delta(a, t), bool(prog[a]), -len(t.gap))
                if best is None or key > best[0]: best = (key, a, t)
        if best is None or best[0][0] <= 0: break
        (d, _, _), a, t = best
        cur += d; prog[a] = prog[a] + [t]
        for i, new in col.caps[(a, t)].items():
            pcaps[a][i] = pcaps[a].get(i, []) + new
            claims[a][i] = claims[a].get(i, set()) | {sp for sp, _, _ in new}
        trace.append({'anchor': a, 'added': t.readable(), 'total_score': cur})
    return prog, cur, trace


def search_numeric_fields(texts: Sequence[str], anchors: Sequence[str], *, grammars: Sequence[str] = GRAMMAR_ORDER,
                          min_support: int = 1, window: int = 3, max_templates: int = 8, max_candidates: int = 15) -> Dict[str, Dict[str, Any]]:
    """Joint search for the numeric fields of one column (e.g. stars, forks, issues of a project description).
    Templates are learned per anchor; for each grammar a joint greedy selection adds templates while the summed score
    (rows read - 2 x rows with conflicting values, truncated captures, or a number another anchor also claims) rises.
    The grammar with the best summed score wins (ties: the simpler grammar). Returns per anchor
    {'program', 'metrics', 'per_grammar', 'templates_seen', 'trace'}."""
    texts = [t or '' for t in texts]
    seen = {a: learn_templates(texts, a, window) for a in anchors}
    cands = {a: [t for t, n in seen[a].most_common(max_candidates) if n >= min_support] for a in anchors}
    per, best = {}, None
    for g in grammars:
        col = _Column(texts, g, cands)
        prog, sc, trace = _joint_greedy(col, cands, max_templates)
        per[g] = {'score': sc, 'programs': {a: NumericProgram(a, g, prog[a]).readable() for a in anchors}, 'trace': trace}
        if best is None or sc > best[1]: best = (g, sc, prog, trace)
    g, _, prog, trace = best
    out = {}
    for a in anchors:
        p = NumericProgram(a, g, prog[a])
        others = [set() for _ in texts]
        for b in anchors:
            if b == a: continue
            pb = NumericProgram(b, g, prog[b])
            for i, t in enumerate(texts): others[i] |= {sp for _, sp, _ in pb.captures(t)}
        out[a] = {'program': p, 'metrics': evaluate(p, texts, others), 'trace': [x for x in trace if x['anchor'] == a],
                  'per_grammar': {gg: {'score': v['score'], 'program': v['programs'][a]} for gg, v in per.items()},
                  'templates_seen': [(t.readable(), n) for t, n in seen[a].most_common(25)]}
    return out


def search_numeric(texts: Sequence[str], anchor: str, **kw) -> Dict[str, Any]:
    """`search_numeric_fields` for a single anchor."""
    return search_numeric_fields(texts, [anchor], **kw)[anchor]


def fixed_program(anchor: str, grammar: str, templates: Sequence[Tuple[str, str, Sequence[str]]]) -> NumericProgram:
    """A hand-written program in the same form (e.g. an agent's `(\\d+) stars`), to score it with `evaluate`."""
    return NumericProgram(anchor, grammar, [Template(s, f, tuple(g)) for s, f, g in templates])


# ------------------------------------------------------------------ dates and timestamps in text

_MON = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december']
_MON_RX = r'(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
_TIME = r'(?:[ T]\d{2}[:\-]?\d{2}[:\-]?\d{2}(?:\.\d+)?|\s\d{1,2}:\d{2}(?:\s?[AP]M)?)?'
DATE_RX = re.compile(
    r'(?<![\w])(?:'
    + _MON_RX + r'\.?\s?\d{1,2}(?:st|nd|rd|th)?,?\s\d{4}'                    # June 23, 2021 / Jun28, 2015
    + r'|\d{1,2}\s?' + _MON_RX + r'\.?[\s\-,]*\d{4}'                         # 12 Aug 2009 / 01Aug-2015
    + r'|\d{1,8}(?:[/\-.]\d{1,8}){1,2}'                                        # 2019-06-18, 07/21/2014, 0708/2024, 202306/22, 2020-0816
    + r'|\d{8}T?\d{6}|\d{12}|\d{8}'                                           # 20080729000000, 20190723T000000, 130805000000, 20230713
    + r')' + _TIME + r'(?![\w])', re.I)


def date_shape(token: str) -> str:
    t = re.sub(_MON_RX + r'[a-z]*\.?', 'M', token, flags=re.I)
    return re.sub(r'\d', '9', t)


def _orders(digit_fields: List[int]) -> List[Tuple[Tuple[str, int], ...]]:
    """Field orders (Y/y, m, d with widths) whose boundaries respect the separators of a numeric date part."""
    total = sum(digit_fields); bounds = set(itertools.accumulate(digit_fields))
    out = []
    for ylen in (4, 2):
        for perm in itertools.permutations('Ymd'):
            widths = [(c if c != 'Y' else ('Y' if ylen == 4 else 'y'), ylen if c == 'Y' else 2) for c in perm]
            if sum(w for _, w in widths) != total:
                continue
            acc = set(itertools.accumulate(w for _, w in widths))
            if bounds <= acc: out.append(tuple(widths))
    return out


def _read(digits: str, order) -> Optional[Tuple[int, int, int]]:
    pos, f = 0, {}
    for c, w in order:
        f[c] = int(digits[pos:pos + w]); pos += w
    y = f['Y'] if 'Y' in f else (2000 + f['y'] if f['y'] < 50 else 1900 + f['y'])
    if not 1900 <= y <= 2100: return None
    m, d = f['m'], f['d']
    if not (1 <= m <= 12) or not (1 <= d <= calendar.monthrange(y, m)[1]): return None
    return y, m, d


def _split_token(token: str) -> Tuple[Optional[int], List[str], Optional[str]]:
    """(month from a month name or None, date digit groups, time part) of a date token."""
    t = token.strip()
    tm = re.search(r'(?:[ T])(\d{2}[:\-]?\d{2}[:\-]?\d{2}(?:\.\d+)?|\d{1,2}:\d{2}(?:\s?[AP]M)?)$', t, re.I)
    time = None
    if tm and not re.fullmatch(r'\d{12,14}', t):
        time, t = tm.group(1), t[:tm.start()]
    mon = re.search(_MON_RX, t, re.I)
    if mon:
        name = mon.group(0).lower()
        m = next(i + 1 for i, n in enumerate(_MON) if n.startswith(name[:3]))
        return m, re.findall(r'\d+', t), time
    d = re.sub(r'T', '', t)
    groups = re.findall(r'\d+', d)
    if len(groups) == 1 and len(groups[0]) in (12, 14): groups, time = [groups[0][:-6]], groups[0][-6:]
    return None, groups, time


def _candidates(token: str) -> List[Tuple[str, Optional[Tuple[int, int, int]]]]:
    month, groups, _ = _split_token(token)
    if month is not None:
        nums = [int(g) for g in groups]
        ys = [g for g in nums if g >= 1000]; ds = [g for g in nums if g < 100]
        if len(ys) == 1 and len(ds) == 1:
            y, d = ys[0], ds[0]
            ok = 1 <= d <= calendar.monthrange(y, month)[1]
            return [('month-name', (y, month, d) if ok else None)]
        return [('month-name', None)]
    digits = ''.join(groups)
    if len(digits) not in (6, 8): return []                   # '20.5', '683/4,670', '3060/100' are not dates
    return [(''.join(c for c, _ in o), _read(digits, o)) for o in _orders([len(g) for g in groups])]


@dataclass
class DateProgram:
    orders: Dict[str, List[str]]                 # shape -> field orders tried in turn ('Ymd', 'mdY', 'ymd', 'month-name', ...)
    report: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    def readable(self) -> str:
        return '; '.join(f"{sh} -> {'/'.join(o)}" for sh, o in sorted(self.orders.items(), key=lambda x: -self.report.get(x[0], {}).get('values', 0)))

    def parse(self, token: str) -> Optional[Tuple[int, int, int]]:
        cands = dict(_candidates(token))
        for o in self.orders.get(date_shape(token), ()):
            if cands.get(o): return cands[o]
        return None

    def find(self, text: str) -> List[Tuple[Tuple[int, int], str, Optional[Tuple[int, int, int]]]]:
        return [(m.span(), m.group(0), self.parse(m.group(0))) for m in DATE_RX.finditer(text or '')]


def _hist(vals: Iterable[int]) -> Dict[int, float]:
    c = Counter(vals); n = sum(c.values())
    return {k: v / n for k, v in c.items()} if n else {}


def _tv(p: Dict[int, float], q: Dict[int, float]) -> float:
    return 0.5 * sum(abs(p.get(k, 0) - q.get(k, 0)) for k in set(p) | set(q))


def search_date_formats(tokens: Sequence[str]) -> DateProgram:
    """One field order per date shape. A shape whose values all read the same way under every valid order is unambiguous;
    the unambiguous values give a reference distribution of years and months. For an ambiguous shape the order kept is
    the one that reads the most values, then the one whose year and month distributions are closest to the reference."""
    by_shape: Dict[str, Counter] = defaultdict(Counter)
    for t in tokens: by_shape[date_shape(t)][t] += 1
    ref_y: Counter = Counter(); ref_m: Counter = Counter(); readings = {}
    for shape, toks in by_shape.items():
        n = sum(toks.values())
        per: Dict[str, Counter] = defaultdict(Counter)           # order -> Counter of readings (y, m, d), weighted
        for t, k in toks.items():
            for name, val in _candidates(t):
                if val: per[name][val] += k
        full = [name for name, c in per.items() if sum(c.values()) == n]
        if full and len({frozenset(per[name].items()) for name in full}) == 1:
            for (y, m, _), k in per[full[0]].items(): ref_y[y] += k; ref_m[m] += k
        readings[shape] = per
    hy, hm = _hist(ref_y.elements()), _hist(ref_m.elements())
    orders, report = {}, {}
    for shape, per in readings.items():
        n = sum(by_shape[shape].values()); rows = []
        for name, c in per.items():
            ys, ms = Counter(), Counter()
            for (y, m, _), k in c.items(): ys[y] += k; ms[m] += k
            dist = (_tv(_hist(ys.elements()), hy) + _tv(_hist(ms.elements()), hm)) if hy and c else 0.0
            rows.append({'order': name, 'valid': sum(c.values()), 'of': n, 'distance': round(dist, 3)})
        rows.sort(key=lambda r: (-r['valid'], r['distance'], r['order']))
        # greedy cover: the best order, then any order that reads values no chosen order reads (a shape can mix MMDD/YYYY
        # and DDMM/YYYY); values read by several chosen orders with different years are counted as year-ambiguous
        chosen, left = [], dict(by_shape[shape])
        for r in rows:
            if not r['valid']: break
            got = {t for t in left if dict(_candidates(t)).get(r['order'])}
            if not got: continue
            if chosen and r['distance'] > 2 * max(0.05, min(x['distance'] for x in rows if x['order'] in chosen)): continue
            chosen.append(r['order'])
            for t in got: left.pop(t)
        if chosen: orders[shape] = chosen
        year_amb = sum(k for t, k in by_shape[shape].items()
                       if len({v[0] for o, v in _candidates(t) if o in chosen and v}) > 1)
        distinct = {frozenset(c.items()) for c in per.values() if sum(c.values()) == n}
        report[shape] = {'values': n, 'example': next(iter(by_shape[shape])), 'chosen': chosen, 'unread': sum(left.values()),
                         'year_ambiguous': year_amb, 'ambiguous': len(distinct) > 1, 'candidates': rows[:4]}
    return DateProgram(orders, report)


# ------------------------------------------------------------------ labels in prose (comma lists, vocabulary)

_CAP = r"[A-Z][\w'’/\-]*(?:\s\([A-Z][\w ]*\))?"
_ITEM = _CAP + r"(?:\s(?:&|of(?=\s[A-Z]))?\s?" + _CAP + r"|\s&\s" + _CAP + r")*"
_SEP = r",\s(?:and\s|to\s)?(?:a\s)?|\s(?:and|to)\s(?:a\s)?"
_RUN = re.compile(r"(?<![\w'’])(" + _ITEM + r")((?:(?:" + _SEP + r")" + _ITEM + r")*)")
_STATE = re.compile(r'^[A-Z]{2}$')
_CUES = ('including', 'featuring', 'in', 'of', 'for', 'specializing in', 'such as')


def _runs(text: str) -> List[Tuple[List[str], bool]]:
    """Comma lists of title-case items, each with a flag: True when the run touches a number (an address such as
    '1615 Pasadena Ave S, Ste 430')."""
    text = text or ''; out = []
    for m in _RUN.finditer(text):
        items = [m.group(1)] + re.split(_SEP, m.group(2))
        items = [i.strip() for i in items if i.strip()]
        near_num = bool(re.search(r'\d\w*\s+$', text[:m.start()])) or bool(re.match(r'\s*\d', text[m.end():]))
        out.append((items, near_num))
    return out


def _label_like(x: str) -> bool:
    return bool(re.fullmatch(r"[A-Z][\w'’/\-]*(?:\s(?:&|of|[A-Z][\w'’/\-]*|\([A-Z][\w ]*\)))*", x)) and not _STATE.match(x) and len(x.split()) <= 5


def _seg_tail(text: str) -> List[str]:
    """The baseline program agents wrote: the text after the last cue word, split on commas and 'and'."""
    low = text.lower(); best = -1
    for c in _CUES:
        for m in re.finditer(r'\b' + re.escape(c) + r'\b', low): best = max(best, m.end())
    seg = text[best:] if best >= 0 else text
    seg = re.split(r'[.;]', seg)[0]
    return [p.strip(" '\"") for p in re.split(r',\s*(?:and\s+)?|\s+and\s+', seg) if p.strip(" '\"")]


def _seg_runs(text: str, min_items: int, skip_location: bool) -> List[str]:
    out = []
    for items, near_num in _runs(text):
        if skip_location and (near_num or any(_STATE.match(i) for i in items)): continue
        if len(items) < min_items: continue
        out += items
    return out


@dataclass
class LabelProgram:
    segment: str                    # 'tail', 'runs1', 'runs2', 'runs2-noloc'
    complete: str                   # 'none', 'cs' (vocabulary, case-sensitive), 'ci' (vocabulary, case-insensitive)
    vocab: List[str] = field(default_factory=list)

    def readable(self) -> str:
        return f'segment={self.segment}, vocabulary pass={self.complete} ({len(self.vocab)} labels)'

    def base(self, text: str) -> List[str]:
        text = text or ''
        if self.segment == 'tail': return _seg_tail(text)
        return _seg_runs(text, 1 if self.segment == 'runs1' else 2, self.segment.endswith('noloc'))

    def extract(self, text: str) -> List[str]:
        got = list(dict.fromkeys(self.base(text)))
        if self.complete != 'none' and self.vocab:
            rx = self.__dict__.get('_vrx')
            if rx is None:                                  # one alternation, longest first: 'Fast Food' before 'Food'
                alts = '|'.join(re.escape(v) for v in sorted(self.vocab, key=len, reverse=True))
                rx = self.__dict__['_vrx'] = re.compile(r"(?<![\w&])(?:" + alts + r")(?![\w&]|\s\()", re.I if self.complete == 'ci' else 0)
                self.__dict__['_canon'] = {v.lower(): v for v in self.vocab}
            for m in rx.finditer(text or ''):
                v = self.__dict__['_canon'].get(m.group(0).lower(), m.group(0))
                if v not in got: got.append(v)
        return got


def evaluate_labels(prog: LabelProgram, texts: Sequence[str]) -> Dict[str, Any]:
    per = [prog.extract(t) for t in texts]
    support = Counter(x for row in per for x in set(row))
    inst = [x for row in per for x in row]
    n = len(texts)
    cov = sum(1 for r in per if r) / n if n else 0.0
    rec = sum(1 for x in inst if support[x] >= 2) / len(inst) if inst else 0.0
    clean = sum(1 for x in inst if _label_like(x)) / len(inst) if inst else 0.0
    return {'coverage': round(cov, 4), 'recurrence': round(rec, 4), 'label_like': round(clean, 4), 'labels_per_row': round(len(inst) / n, 2) if n else 0,
            'distinct_labels': len(support), 'score': round(cov + rec + clean, 4),
            'non_label_samples': [x for x in dict.fromkeys(inst) if not _label_like(x)][:8]}


def search_labels(texts: Sequence[str], min_support: int = 2) -> Dict[str, Any]:
    """Enumerate segmenters x vocabulary passes; the vocabulary of a segmenter is the set of its label-like items seen in at
    least `min_support` rows. Programs are ranked by coverage + recurrence + label-likeness (ties: fewer moving parts)."""
    texts = [t or '' for t in texts]
    rows, best = [], None
    for seg in ('tail', 'runs1', 'runs2', 'runs2-noloc'):
        base = LabelProgram(seg, 'none')
        sup = Counter(x for t in texts for x in set(base.base(t)) if _label_like(x))
        vocab = sorted(x for x, k in sup.items() if k >= min_support)
        for comp in ('none', 'cs', 'ci'):
            p = LabelProgram(seg, comp, vocab)
            ev = evaluate_labels(p, texts)
            rows.append({'program': p.readable(), **ev})
            if best is None or ev['score'] > best[1]['score'] + 1e-9: best = (p, ev)
    return {'program': best[0], 'metrics': best[1], 'candidates': rows}


# ------------------------------------------------------------------ vocabulary lookup (labels that a key column names)

_SLASHED = re.compile(r'[\w.\-]+/[\w.\-]+')


def vocab_lookup(texts: Sequence[str], vocab: Iterable[str], pattern: re.Pattern = _SLASHED) -> Dict[str, Any]:
    """Read a name out of each text by two independent programs, a shape pattern and a lookup of a vocabulary taken from
    another column (e.g. the join key), and report how often they agree. Returns per-row names and the counts."""
    V = {v.lower(): v for v in vocab if v}
    names, one = [], 0
    none = several = outside = 0
    for t in texts:
        toks = [x.strip('.,;:()') for x in pattern.findall(t or '')]
        hits = list(dict.fromkeys(V[x.lower()] for x in toks if x.lower() in V))
        if not toks: none += 1
        if toks and not hits: outside += 1
        if len(hits) > 1: several += 1
        if len(hits) == 1: one += 1
        names.append(hits[0] if len(hits) == 1 else None)
    return {'names': names, 'rows': len(texts), 'exactly_one': one, 'no_pattern_match': none,
            'pattern_not_in_vocabulary': outside, 'several': several}


# ================================================================== dataset-agnostic steps (no anchor, no question)

STOPWORDS = frozenset('''a an the and or but nor of in on at to for from by with without within into onto over under about above
below between among through during before after since until than then as per via is are was were be been being am has have had
having do does did doing it its this that these those there here which who whom whose what when where why how all any each
every both either neither some such no not only own same so too very can could may might must shall should will would also
just more most other another many much few several less least one two three four five six seven eight nine ten first second
third total totaling approximately around roughly nearly almost about up down out off again further once new old high low
currently now recently respectively including include includes included along while whereas although though
'''.split())
_MONTH_WORDS = frozenset(m for full in _MON for m in (full, full[:3], full[:4]))
_WSUFFIXES = ('gazers', 'ring', 'red', 'ing', 'ed', 'es', 's', 'd')


def word_stem(word: str) -> str:
    """A crude stem that agrees with `anchor_forms`: stars/starred -> star, forked -> fork, bytes -> byte, times -> time."""
    w = word.lower()
    for suf in _WSUFFIXES:
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            st = w[:-len(suf)]
            if suf in ('es', 's') and w.endswith('ss'): continue
            if suf == 'es' and not st.endswith(('ch', 'sh', 'x', 'z')): continue        # 'bytes' -> 'byte', not 'byt'
            if suf == 'd' and not st.endswith('e'): continue
            if suf in ('ed', 'ing', 'red', 'ring') and st[-1:] == st[-2:-1]: st = st[:-1]  # 'starred' -> 'star'
            return st
    return w


def discover_anchors(texts: Sequence[str], *, min_rows: int = 10, min_share: float = 0.05, specificity: float = 0.3,
                     max_anchors: int = 8) -> List[Dict[str, Any]]:
    """Words that sit right next to a number (or joined by a hyphen: '2526-byte') in many rows. A word qualifies when it is
    adjacent to a number in >= `min_rows` and >= `min_share` of the rows, and in >= `specificity` of the rows that mention
    it; function words, month names and words glued to digits are skipped. Returns [{anchor, rows, mention_rows}]."""
    adj: Counter = Counter(); mention: Counter = Counter(); n = len(texts)
    for t in texts:
        toks = [(m.lastgroup, m.group(0)) for m in _TOK.finditer(t or '')]
        near, seen = set(), set()
        for i, (k, w) in enumerate(toks):
            if k == 'word': seen.add(word_stem(w))
            if k != 'num': continue
            for step in (-1, 1):
                j = i + step
                if 0 <= j < len(toks) and toks[j] == ('punct', '-'): j += step
                if 0 <= j < len(toks) and toks[j][0] == 'word': near.add(word_stem(toks[j][1]))
        adj.update(near); mention.update(seen)
    out = []
    for st, k in adj.most_common():
        if k < min_rows or k < min_share * n: break
        if len(st) < 3 or not st.isalpha() or st in STOPWORDS or st in _MONTH_WORDS: continue
        if k / max(mention[st], 1) < specificity: continue
        out.append({'anchor': st, 'rows': k, 'mention_rows': mention[st]})
        if len(out) >= max_anchors: break
    return out


def _label_before(text: str, pos: int) -> Optional[str]:
    """The name in front of a value: 'Ruby (22,438 bytes)' -> 'Ruby', '..., with additional code in Vim script (90' -> 'Vim
    script'. The segment since the last delimiter is read from the right: tokens are kept while they are not lowercase, or
    while no capitalised token has been kept yet."""
    seg = text[:pos].rstrip(' ([')
    cut = max(seg.rfind(c) for c in (',', ';', ':', '(', ')', '. '))
    toks = seg[cut + 1:].split()
    kept: List[str] = []
    for tok in reversed(toks):
        low = tok.isalpha() and tok.islower()
        if low and any(not (x.isalpha() and x.islower()) for x in kept): break
        kept.insert(0, tok)
    while kept and kept[0].isalpha() and kept[0].islower(): kept.pop(0)
    return ' '.join(kept) or None


@dataclass
class KeyedProgram:
    """A value that repeats within a row with a name in front of each occurrence: 'Ruby (22,438 bytes), Shell (465 bytes)'."""
    anchor: str
    grammar: str
    templates: List[Template] = field(default_factory=list)
    aliases: Dict[str, str] = field(default_factory=dict)      # 'Mostly Emacs Lisp' -> 'Emacs Lisp' (a more frequent suffix)

    def readable(self) -> str:
        return f"[{self.grammar}] NAME ( " + ' | '.join(t.readable() for t in self.templates) + ' ), repeated' + \
            (f'; {len(self.aliases)} names reduced to a recurring suffix' if self.aliases else '')

    def extract(self, text: str) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for t in self.templates:
            for m in re.finditer(t.regex(self.grammar), text or '', re.I):
                lab = _label_before(text, m.start())
                lab = self.aliases.get(lab, lab)
                v = parse_num(m.group('v'))
                if lab and v is not None and lab not in out: out[lab] = v
        return out


def evaluate_keyed(prog: KeyedProgram, texts: Sequence[str]) -> Dict[str, Any]:
    form_rx = re.compile(r'\b' + anchor_forms(prog.anchor) + r'\b', re.I)
    mention = covered = dup = trunc = pairs = 0; labels: Counter = Counter()
    for t in texts:
        if not form_rx.search(t or ''): continue
        mention += 1
        got = prog.extract(t)
        n_caps = sum(len(list(re.finditer(tp.regex(prog.grammar), t, re.I))) for tp in prog.templates)
        if got: covered += 1
        dup += n_caps > len(got)                                  # two values under one name, or a value with no name
        wide = wide_numbers(t)
        trunc += any(truncated(m.span('v'), wide) for tp in prog.templates for m in re.finditer(tp.regex(prog.grammar), t, re.I))
        pairs += len(got); labels.update(list(got))
    rec = sum(k for k in labels.values() if k >= 2) / pairs if pairs else 0.0
    return {'mention_rows': mention, 'covered': covered, 'coverage': covered / mention if mention else 0.0, 'pairs': pairs,
            'rows_with_unnamed_or_repeated_name': dup, 'truncated_rows': trunc, 'name_recurrence': round(rec, 4),
            'names': len(labels), 'top_names': labels.most_common(8)}


def repeated_share(texts: Sequence[str], anchor: str, grammar: str = 'comma_space_dec') -> float:
    """Share of the rows read by the anchor's most frequent template where that template reads several distinct values."""
    seen = learn_templates(texts, anchor)
    if not seen: return 0.0
    t = seen.most_common(1)[0][0]
    rx = re.compile(t.regex(grammar), re.I); hit = multi = 0
    for x in texts:
        vals = {m.group('v') for m in rx.finditer(x or '')}
        if vals: hit += 1; multi += len(vals) > 1
    return multi / hit if hit else 0.0


def search_keyed(texts: Sequence[str], anchor: str, grammars: Sequence[str] = GRAMMAR_ORDER) -> Dict[str, Any]:
    """Keyed program for a repeated field: the anchor's templates read in every grammar; best by covered - 2 x truncated."""
    seen = learn_templates(texts, anchor)
    tps = [t for t, n in seen.most_common(3) if n >= max(2, 0.05 * len(texts))] or [seen.most_common(1)[0][0]]
    best = None
    for g in grammars:
        p = KeyedProgram(anchor, g, tps); ev = evaluate_keyed(p, texts)
        sc = ev['covered'] - 2 * (ev['truncated_rows'] + ev['rows_with_unnamed_or_repeated_name'])
        if best is None or sc > best[0]: best = (sc, p, ev)
    p = best[1]
    names: Counter = Counter(x for t in texts for x in p.extract(t))
    for lab, k in names.items():                  # a name whose shorter suffix is a more frequent name is that name
        w = lab.split()
        for j in range(1, len(w)):
            suf = ' '.join(w[j:])
            if names.get(suf, 0) > k: p.aliases[lab] = suf; break
    return {'program': p, 'metrics': evaluate_keyed(p, texts) if p.aliases else best[2]}


_FLAG_WORD = re.compile(r'(?i)\b(non-|not\s+|no\s+|un)?([a-z]{4,})\b')


def polar_flags(texts: Sequence[str], min_share: float = 0.01, min_union: float = 0.5) -> List[Dict[str, Any]]:
    """Words written both plainly and negated ('binary' / 'non-binary', 'open' / 'not open') in the same column: a boolean
    field. Kept when both forms occur in >= `min_share` of the rows and together in >= `min_union`; a row with both forms
    is a conflict."""
    pos: Dict[str, set] = defaultdict(set); neg: Dict[str, set] = defaultdict(set); n = len(texts)
    for i, t in enumerate(texts):
        for m in _FLAG_WORD.finditer(t or ''):
            w = m.group(2).lower()
            if w in STOPWORDS: continue
            (neg if m.group(1) else pos)[w].add(i)
    out = []
    for w in neg:
        p, q = pos.get(w, set()), neg[w]
        if len(p) >= min_share * n and len(q) >= min_share * n and len(p | q) >= min_union * n:
            out.append({'flag': w, 'true_rows': len(p - q), 'false_rows': len(q - p), 'conflict_rows': len(p & q), 'rows': n})
    return sorted(out, key=lambda f: -(f['true_rows'] + f['false_rows']))


@dataclass
class FlagProgram:
    flag: str

    def readable(self) -> str: return f"'{self.flag}' -> True, 'non-/not /no {self.flag}' -> False"

    def extract(self, text: str) -> Optional[bool]:
        got = {bool(m.group(1)) for m in _FLAG_WORD.finditer(text or '') if m.group(2).lower() == self.flag}
        return None if len(got) != 1 else (not got.pop())


# ------------------------------------------------------------------ quantities with units

_QTY = re.compile(r'^\s*([-+]?\d[\d,]*(?:\.\d+)?)\s*([^\d\s][^\d]{0,29}?)\s*$')
CONVERSIONS: Dict[str, Any] = {
    'x': lambda x: x, '(x-32)*5/9': lambda x: (x - 32) * 5 / 9, 'x-273.15': lambda x: x - 273.15, 'x*9/5+32': lambda x: x * 9 / 5 + 32,
    'x+273.15': lambda x: x + 273.15, '(x-273.15)*9/5+32': lambda x: (x - 273.15) * 9 / 5 + 32, '(x-32)*5/9+273.15': lambda x: (x - 32) * 5 / 9 + 273.15,
    'x*1e3': lambda x: x * 1e3, 'x/1e3': lambda x: x / 1e3, 'x*1e6': lambda x: x * 1e6, 'x/1e6': lambda x: x / 1e6,
    'x*2.54': lambda x: x * 2.54, 'x/2.54': lambda x: x / 2.54, 'x*0.453592': lambda x: x * 0.453592, 'x/0.453592': lambda x: x / 0.453592,
    'x*1.609344': lambda x: x * 1.609344, 'x/1.609344': lambda x: x / 1.609344}


def _quantiles(v: List[float]) -> Tuple[float, float, float]:
    v = sorted(v); n = len(v)
    return v[n // 4], v[n // 2], v[(3 * n) // 4]


@dataclass
class QuantityProgram:
    units: Dict[str, str]                    # unit text as written -> conversion to the reference unit (a CONVERSIONS key)
    reference: str

    def readable(self) -> str:
        return f'reference unit {self.reference!r}; ' + '; '.join(f'{u!r}: {c}' for u, c in self.units.items())

    def extract(self, value: Any) -> Optional[float]:
        m = _QTY.match(str(value or ''))
        if not m or m.group(2).strip() not in self.units: return None
        return CONVERSIONS[self.units[m.group(2).strip()]](float(m.group(1).replace(',', '')))


def search_units(values: Sequence[Any], max_units: int = 20, max_distance: float = 0.5) -> Optional[Dict[str, Any]]:
    """A column of 'number unit' values with several units. The largest unit group is the reference; every other group gets
    the conversion from a fixed library (temperature, metric prefixes, inch, pound, mile) that best aligns its median and
    spread with the reference's: |median difference| / reference IQR and |log IQR ratio| must both stay under `max_distance`.
    A unit group with no such conversion is left unread. No unit name is interpreted."""
    groups: Dict[str, List[float]] = defaultdict(list); n = 0
    for v in values:
        if v is None or str(v).strip() == '': continue
        n += 1; m = _QTY.match(str(v))
        if m: groups[m.group(2).strip()].append(float(m.group(1).replace(',', '')))
    matched = sum(len(x) for x in groups.values())
    if not n or matched / n < 0.8 or len(groups) > max_units or len(groups) < 1: return None
    ref = max(groups, key=lambda u: len(groups[u])); q1, med, q3 = _quantiles(groups[ref]); iqr = (q3 - q1) or 1.0
    units, report = {}, {}
    for u, xs in groups.items():
        best = None
        for name, f in CONVERSIONS.items():
            a, b, c = _quantiles([f(x) for x in xs])
            d = abs(b - med) / iqr + abs(math.log(((c - a) or 1e-9) / iqr))
            if best is None or d < best[1]: best = (name, d)
        report[u] = {'values': len(xs), 'conversion': best[0], 'distance': round(best[1], 3)}
        if best[1] <= max_distance: units[u] = best[0]
    return {'program': QuantityProgram(units, ref), 'rows': n, 'matched': matched, 'units': report}


# ------------------------------------------------------------------ text templates labelled by a numeric level

def _mask(t: str) -> str:
    return re.sub(r'\d+(?:[.,]\d+)*', 'N', t or '')


def templated(texts: Sequence[str], max_templates: int = 60, cover: float = 0.9) -> Optional[Dict[str, int]]:
    """The column is written from a small set of wordings: the top `max_templates` number-masked texts cover >= `cover`."""
    c = Counter(_mask(t) for t in texts if t)
    n = sum(c.values())
    if not n: return None
    top = c.most_common(max_templates)
    return dict(top) if sum(k for _, k in top) / n >= cover else None


def _exclusive_pairs(contexts: Sequence[str], top: int = 6) -> List[Tuple[str, str]]:
    n = len(contexts); rows: Dict[str, set] = defaultdict(set)
    for i, t in enumerate(contexts):
        for w in set(re.findall(r'[a-z]{3,}', (t or '').lower())):
            if w not in STOPWORDS: rows[w].add(i)
    words = [w for w, r in rows.items() if 0.03 * n <= len(r) <= 0.97 * n]
    words.sort(key=lambda w: -len(rows[w])); words = words[:150]
    pairs = []
    for a, b in itertools.combinations(words, 2):
        ra, rb = rows[a], rows[b]
        if len(ra & rb) <= 0.01 * n and len(ra | rb) >= 0.95 * n: pairs.append((a, b, len(ra | rb)))
    pairs.sort(key=lambda p: -p[2])
    out, used = [], set()
    for a, b, _ in pairs:                       # one pair per word, so the candidates are distinct partitions
        if a in used or b in used: continue
        used |= {a, b}; out.append((a, b))
        if len(out) >= top: break
    return out


def _split(per: Dict[str, List[float]]):
    """Threshold T with templates on both sides by majority, fewest samples on the wrong side (ties: widest gap)."""
    import bisect
    srt = {k: sorted(v) for k, v in per.items()}
    allv = sorted({x for v in per.values() for x in v}); best = None
    for j, T in enumerate(allv[:-1]):
        below = {k: bisect.bisect_right(v, T) for k, v in srt.items()}
        hi = {k for k, v in srt.items() if len(v) - below[k] > below[k]}
        if not hi or len(hi) == len(srt): continue
        wrong = sum(below[k] if k in hi else len(srt[k]) - below[k] for k in srt)
        gap = allv[j + 1] - T
        if best is None or (wrong, -gap) < (best[0], -best[1]): best = (wrong, gap, T, hi)
    return best


def search_level_labels(level_texts: Sequence[str], contexts: Sequence[str], max_pairs: int = 6) -> Optional[Dict[str, Any]]:
    """A templated column whose rows carry exactly one number (a level): each wording is put on the 'high' or 'low' side of
    a learned threshold. The threshold may depend on a grouping of the rows; candidate groupings are none, or one or two
    partitions by mutually exclusive words of the row (`contexts`: the row's text). The grouping kept has the fewest
    samples on the wrong side of their wording's side, plus a cost of 0.1% of the rows per group; every group with >= 30
    samples must split. Returns {'labels': template -> 'high'|'low', 'grouping', 'thresholds', 'wrong', ...} or None."""
    rows = []
    for t, c in zip(level_texts, contexts):
        nums = re.findall(r'\d+(?:\.\d+)?', t or '')
        if len(nums) == 1: rows.append((_mask(t), float(nums[0]), (c or '').lower()))
    n = len(rows)
    if n < 50: return None
    pairs = _exclusive_pairs([c for _, _, c in rows], max_pairs)
    cands = [()] + [(p,) for p in pairs] + list(itertools.combinations(pairs, 2))
    best = None; tried = []
    for g in cands:
        groups: Dict[tuple, Dict[str, List[float]]] = defaultdict(lambda: defaultdict(list))
        for tpl, x, c in rows:
            key = tuple(a if re.search(r'\b' + a + r'\b', c) else b for a, b in g)
            groups[key][tpl].append(x)
        wrong, ok, th = 0, True, {}
        for key, per in groups.items():
            sp = _split(per); size = sum(map(len, per.values()))
            if sp is None:
                if size >= 30: ok = False
                continue
            wrong += sp[0]; th[key] = sp
        score = wrong + 0.001 * n * len(groups)
        tried.append({'grouping': [f'{a}|{b}' for a, b in g], 'groups': len(groups), 'valid': ok, 'wrong': wrong, 'score': round(score, 1)})
        if ok and th and (best is None or score < best[0]): best = (score, g, th, groups, wrong)
    if best is None: return None
    _, g, th, groups, wrong = best
    votes: Dict[str, Counter] = defaultdict(Counter)
    for key, sp in th.items():
        for tpl, xs in groups[key].items(): votes[tpl]['high' if tpl in sp[3] else 'low'] += len(xs)
    labels = {tpl: c.most_common(1)[0][0] for tpl, c in votes.items()}
    return {'labels': labels, 'grouping': [f'{a}|{b}' for a, b in g], 'rows': n, 'wrong_side': wrong,
            'thresholds': {'/'.join(k) or 'all': {'threshold': sp[2], 'next_level': sp[2] + sp[1], 'wrong': sp[0]} for k, sp in th.items()},
            'candidates': tried}


# ------------------------------------------------------------------ links between columns (names and keys)

def name_normalizer(values: Iterable[str], frequent: float = 0.4):
    """fold(name) after dropping the words that occur in >= `frequent` of the column's values ('Metropolitan Statistical
    Area', 'MSA'): such words are the column's boilerplate, not part of the name. Dash variants count as one."""
    vals = [str(v) for v in values if v]
    c = Counter(w for v in vals for w in set(re.findall(r'[a-z0-9]+', v.lower())))
    drop = {w for w, k in c.items() if vals and k / len(vals) >= frequent}

    def norm(v: Any) -> str:
        return ''.join(w for w in re.findall(r'[a-z0-9]+', str(v or '').lower()) if w not in drop)
    return norm, sorted(drop)


def link_rate(keys: Iterable[str], other: Iterable[str]) -> Tuple[float, Any, Any]:
    """Share of the distinct `keys` whose normalised form occurs among the normalised `other` values."""
    keys = [k for k in set(keys) if k]; other = [o for o in set(other) if o]
    na, _ = name_normalizer(keys); nb, _ = name_normalizer(other)
    B = {nb(o) for o in other} - {''}
    hit = sum(1 for k in keys if na(k) and na(k) in B)
    return (hit / len(keys) if keys else 0.0), na, nb
