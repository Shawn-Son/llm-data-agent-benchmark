"""Search for the programs that decode noisy identifier keys, learned from pairs found in the data and checked on the data.

A noisy key such as `catalog-agflg#doc:lom:rv22fbr#EP02-74922:ctxidb__trace-onni` names CVE-2022-22947: the wrapper text
around it is noise, `fbr#EP` is an inserted fragment, and `rv` + `2202-74922` is the year and the number, each reversed.
An agent that knows this still has to write a decoder for every encoding with nothing to check it against.

Nothing here is specific to one identifier format. The format is learned from the examples' targets: `CVE-2022-22947` is
the literal text 'CVE-', a digit part P0, '-', a digit part P1; the lengths, numeric ranges and zero-padding of each part
are taken from the examples too.

1. Examples (`mine_examples`): rows whose other text columns name the clean identifier (KEV notes cite the NVD page of
   their CVE next to the noisy key), or pairs of keys that two tables already agree on (`search_join` bootstraps from
   them). Nothing is labelled by hand.
2. Primitives: the parts of the identifier, their zero-padded forms, prefixes and suffixes; transforms of a part (reverse,
   zero-pad, hexadecimal, base 36, affine a*x+b, a base-36 digit of part+c, interleaving two parts, the sum of two parts
   written in base 10, 16 or 36). Digits between two slots that no slot explains (a check digit) are a free digit slot. An inserted fragment
   is a short run of characters around one punctuation mark; OCR substitution maps letters that look like digits to digits.
3. Template = a literal marker, then slots (a primitive applied to a part) separated by literal text. For each example,
   every way of removing one fragment is tried, the occurrences of every slot value in what is left are found, and every
   chain of adjacent occurrences that determines all parts is a candidate. Affine and offset parameters are solved from
   the digits found, not enumerated. Templates are chosen by how many examples they explain (greedy set cover).
4. Decoding: a reading must explain every digit of the key once a fragment is removed (the wrapper text holds none), every
   part must fall in the range seen in the examples, and re-encoding it must reproduce every captured slot. Competing
   readings are weighed by how often their way of removing the fragment occurred where the template was learned.

`search_join` covers the case with no examples at all: it chooses the canonical forms of two key columns by invariants
(keys matched, distinct keys kept distinct), then learns decoders for the keys still unmatched from the pairs it found.
"""
from __future__ import annotations
import itertools, re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

MARKS = '!#$%&?@~'
UNSEEN = 1e-3           # weight share of a fragment shape never seen where templates were learned
OCR = {'O': '0', 'I': '1', 'Z': '2', 'S': '5', 'G': '6', 'B': '8'}         # the usual OCR confusions of digits
_B36 = '0123456789abcdefghijklmnopqrstuvwxyz'
TOKENS = re.compile(r'\d+|\D+')


def to36(n: int) -> str:
    if n < 0: return ''
    out = ''
    while True:
        n, r = divmod(n, 36); out = _B36[r] + out
        if not n: return out


def interleave(a: str, b: str) -> str:
    m = min(len(a), len(b))
    return ''.join(x + y for x, y in zip(a, b)) + a[m:] + b[m:]


# ------------------------------------------------------------------ the identifier format, learned from examples

@dataclass(frozen=True)
class Format:
    pieces: tuple                   # literal text, and None for each digit part: 'CVE-2022-22947' -> ('CVE-', None, '-', None)

    @staticmethod
    def of(s: str) -> 'Format':
        return Format(tuple(None if t.isdigit() else t for t in TOKENS.findall(s)))

    @property
    def n(self) -> int: return sum(p is None for p in self.pieces)

    def parts(self, s: str) -> List[str]: return [t for t in TOKENS.findall(s) if t.isdigit()]

    def build(self, parts: Sequence[str]) -> str:
        it = iter(parts)
        return ''.join(next(it) if p is None else p for p in self.pieces)

    def __str__(self) -> str: return ''.join('#' if p is None else p for p in self.pieces)


@dataclass
class Space:
    """What the clean identifiers look like: their format, and per digit part the lengths, the numeric range (with a
    margin), whether shorter values are zero-padded to a minimum length, and, for parts of one fixed length, the prefixes
    seen (so that a key carrying only '23' of '2023' can be completed)."""
    fmt: Format
    lens: List[Tuple[int, int]]
    ranges: List[Tuple[int, int]]
    pad: List[Optional[int]]
    heads: List[Dict[int, Set[str]]]

    @staticmethod
    def learn(targets: Sequence[str]) -> 'Space':
        fmt = Format.of(targets[0]); parts = [fmt.parts(t) for t in targets]
        lens, ranges, pad, heads = [], [], [], []
        for i in range(fmt.n):
            vals = [p[i] for p in parts]
            ls = [len(v) for v in vals]; nums = [int(v) for v in vals]
            lens.append((min(ls), max(ls)))
            lo, hi = min(nums), max(nums); m = max(2, int(0.1 * (hi - lo)))
            ranges.append((max(0, lo - m), hi + m))
            # zero-padding: values longer than the shortest never start with 0 -> canonical = strip, then pad to the shortest
            pad.append(min(ls) if all(v[0] != '0' for v in vals if len(v) > min(ls)) else None)
            hd = {}
            if min(ls) == max(ls):
                for k in (1, 2, 3):
                    if k < min(ls):
                        seen = Counter(v[:k] for v in vals)
                        hd[k] = {h for h, n in seen.items() if n >= 2}
            heads.append(hd)
        return Space(fmt, lens, ranges, pad, heads)

    def fixed(self, i: int) -> bool: return self.lens[i][0] == self.lens[i][1]

    def canon(self, i: int, digits: str) -> List[str]:
        """Canonical spellings of a value read for part i (padding normalised), kept only within the part's lengths and range."""
        if not digits or not digits.isdigit(): return []
        vals = [digits.lstrip('0').zfill(self.pad[i])] if self.pad[i] is not None else \
            sorted({digits[k:] for k in range(len(digits)) if set(digits[:k]) <= {'0'}} )
        lo, hi = self.lens[i]; rlo, rhi = self.ranges[i]
        return [v for v in vals if lo <= len(v) <= hi and rlo <= int(v) <= rhi]


# ------------------------------------------------------------------ slots

TRANSFORMS = ['id', 'rev', 'z3', 'z4', 'z5', 'z6', 'hex', 'b36']
_BASE = re.compile(r'P(\d+)(?:p(\d+)|\[(-?\d*):(-?\d*)\])?$')

Slot = tuple    # ('v', base, tf) | ('aff', part, a, c) | ('b36off', part, c) | ('il', (base, tf), (base, tf)) | ('sum', i, j, tf) | ('D', n)
SUM_TF = ('id', 'hex', 'b36')


def bases(n_parts: int) -> List[str]:
    out = []
    for i in range(n_parts):
        out += [f'P{i}'] + [f'P{i}p{k}' for k in (5, 6, 7, 8)]
        for j in (1, 2, 3): out += [f'P{i}[:{j}]', f'P{i}[{j}:]', f'P{i}[:-{j}]', f'P{i}[-{j}:]']
    return out


def parse_base(name: str) -> Tuple[int, str, Optional[tuple]]:
    """(part, kind, cut): kind 'whole' | 'pad' | 'pre' | 'suf'; cut identifies complementary prefix / suffix pairs."""
    m = _BASE.match(name)
    i = int(m.group(1))
    if m.group(2): return i, 'pad', None
    if m.group(3) is None and m.group(4) is None: return i, 'whole', None
    a, b = m.group(3), m.group(4)
    if a == '': return i, 'pre', ('b', -int(b)) if b.startswith('-') else ('f', int(b))
    return i, 'suf', ('b', -int(a)) if a.startswith('-') else ('f', int(a))


def base_value(name: str, parts: Sequence[str]) -> Optional[str]:
    m = _BASE.match(name)
    p = parts[int(m.group(1))]
    if m.group(2): return p.zfill(int(m.group(2)))
    if m.group(3) is None and m.group(4) is None: return p
    a, b = (int(x) if x else None for x in (m.group(3), m.group(4)))
    return p[a:b] or None


def transform(s: Optional[str], tf: str) -> Optional[str]:
    if s is None: return None
    if tf == 'id': return s
    if tf == 'rev': return s[::-1]
    if tf.startswith('z'): return s.zfill(int(tf[1:]))
    if tf == 'hex': return format(int(s), 'x')
    if tf == 'b36': return to36(int(s))
    return None


def ev(slot: Slot, parts: Sequence[str]) -> Optional[str]:
    k = slot[0]
    if k == 'v': return transform(base_value(slot[1], parts), slot[2])
    if k == 'aff':
        v = slot[2] * int(parts[slot[1]]) + slot[3]
        return str(v) if v >= 0 else None
    if k == 'b36off':
        n = int(parts[slot[1]]) + slot[2]
        return _B36[n] if 0 <= n < 36 else None
    if k == 'il':
        a = transform(base_value(slot[1][0], parts), slot[1][1]); b = transform(base_value(slot[2][0], parts), slot[2][1])
        return interleave(a, b) if a and b else None
    if k == 'sum': return transform(str(int(parts[slot[1]]) + int(parts[slot[2]])), slot[3])
    return None                                                    # 'D': digits the decoder does not need


def catalog(parts: Sequence[str]) -> List[Tuple[Slot, str]]:
    """Every fixed slot and its value for one identifier (affine and offset slots are solved later, from the key)."""
    out = []
    for b in bases(len(parts)):
        _, kind, _ = parse_base(b)
        for tf in TRANSFORMS:
            if tf in ('hex', 'b36') and kind != 'whole': continue
            if tf.startswith('z') and kind not in ('pre', 'suf'): continue
            v = ev(('v', b, tf), parts)
            if v and (len(v) >= 2 or kind in ('pre', 'suf')): out.append((('v', b, tf), v))
    il = [(f'P{i}{p}', tf) for i in range(len(parts)) for p in ('', 'p7') for tf in ('id', 'rev')]
    for p, q in itertools.permutations(il, 2):
        if _BASE.match(p[0]).group(1) == _BASE.match(q[0]).group(1): continue
        v = ev(('il', p, q), parts)
        if v: out.append((('il', p, q), v))
    for i, j in itertools.combinations(range(len(parts)), 2):
        for tf in SUM_TF:
            v = ev(('sum', i, j, tf), parts)
            if v and len(v) >= 3: out.append((('sum', i, j, tf), v))
    return out


# ------------------------------------------------------------------ fragments

def _cls(c: str) -> str:
    return 'U' if c.isupper() else 'l' if c.islower() else 'D' if c.isdigit() else 'M' if c in MARKS else 'p'


def variants(key: str, lengths: Sequence[int] = (4, 5, 6, 7, 8)) -> List[Tuple[str, tuple]]:
    """(string, how) for the key and for the key with one inserted fragment removed: a window around one punctuation
    mark that contains an upper-case letter (the wrapper text around a key is lower case). `how` = (the character classes
    of the removed window, e.g. 'UUMDDD', '' for none; OCR-normalised). Every variant also comes OCR-normalised."""
    out = {key: ('', False)}
    for p, ch in enumerate(key):
        if ch not in MARKS: continue
        for L in lengths:
            for s in range(max(0, p - L + 1), p + 1):
                w = key[s:s + L]
                if len(w) == L and any(c.isupper() for c in w): out.setdefault(key[:s] + key[s + L:], (''.join(_cls(c) for c in w), False))
    # separators scattered between digits ('20.190.000.987.5'): also read with them taken out
    for v, how in list(out.items()):
        if len(re.findall(r'(?<=\d)\.(?=\d)', v)) >= 3: out.setdefault(re.sub(r'(?<=\d)\.(?=\d)', '', v), how)
    plain = list(out.items())
    for v, (cl, _) in plain:
        if any(c in OCR for c in v): out.setdefault(''.join(OCR.get(c, c) for c in v), (cl, True))
    return list(out.items())


# ------------------------------------------------------------------ templates

@dataclass(frozen=True)
class Template:
    marker: str
    items: tuple            # alternating ('lit', text) and ('slot', Slot)

    def slots(self) -> List[Slot]:
        return [x[1] for x in self.items if x[0] == 'slot']

    def __str__(self) -> str:
        def name(s):
            if s[0] == 'v': return s[1] if s[2] == 'id' else f'{s[2]}({s[1]})'
            if s[0] == 'aff': return f'{s[2]}*P{s[1]}{s[3]:+d}'
            if s[0] == 'b36off': return f'b36(P{s[1]}{s[2]:+d})'
            if s[0] == 'il': return f'interleave({s[1][1]}({s[1][0]}), {s[2][1]}({s[2][0]}))'
            if s[0] == 'sum': return f'{s[3]}(P{s[1]}+P{s[2]})' if s[3] != 'id' else f'P{s[1]}+P{s[2]}'
            return f'digits{{{s[1]}}}'
        return repr(self.marker) + ' ' + ' '.join(repr(x[1]) if x[0] == 'lit' else '[' + name(x[1]) + ']' for x in self.items)


def _bw(name: str, Ls: Sequence[int]) -> int:
    i, kind, _ = parse_base(name)
    m = _BASE.match(name)
    if kind == 'whole': return Ls[i]
    if kind == 'pad': return max(int(m.group(2)), Ls[i])
    a, b = (int(x) if x else None for x in (m.group(3), m.group(4)))
    return len(range(Ls[i])[a:b])


def _width(slot: Slot, Ls: Sequence[int]) -> Optional[str]:
    """Regex for a slot's value when the parts have lengths Ls."""
    k = slot[0]
    if k == 'D': return r'\d{%d}' % slot[1]
    if k == 'b36off': return '[0-9a-z]'
    if k == 'aff': return r'\d{1,10}'
    if k == 'il': return r'\d{%d}' % (_bw(slot[1][0], Ls) + _bw(slot[2][0], Ls))
    if k == 'sum': return {'id': r'\d{1,10}', 'hex': '[0-9a-f]{1,8}', 'b36': '[0-9a-z]{1,6}'}[slot[3]]
    b, tf = slot[1], slot[2]
    if tf == 'hex': return '[0-9a-f]{1,8}'
    if tf == 'b36': return '[0-9a-z]{1,6}'
    n = _bw(b, Ls)
    if tf.startswith('z'): n = max(n, int(tf[1:]))
    return r'\d{%d}' % n if n > 0 else None


def _patterns(space: Space, t: Template) -> List[re.Pattern]:
    out = []
    for Ls in itertools.product(*(range(lo, hi + 1) for lo, hi in space.lens)):
        parts = [re.escape(t.marker)]
        ok = True
        for kind, x in t.items:
            if kind == 'lit': parts.append(re.escape(x))
            else:
                w = _width(x, Ls)
                if w is None: ok = False; break
                parts.append('(' + w + ')')
        if ok: out.append(re.compile(''.join(parts)))
    return list({p.pattern: p for p in out}.values())


def _inverse(s: str, tf: str) -> List[str]:
    try:
        if tf == 'id': return [s]
        if tf == 'rev': return [s[::-1]]
        if tf == 'hex': return [str(int(s, 16))]
        if tf == 'b36': return [str(int(s, 36))]
        if tf.startswith('z'): return [s[k:] for k in range(len(s)) if set(s[:k]) <= {'0'} and s[k:]]
    except ValueError: return []
    return []


def read_slots(space: Space, slots: List[Slot], caps: List[str]) -> Set[str]:
    """Identifiers that a sequence of captured slot strings encodes: candidates for each part from the slots that carry
    it, kept only if every part is in range and encoding the identifier reproduces every captured slot."""
    n = space.fmt.n
    cand: List[Set[str]] = [set() for _ in range(n)]
    pre: Dict[Tuple[int, tuple], Set[str]] = defaultdict(set); suf: Dict[Tuple[int, tuple], Set[str]] = defaultdict(set)
    sums: List[Tuple[int, int, int]] = []
    for sl, cap in zip(slots, caps):
        k = sl[0]
        try:
            if k == 'v':
                i, kind, cut = parse_base(sl[1])
                for v in _inverse(cap, sl[2]):
                    if kind in ('whole', 'pad'): cand[i] |= set(space.canon(i, v))
                    elif kind == 'pre': pre[(i, cut)].add(v)
                    else: suf[(i, cut)].add(v)
            elif k == 'aff':
                q, r = divmod(int(cap) - sl[3], sl[2])
                if not r and q >= 0: cand[sl[1]] |= set(space.canon(sl[1], str(q)))
            elif k == 'b36off': cand[sl[1]] |= set(space.canon(sl[1], str(int(cap, 36) - sl[2])))
            elif k == 'sum':
                for v in _inverse(cap, sl[3]): sums.append((sl[1], sl[2], int(v)))
            elif k == 'il':
                (b1, t1), (b2, t2) = sl[1], sl[2]
                i1, i2 = int(_BASE.match(b1).group(1)), int(_BASE.match(b2).group(1))
                for L1 in range(space.lens[i1][0], space.lens[i1][1] + 1):
                    for L2 in range(space.lens[i2][0], space.lens[i2][1] + 1):
                        Ls = [0] * n; Ls[i1], Ls[i2] = L1, L2
                        la, lb = _bw(b1, Ls), _bw(b2, Ls)
                        if la + lb != len(cap): continue
                        m = min(la, lb)
                        a = cap[0:2 * m:2] + (cap[2 * m:] if la > lb else ''); b = cap[1:2 * m:2] + (cap[2 * m:] if lb > la else '')
                        for v in _inverse(a, t1): cand[i1] |= set(space.canon(i1, v))
                        for v in _inverse(b, t2): cand[i2] |= set(space.canon(i2, v))
        except (ValueError, IndexError): continue
    for (i, cut), ps in pre.items():
        for p in ps:
            for s in suf.get((i, cut), ()): cand[i] |= set(space.canon(i, p + s))
    for (i, cut), ss in suf.items():                 # a suffix alone completes a fixed-length part with a prefix seen in the examples
        if cand[i] or not space.fixed(i): continue
        for s in ss:
            for h in space.heads[i].get(space.lens[i][0] - len(s), ()): cand[i] |= set(space.canon(i, h + s))
    for _ in range(2):                               # a sum gives one part once the other is known
        for i, j, total in sums:
            for a, b in ((i, j), (j, i)):
                if cand[b] and not cand[a]:
                    for x in list(cand[b]): cand[a] |= set(space.canon(a, str(total - int(x)))) if total >= int(x) else set()
    if not all(cand): return set()
    out = set()
    for parts in itertools.islice(itertools.product(*(sorted(c) for c in cand)), 400):
        if all(sl[0] == 'D' or ev(sl, parts) == c for sl, c in zip(slots, caps)): out.add(space.fmt.build(parts))
    return out


def match_template(space: Space, t: Template, s: str, pats=None, spans: bool = False):
    """Identifiers that the template reads in s (no fragment removal). With `spans`, (identifier, digits of s outside
    the match) pairs: the wrapper text around a key holds no digits, so a right reading leaves none outside."""
    out = set()
    if t.marker and t.marker not in s: return out
    slots = t.slots()
    total = sum(c.isdigit() for c in s)
    for rx in (pats or _patterns(space, t)):
        for m in rx.finditer(s):
            got = read_slots(space, slots, list(m.groups()))
            if spans:
                inside = sum(c.isdigit() for c in s[m.start():m.end()])
                out |= {(g, total - inside) for g in got}
            else: out |= got
    return out


def _spans(space: Space, s: str, lookup: Dict[str, List[Slot]], parts: Sequence[str]) -> List[Tuple[int, int, Slot]]:
    """Occurrences of slot values in s. Fixed slots are looked up; affine slots are solved only on a whole run of digits
    or on what a fixed slot leaves of one, and a base-36 digit of a fixed-length part only right next to another slot."""
    out = []
    for v, slots in lookup.items():
        i = s.find(v)
        while i >= 0:
            out += [(i, i + len(v), sl) for sl in slots]; i = s.find(v, i + 1)
    pieces = set()
    for m in re.finditer(r'\d+', s):
        a, b = m.span(); pieces.add((a, b))
        for (x, y, _) in out:
            if a <= x < y <= b and (x == a or y == b):
                if x > a: pieces.add((a, x))
                if y < b: pieces.add((y, b))
    for a, b in pieces:
        run = s[a:b]
        if run[0] == '0' and len(run) > 1: continue
        v = int(run)
        for i, p in enumerate(parts):
            if not space.fixed(i) and b - a < 3: continue                # a short run is too easy to explain for a variable part
            x, scale = int(p), 10 ** len(p)
            for k in range(1, 10):
                c = v - k * x
                if (k, c) == (1, 0): continue
                if not ((k == 1 and -x <= c <= scale) or (k > 1 and 0 <= c <= scale)): continue
                out.append((a, b, ('aff', i, k, c)))
    near = {q for (x, y, _) in out for q in (x - 1, x - 2, y, y + 1)}
    for j in near:
        # a letter of the wrapper text (':keymch') is followed by more letters; a digit of a part is not ('b36mixz_0118000')
        if 0 <= j < len(s) and s[j] in _B36 and s[j].isalpha() and not (j + 1 < len(s) and s[j + 1].isalpha()):
            for i, p in enumerate(parts):
                if space.fixed(i): out.append((j, j + 1, ('b36off', i, int(s[j], 36) - int(p))))
    return out


# ------------------------------------------------------------------ which slot sets determine the identifier

def _roles(space: Space, slots: Iterable[Slot]) -> dict:
    """What one position can carry: whole parts, prefixes and suffixes of parts (by cut), pairs of parts (interleaving)."""
    whole, pre, suf, pairs, sums = set(), set(), set(), set(), set()
    for sl in slots:
        if sl[0] == 'v':
            i, kind, cut = parse_base(sl[1])
            if kind in ('whole', 'pad'): whole.add(i)
            elif kind == 'pre': pre.add((i, cut))
            else: suf.add((i, cut))
        elif sl[0] == 'aff': whole.add(sl[1])
        elif sl[0] == 'b36off': whole.add(sl[1])
        elif sl[0] == 'il':
            pairs.add(frozenset({int(_BASE.match(sl[1][0]).group(1)), int(_BASE.match(sl[2][0]).group(1))}))
        elif sl[0] == 'sum': sums.add((sl[1], sl[2]))
    return {'whole': whole, 'pre': pre, 'suf': suf, 'pairs': pairs, 'sums': sums}


def _can_decode(space: Space, roles: List[dict]) -> bool:
    """Whether one slot per position can determine every part: a part whole from one position, or a prefix and the
    complementary suffix from two, or (a part of fixed length whose prefixes the examples show) a suffix from one; an
    interleaved position carries two parts."""
    n = space.fmt.n

    def options(i, done):
        for p, r in enumerate(roles):
            if i in r['whole']: yield ('one', (p,), (i,))
            for a, b in r.get('sums', ()):                 # the sum of i and a part already determined
                if (i == a and b in done) or (i == b and a in done): yield ('one', (p,), (i,))
            for pr in r['pairs']:
                if i in pr: yield ('pair', (p,), tuple(pr))
            for (j, cut) in r['suf']:
                if j != i: continue
                for q, r2 in enumerate(roles):
                    if q != p and (i, cut) in r2['pre']: yield ('two', (p, q), (i,))
                if space.fixed(i):                 # the missing prefix is one the examples show
                    need = cut[1] if cut[0] == 'f' else space.lens[i][0] - cut[1]
                    if space.heads[i].get(need): yield ('one', (p,), (i,))

    def solve(done: Set[int], used: Set[int]) -> bool:
        if len(done) == n: return True
        for i in sorted(set(range(n)) - done):           # any order: a sum needs its other part first
            for _, pos, covers in options(i, done):
                if used & set(pos): continue
                if solve(done | set(covers), used | set(pos)): return True
        return False
    return solve(set(), set())


def decodable(space: Space, slots: Iterable[Slot]) -> bool:
    return _can_decode(space, [_roles(space, [sl]) for sl in slots])


def _chains(space: Space, s: str, nodes: Dict[Tuple[int, int], frozenset], max_slots: int = 5, max_gap: int = 4):
    """Chains of adjacent positions (gaps of at most max_gap characters, no punctuation mark) where one slot per position
    can determine the identifier, and the same chains grown by up to two adjacent positions."""
    by_start = defaultdict(list)
    for (a, b) in nodes: by_start[a].append((a, b))
    starts = sorted(by_start)
    roles = {nd: _roles(space, v) for nd, v in nodes.items()}
    def extend(chain, extra=0):
        if extra or _can_decode(space, [roles[nd] for nd in chain]):
            yield chain
            if extra >= 2 or len(chain) >= max_slots: return
            end = chain[-1][1]
            for st in starts:
                if st < end: continue
                if st - end > 2: break
                if any(c in MARKS for c in s[end:st]): continue
                for nd in by_start[st]: yield from extend(chain + [nd], extra + 1)
            return
        if len(chain) >= max_slots: return
        end = chain[-1][1]
        for st in starts:
            if st < end: continue
            if st - end > max_gap: break
            if any(c in MARKS for c in s[end:st]): continue
            for nd in by_start[st]: yield from extend(chain + [nd])
    for st in starts:
        for nd in by_start[st]: yield from extend([nd])


def _shapes_for(space: Space, s: str, parts: Sequence[str], lookup) -> Dict[tuple, Tuple[frozenset, ...]]:
    """{(marker, shape): {slot sets}}: for every chain of positions that can determine the identifier in s, its shape
    (literal gaps, digit gaps as wildcards, marker variants) and the slots each position could be, one tuple per chain."""
    nodes: Dict[Tuple[int, int], set] = defaultdict(set)
    for a, b, sl in _spans(space, s, lookup, parts): nodes[(a, b)].add(sl)
    nodes = {k: frozenset(v) for k, v in nodes.items()}
    out = {}
    for chain in _chains(space, s, nodes):
        shape, sets = [], []
        for i, nd in enumerate(chain):
            if i:
                gap = s[chain[i - 1][1]:nd[0]]
                if gap.isdigit(): shape.append(('slot',)); sets.append(frozenset({('D', len(gap))}))
                elif re.fullmatch(r'\d{1,3}[^\d' + re.escape(MARKS) + r']+', gap):        # check digits, then a separator
                    d = re.match(r'\d+', gap).group(); shape += [('slot',), ('lit', gap[len(d):])]; sets.append(frozenset({('D', len(d))}))
                elif any(c.isdigit() for c in gap): shape = None; break
                elif gap: shape.append(('lit', gap))
            shape.append(('slot',)); sets.append(nodes[nd])
        # one plain part alone is not a template (it would read any digit run)
        if shape is None or (len(sets) == 1 and any(sl[0] == 'v' and parse_base(sl[1])[1] == 'whole' and sl[2] == 'id' for sl in sets[0])): continue
        left = re.search(r'[A-Za-z0-9+]{0,7}$', s[:chain[0][0]]).group()      # markers may hold digits: 'h7e', 'b36y1k', 'n1'
        before = sum(c.isdigit() for c in s[:chain[0][0]]); after = sum(c.isdigit() for c in s[chain[-1][1]:])
        for k in range(len(left) + 1):
            mk = left[len(left) - k:]
            if mk.isdigit() or (mk and not mk[0].isalpha()): continue     # a marker starts with a letter
            # as in decoding, the template must explain every digit of the key (the wrapper text holds none): a chain
            # that leaves digits outside it and its marker is not a reading of this variant
            if after or before - sum(c.isdigit() for c in mk): continue
            # the same shape from another chain (a shorter value inside a longer one) is another alternative: positions
            # of different chains are not pooled, since that would pair slots that never occur together
            out.setdefault((mk, tuple(shape)), set()).add(tuple(sets))
    return out


def _assign(space: Space, examples: List[Tuple[int, Tuple[frozenset, ...]]], min_support: int = 3,
            parts_of: Optional[Dict[int, List[str]]] = None) -> List[Tuple[tuple, Set[int]]]:
    """Slot assignments for a shape seen in several examples, taken in turn (two families can share a shape): the one
    that fits the most examples, then the best one for the examples left, while it fits at least `min_support`. Ties go
    to the assignment whose slots explain more characters of the keys (a padded value over the shorter value inside it)."""
    out, left = [], list(examples)                      # (example, alternatives: tuples of slot sets, one per chain)
    n = len(next(iter(examples[0][1])))
    while len(left) >= min_support:
        ranked = []
        for p in range(n):
            c = Counter(sl for _, alts in left for sl in set().union(*(a[p] for a in alts)))
            ranked.append([sl for sl, _ in sorted(c.items(), key=lambda kv: (-kv[1], repr(kv[0])))[:6]])   # ties in a fixed order
        best, best_fit, best_len = None, set(), -1
        for combo in itertools.islice(itertools.product(*ranked), 4000):
            if not decodable(space, combo): continue
            fit = {i for i, alts in left if any(all(sl in a[p] for p, sl in enumerate(combo)) for a in alts)}
            if len(fit) < len(best_fit) or not fit: continue
            ln = sum(len(ev(sl, parts_of[i]) or '') if sl[0] != 'D' else sl[1] for i in list(fit)[:20] for sl in combo) if parts_of else 0
            if len(fit) > len(best_fit) or ln > best_len: best, best_fit, best_len = combo, fit, ln
        if best is None or len(best_fit) < min_support: break
        out.append((best, best_fit)); left = [(i, alts) for i, alts in left if i not in best_fit]
    return out


# ------------------------------------------------------------------ decoder

@dataclass
class Decoder:
    space: Space
    templates: List[Template]
    support: Dict[Template, int] = field(default_factory=dict)
    hows: Dict[Template, Dict[tuple, float]] = field(default_factory=dict)   # how fragments were removed where each template fit
    pooled: Dict[tuple, float] = field(default_factory=dict)                 # the same over all templates

    def __post_init__(self):
        self._pats = {t: _patterns(self.space, t) for t in self.templates}
        tot = sum(self.pooled.values()) or 1.0
        self._pool = {h: n / tot for h, n in self.pooled.items()}

    def _weight(self, t: Template, how: tuple) -> float:
        """support(t) * P(how | t), smoothed with the same over all templates. A template learned without OCR does not
        read OCR-normalised variants."""
        prior = self.hows.get(t) or {}
        if not prior: return 0.0 if how[1] else float(self.support.get(t, 1))
        if how[1] and not any(h[1] for h in prior): return 0.0
        tot = sum(prior.values())
        # a fragment shape seen with no template still reads, below every shape seen (a floor, not zero)
        return self.support.get(t, 1) * (prior.get(how, 0.0) + 2.0 * self._pool.get(how, 0.0) + UNSEEN) / (tot + 2.0)

    def readings(self, key: str) -> Dict[str, float]:
        """{identifier: weight} over every template and every way of removing a fragment; a reading must leave no digit
        of the key unexplained. An identifier keeps its best weight."""
        out: Dict[str, float] = {}
        vs = variants(key)
        for t in self.templates:
            for v, how in vs:
                if t.marker and t.marker not in v: continue
                w = self._weight(t, how)
                if w <= 0: continue
                for g, left in match_template(self.space, t, v, self._pats[t], spans=True):
                    if left == 0 and w > out.get(g, 0.0): out[g] = w
        return out

    def decode(self, key: str) -> Set[str]:
        """The readings with the highest weight."""
        r = self.readings(key)
        if not r: return set()
        top = max(r.values())
        return {g for g, w in r.items() if w >= top - 1e-9}


def collect(args) -> Dict[tuple, Dict[int, tuple]]:
    """Shapes seen in (index, noisy key, clean id) examples (the part of `learn` that can run in parallel):
    {shape: {example: (slot sets, how the fragment was removed in the variants that show it)}}."""
    space, examples = args
    seen: Dict[tuple, Dict[int, tuple]] = defaultdict(dict)
    for i, key, clean in examples:
        if Format.of(clean) != space.fmt: continue
        parts = space.fmt.parts(clean)
        lookup = defaultdict(list)
        for sl, v in catalog(parts): lookup[v].append(sl)
        for v, how in variants(key):
            for shp, alts in _shapes_for(space, v, parts, lookup).items():
                if i in seen[shp]: seen[shp][i][0].update(alts); seen[shp][i][1].add(how)
                else: seen[shp][i] = (set(alts), {how})
    return dict(seen)


def learn(examples: Iterable[Tuple[str, str]], min_support: int = 3, log=None, workers: int = 1) -> Decoder:
    """examples: (noisy key, clean identifier). The identifier format is the most common one among the clean values;
    examples in another format are left out. Returns the templates chosen by greedy set cover."""
    examples = list(examples)
    fmts = Counter(Format.of(c) for _, c in examples)
    fmt = fmts.most_common(1)[0][0]
    ex = [(i, k, c) for i, (k, c) in enumerate(examples) if Format.of(c) == fmt]
    space = Space.learn([c for _, _, c in ex])
    if log: log(f'format {fmt} ({len(ex)} of {len(examples)} examples), parts: lengths {space.lens}, ranges {space.ranges}')
    if workers > 1:
        import multiprocessing as mp
        with mp.Pool(workers) as pool: parts = pool.map(collect, [(space, ex[j::workers]) for j in range(workers)])
    else: parts = [collect((space, ex))]
    seen: Dict[tuple, Dict[int, tuple]] = defaultdict(dict)
    for part in parts:
        for shp, d in part.items(): seen[shp].update(d)
    if log: log(f'{len(ex)} examples, {len(seen)} shapes')
    parts_of = {i: space.fmt.parts(c) for i, _, c in ex}
    covers: Dict[Template, Set[int]] = {}; hows: Dict[Template, Counter] = {}; explained: Dict[Template, float] = {}
    for (marker, shape), got in sorted(seen.items(), key=lambda kv: repr(kv[0])):
        if len(got) < min_support: continue
        for combo, fit in _assign(space, [(i, alts) for i, (alts, _) in got.items()], min_support, parts_of):
            it = iter(combo)
            items = tuple(('slot', next(it)) if part[0] == 'slot' else part for part in shape)
            t = Template(marker, items); covers[t] = fit
            explained[t] = sum(len(ev(sl, parts_of[i]) or '') if sl[0] != 'D' else sl[1] for i in fit for sl in combo) / len(fit) + len(marker)
            hows[t] = Counter()
            for i in fit:
                for h in got[i][1]: hows[t][h] += 1 / len(got[i][1])
    groups = defaultdict(list)
    for t in covers: groups[t.items].append(t)
    keep = {}
    for items, ts in groups.items():               # the longest marker that keeps >= 90% of the support
        best = max(len(covers[t]) for t in ts)
        t = max((t for t in ts if len(covers[t]) >= 0.9 * best), key=lambda t: (len(t.marker), len(covers[t])))
        keep[t] = covers[t]
    chosen, done, support = [], set(), {}
    while True:
        # equal support: the template that explains more characters of the keys (a reading must explain every digit),
        # with fewer slots for the same characters (one reversed part rather than its pieces)
        t = max(keep, key=lambda t: (len(keep[t] - done), round(explained[t], 1), -len(t.slots()), len(t.marker), str(t)), default=None)
        if t is None or len(keep[t] - done) < min_support: break
        support[t] = len(keep[t] - done); chosen.append(t); done |= keep[t]
        if log: log(f'{support[t]:4d}  {t}')
    if log: log(f'{len(done)} of {len(ex)} examples explained by {len(chosen)} templates')
    pooled = Counter()
    for t in chosen: pooled.update(hows[t])
    return Decoder(space, chosen, support, {t: dict(hows[t]) for t in chosen}, dict(pooled))


# ------------------------------------------------------------------ examples from the data

_IDLIKE = re.compile(r'(?<![A-Za-z0-9])[A-Za-z]{0,8}[-_:#]?\d+(?:[-_.:/]\d+)*(?![A-Za-z0-9])')


def mine_examples(rows: Iterable[Tuple[str, Sequence[str]]], min_rows: int = 20, min_tie: float = 0.2) -> Tuple[List[Tuple[str, str]], Dict[str, object]]:
    """(noisy key, clean id) pairs from rows whose other text columns name the clean identifier.

    rows: (noisy key, the texts of the row's other columns). Identifier-like tokens are collected from the texts and
    grouped by format; the format chosen is the one that occurs exactly once in the most rows, among formats whose values
    are mostly distinct across rows (keys, not dates or counts) and whose digits are often all found in the noisy key
    (a weak tie to the key; transformed keys need not show them). Returns the pairs and a report."""
    rows = list(rows)
    per_fmt: Dict[Format, List[Tuple[int, str]]] = defaultdict(list)
    for r, (key, texts) in enumerate(rows):
        toks = Counter(t for tx in texts if tx for t in _IDLIKE.findall(str(tx)) if sum(c.isdigit() for c in t) >= 4)
        by = defaultdict(set)
        for t in toks: by[Format.of(t)].add(t)
        for f, ts in by.items():
            if len(ts) == 1: per_fmt[f].append((r, next(iter(ts))))
    report = {'rows': len(rows), 'formats': []}
    best, best_score = None, 0.0
    for f, hits in per_fmt.items():
        if len(hits) < min_rows: continue
        distinct = len({t for _, t in hits}) / len(hits)
        inkey = sum(1 for r, t in hits if not (Counter(c for c in t if c.isdigit()) - Counter(c for c in rows[r][0] if c.isdigit()))) / len(hits)
        score = len(hits) / len(rows) * distinct * (0.5 + inkey)
        report['formats'].append({'format': str(f), 'rows': len(hits), 'distinct': round(distinct, 3), 'digits_in_key': round(inkey, 3), 'score': round(score, 3)})
        # the token must be tied to the key: in a fair share of rows all its digits are in the key (keys that hide them
        # by an offset or a base are learned from the rows that do not)
        if distinct >= 0.8 and inkey >= min_tie and score > best_score: best, best_score = f, score
    report['formats'].sort(key=lambda x: -x['score'])
    report['chosen'] = str(best) if best else None
    pairs = [(rows[r][0], t) for r, t in per_fmt.get(best, [])] if best else []
    return pairs, report


# ------------------------------------------------------------------ two key columns, no examples

def _alnum(v: str) -> str: return re.sub(r'[^0-9a-z]', '', v.lower())


def _int(v: str) -> Optional[str]:
    d = re.sub(r'\D', '', v)
    return str(int(d)) if d else None


def _tail(v: str) -> str: return re.split(r'[_:/|\-.]', v.strip().lower())[-1]


CANONICAL_FORMS: Dict[str, Callable[[str], Optional[str]]] = {
    'as written': lambda v: v,
    'trimmed, without leading "#", lower case': lambda v: v.strip().lstrip('#').strip().lower(),
    'letters and digits only, lower case': _alnum,
    'the part after the last separator': _tail,
    'the digits as an integer': _int,
}


def canonical_maps(keys: Iterable) -> Tuple[List[str], Dict[str, Tuple[Dict[str, List[str]], bool]]]:
    """The distinct keys of a column and, per canonical form, {canonical key: keys} and whether the form merges more
    than 1% of distinct keys. Computed once per column and passed to `search_join` when a column is paired many times."""
    K = sorted({str(x) for x in keys if x is not None})
    out = {}
    for name, fn in CANONICAL_FORMS.items():
        m = defaultdict(list)
        for v in K:
            k = fn(v)
            if k: m[k].append(v)
        out[name] = (m, sum(len(v) > 1 for v in m.values()) > 0.01 * len(K))
    return K, out


def search_join(a_keys: Iterable, b_keys: Iterable, min_examples: int = 30, learn_decoders: bool = True, workers: int = 1, log=None,
                a_maps=None, b_maps=None, a_unique: Optional[bool] = None, b_unique: Optional[bool] = None) -> Dict[str, object]:
    """Canonical forms for two key columns, chosen without labels: the pair of forms (one per side) that matches the most
    keys while keeping distinct keys distinct. A form that merges keys of one side that 'as written' keeps apart is not
    used for that side, unless that side is known not to identify its rows (`a_unique` / `b_unique` False: a foreign
    key, which may spell one id several ways, 'KW0000010212' and 'kw_10212') and nearly all its merged keys find a
    partner. Then, if enough keys matched and some of one side did not, decoders are learned from the matched pairs
    (noisy key -> partner) and applied to the unmatched keys: the Auto-Join idea, with the decoders of `learn`.
    Returns the forms, match counts before and after, and the decoded keys."""
    A, MA = a_maps or canonical_maps(a_keys); B, MB = b_maps or canonical_maps(b_keys)
    raw = len(MA['as written'][0].keys() & MB['as written'][0].keys())
    best = ('as written', 'as written', raw)
    for fa, (ma, merges_a) in MA.items():
        if merges_a and a_unique is not False: continue                             # merges distinct keys of A
        for fb, (mb, merges_b) in MB.items():
            if merges_b and b_unique is not False: continue
            n = len(ma.keys() & mb.keys())
            if merges_a and n < 0.9 * len(ma): continue                             # a foreign key's spellings must land on ids
            if merges_b and n < 0.9 * len(mb): continue
            if n > best[2]: best = (fa, fb, n)
    fa, fb, n = best
    ma, mb = MA[fa][0], MB[fb][0]
    out = {'a_keys': len(A), 'b_keys': len(B), 'raw_matches': raw, 'form_a': fa, 'form_b': fb, 'matches': n}
    small = min(len(A), len(B))
    unmatched_a = [v for k, vs in ma.items() if k not in mb for v in vs]
    out['unmatched_a'] = len(unmatched_a)
    if learn_decoders and n >= min_examples and unmatched_a and n < 0.98 * small:
        pairs = [(ma[k][0], mb[k][0]) for k in ma.keys() & mb.keys()]
        dec = learn(pairs, min_support=3, workers=workers, log=log)
        bset = set(B); dec_hits = {}
        for v in unmatched_a:
            got = dec.decode(v)
            if len(got) == 1 and next(iter(got)) in bset: dec_hits[v] = next(iter(got))
        out.update(decoder_templates=[str(t) for t in dec.templates], decoded_unmatched=len(dec_hits), matches_after=n + len(dec_hits),
                   decoded_examples=list(dec_hits.items())[:5])
        out['_decoder'] = dec
    return out
