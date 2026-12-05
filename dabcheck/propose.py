"""Propose and verify: an LLM proposes a small transformation from examples, the data decides whether it is kept.

A probe that finds a join whose keys are written differently on the two sides (`join_match`, cause 'encoding') can
only say so; decoding the keys is left to the agent, which may not see how. Here a model is shown a few keys of each
side that find no partner and asked for two Python functions, `left(x)` and `right(x)`, that map both columns onto a
common key. Nothing it writes is trusted. A proposal is kept only when the data accepts it, without labels:

  generalises    the keys shown to the model come from one half of the unmatched keys (split by a hash of the key);
                 the proposal must match keys of the other half, which it never saw. A lookup table copied from the
                 examples matches nothing there.
  gains          it matches at least `min_gain` more keys of the smaller side than the best canonical rule does.
  keeps          keys that matched before still match the same partners (at least 98% of them).
  distinct       on a side whose values identify rows (a primary key), distinct keys stay distinct: a function that
                 merges them (everything -> '') would match everything.

Proposals are Python source run under a whitelist (no imports, no attribute names with '_', a few builtins and `re`)
and a time limit. The model sees column names and key values only, never the question or the answer.
"""
from __future__ import annotations
import ast, hashlib, json, re, signal, threading, time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

PROPOSER_MODEL = 'claude-opus-5-5'

_BUILTINS = {n: __builtins__[n] if isinstance(__builtins__, dict) else getattr(__builtins__, n) for n in (
    'str', 'int', 'float', 'len', 'range', 'min', 'max', 'sorted', 'reversed', 'enumerate', 'zip', 'abs', 'ord', 'chr',
    'bool', 'list', 'dict', 'set', 'tuple', 'any', 'all', 'map', 'filter', 'isinstance', 'sum', 'divmod', 'pow', 'round',
    'hex', 'oct', 'bin', 'format', 'ValueError', 'TypeError', 'KeyError', 'IndexError', 'Exception', 'None', 'True', 'False')
    if (n in __builtins__ if isinstance(__builtins__, dict) else hasattr(__builtins__, n))}
_FORBIDDEN_CALLS = {'eval', 'exec', 'open', 'compile', 'getattr', 'setattr', 'delattr', 'globals', 'locals', 'vars',
                    '__import__', 'input', 'breakpoint', 'help', 'dir', 'type', 'object', 'super', 'memoryview', 'exit', 'quit'}


import math, string
_MODULES = {'re': re, 'math': math, 'string': string}


class Rejected(Exception):
    """A proposal that cannot be run (unsafe, does not compile, raises everywhere or runs too long)."""


def compile_fn(src: str, name: str) -> Callable[[Any], Any]:
    """The function `name` defined by `src`, after an AST whitelist check. Raises Rejected."""
    try: tree = ast.parse(src)
    except SyntaxError as e: raise Rejected(f'syntax: {e.msg}')
    for node in ast.walk(tree):
        # `import re` (or math, string) is harmless and models write it out of habit: those modules are provided
        if isinstance(node, ast.Import) and all(a.name in _MODULES and a.asname is None for a in node.names): continue
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.With, ast.AsyncWith, ast.AsyncFunctionDef,
                             ast.Await, ast.Yield, ast.YieldFrom, ast.ClassDef, ast.Delete)):
            raise Rejected(f'{type(node).__name__} is not allowed')
        if isinstance(node, ast.Attribute) and node.attr.startswith('_'): raise Rejected('private attribute')
        if isinstance(node, ast.Name) and (node.id.startswith('__') or node.id in _FORBIDDEN_CALLS): raise Rejected(f'name {node.id}')
    tree.body = [s for s in tree.body if not isinstance(s, ast.Import)]
    for node in ast.walk(tree):
        if hasattr(node, 'body') and isinstance(node.body, list):
            node.body = [s for s in node.body if not isinstance(s, ast.Import)] or [ast.Pass()]
    ast.fix_missing_locations(tree)
    ns: Dict[str, Any] = {'__builtins__': _BUILTINS, **_MODULES}
    try: exec(compile(tree, '<proposal>', 'exec'), ns)
    except Exception as e: raise Rejected(f'definition failed: {type(e).__name__}')
    fn = ns.get(name)
    if not callable(fn): raise Rejected(f'no function {name}')
    return fn


class _Timeout(Exception): pass


def apply(fn: Callable, values: Iterable[str], seconds: float = 20.0) -> Dict[str, Optional[str]]:
    """{value: str(fn(value)) or None}. A value it raises on maps to None. The whole call is limited to `seconds`
    (by a timer signal when run on the main thread, by a check between values otherwise)."""
    out: Dict[str, Optional[str]] = {}
    main = threading.current_thread() is threading.main_thread()
    def ring(*_): raise _Timeout()
    old = signal.signal(signal.SIGALRM, ring) if main else None
    if main: signal.setitimer(signal.ITIMER_REAL, seconds)
    t0 = time.time()
    try:
        for i, v in enumerate(values):
            try:
                k = fn(v)
                out[v] = None if k is None or k == '' else str(k)
            except _Timeout: raise
            except Exception: out[v] = None
            if not main and i % 512 == 0 and time.time() - t0 > seconds: raise _Timeout()
    except _Timeout: raise Rejected(f'ran longer than {seconds:.0f}s')
    finally:
        if main: signal.setitimer(signal.ITIMER_REAL, 0); signal.signal(signal.SIGALRM, old)
    return out


def _half(v: str) -> int:
    return hashlib.md5(v.encode()).digest()[0] & 1


@dataclass
class JoinVerdict:
    accepted: bool
    reasons: List[str]
    left_src: str = ''
    right_src: str = ''
    why: str = ''
    matched_before: int = 0
    matched_after: int = 0
    smaller_side: int = 0
    unseen_unmatched: int = 0
    unseen_gained: int = 0
    kept_share: float = 1.0
    examples: List[Tuple[str, str]] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return dict(self.__dict__)


def _index(keys: Dict[str, Optional[str]]) -> Dict[str, List[str]]:
    m = defaultdict(list)
    for v, k in keys.items():
        if k is not None: m[k].append(v)
    return m


def _collisions(keys: Dict[str, Optional[str]]) -> float:
    """Share of distinct values that share their key with another value."""
    m = _index(keys)
    return sum(len(vs) for vs in m.values() if len(vs) > 1) / max(len(keys), 1)


class JoinProblem:
    """Two key columns (distinct values, with how often each occurs) and the baseline every proposal must beat: the
    best canonical rule, or the keys as written."""

    def __init__(self, left_name: str, right_name: str, left_raw: Sequence[Any], right_raw: Sequence[Any],
                 baseline: Optional[Callable[[str], Optional[str]]] = None):
        self.left_name, self.right_name = left_name, right_name
        self.L = sorted({str(v) for v in left_raw if v is not None}); self.R = sorted({str(v) for v in right_raw if v is not None})
        self.l_unique = len(self.L) >= 0.95 * max(sum(1 for v in left_raw if v is not None), 1)
        self.r_unique = len(self.R) >= 0.95 * max(sum(1 for v in right_raw if v is not None), 1)
        base = baseline or (lambda x: x)
        self.bl = {v: base(v) for v in self.L}; self.br = {v: base(v) for v in self.R}
        rset = _index(self.br)
        self.base_partner = {v: set(rset.get(k, ())) for v, k in self.bl.items() if k is not None and k in rset}
        # the smaller side is where the match rate is read; the other side is searched for partners
        self.left_small = len(self.L) <= len(self.R)

    def small(self) -> List[str]: return self.L if self.left_small else self.R

    def unmatched(self) -> Tuple[List[str], List[str]]:
        rmatched = set().union(*self.base_partner.values()) if self.base_partner else set()
        return [v for v in self.L if v not in self.base_partner], [v for v in self.R if v not in rmatched]

    def examples_for_model(self, k: int = 12) -> Dict[str, Any]:
        """Unmatched keys of the half the model may see, and a few pairs that matched as written."""
        ul, ur = self.unmatched()
        seen_l = [v for v in ul if _half(v) == 0]; seen_r = [v for v in ur if _half(v) == 0]
        step_l = max(len(seen_l) // k, 1); step_r = max(len(seen_r) // k, 1)
        pairs = [(v, sorted(p)[0]) for v, p in list(self.base_partner.items())[:: max(len(self.base_partner) // 6, 1)]][:6]
        return {'left_unmatched': seen_l[::step_l][:k], 'right_unmatched': seen_r[::step_r][:k], 'matched_pairs': pairs,
                'left_count': len(self.L), 'right_count': len(self.R), 'left_unmatched_count': len(ul), 'right_unmatched_count': len(ur)}

    def verify(self, left_src: str, right_src: str, why: str = '', *, min_gain: int = 5, seconds: float = 20.0) -> JoinVerdict:
        try:
            lf = compile_fn(left_src, 'left'); rf = compile_fn(right_src, 'right')
            kl = apply(lf, self.L, seconds); kr = apply(rf, self.R, seconds)
        except Rejected as e:
            return JoinVerdict(False, [str(e)], left_src, right_src, why)
        reasons = []
        ri = _index(kr)
        partner = {v: set(ri.get(k, ())) for v, k in kl.items() if k is not None and k in ri}
        if self.left_small: matched_before, matched_after = len(self.base_partner), len(partner); small = len(self.L)
        else:
            li = _index(kl)
            matched_before = len(set().union(*self.base_partner.values())) if self.base_partner else 0
            matched_after = sum(1 for v, k in kr.items() if k is not None and k in li); small = len(self.R)
        # keeps: what matched before keeps its partners
        kept = sum(1 for v, p in self.base_partner.items() if p & partner.get(v, set())) / max(len(self.base_partner), 1)
        if self.base_partner and kept < 0.98: reasons.append(f'breaks {round(100 * (1 - kept))}% of the keys that matched before')
        # distinct: a side that identifies rows keeps its keys apart
        for name, keys, unique in (('left', kl, self.l_unique), ('right', kr, self.r_unique)):
            if unique and _collisions(keys) > 0.01: reasons.append(f'merges {round(100 * _collisions(keys))}% of the distinct {name} keys')
        if not self.l_unique and not self.r_unique:
            side = kl if len(self.L) >= len(self.R) else kr
            if _collisions(side) > 0.01: reasons.append('merges distinct keys of the larger side')
        # generalises: keys of the unseen half that were unmatched and now find a partner
        ul, ur = self.unmatched()
        unseen = [v for v in (ul if self.left_small else ur) if _half(v) == 1]
        if self.left_small: gained = sum(1 for v in unseen if v in partner)
        else:
            li = _index(kl); gained = sum(1 for v in unseen if kr.get(v) is not None and kr[v] in li)
        need = max(min_gain // 2, 1, round(0.05 * len(unseen)))
        if gained < need: reasons.append(f'matches {gained} of {len(unseen)} unmatched keys it was not shown (needs {need})')
        if matched_after - matched_before < min_gain: reasons.append(f'gains {matched_after - matched_before} keys (needs {min_gain})')
        if self.left_small: ex = [(v, sorted(partner[v])[0]) for v in ul if v in partner][:3]
        else:
            li = _index(kl); ex = [(v, sorted(li[kr[v]])[0]) for v in ur if kr.get(v) is not None and kr[v] in li][:3]
        return JoinVerdict(not reasons, reasons, left_src, right_src, why, matched_before, matched_after, small, len(unseen), gained, round(kept, 4), ex)


SYSTEM = ('You write small, general Python functions that normalise identifier columns so that two tables can be '
          'joined. You are shown key values only. Reply with JSON only.')


def _prompt(p: JoinProblem, ex: Dict[str, Any], feedback: str = '') -> str:
    j = lambda xs: json.dumps(xs, ensure_ascii=False)
    pairs = '\n'.join(f'  {j(a)}  <->  {j(b)}' for a, b in ex['matched_pairs']) or '  (none)'
    return f"""Two columns are meant to be joined: LEFT = {p.left_name} ({ex['left_count']} distinct values) and RIGHT = {p.right_name} ({ex['right_count']} distinct values).
As written, {ex['left_unmatched_count']} LEFT values and {ex['right_unmatched_count']} RIGHT values find no partner.

Some values that already match:
{pairs}

Some LEFT values with no partner: {j(ex['left_unmatched'])}
Some RIGHT values with no partner: {j(ex['right_unmatched'])}

If the two columns write the same identifiers in different ways, write two Python functions, `def left(x):` and
`def right(x):`, each taking one value as a string and returning a canonical key (a string, or None when the value
holds no identifier), so that values naming the same identifier get the same key. Rules:
- General rules only (parsing, stripping, padding, reordering, base conversion, ...), never a table of the values above:
  the functions are checked on other values that you are not shown.
- Values that match today must keep matching. Distinct identifiers must keep distinct keys.
- Only the modules `re`, `math`, `string` and basic builtins are available; nothing else can be imported.
{feedback}
Reply with a JSON list of up to 3 alternative proposals, the most likely first:
[{{"why": "one sentence on the encoding you see", "left": "def left(x):\\n    ...", "right": "def right(x):\\n    ..."}}]
If you see no common encoding, reply []."""


def propose_join(llm, p: JoinProblem, *, model: str = PROPOSER_MODEL, rounds: int = 2, min_gain: int = 5,
                 effort: str = 'low', deadline: Optional[float] = None, log: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Ask for proposals, verify each, and ask again with the verifier's reasons when none is accepted (not after
    `deadline`, a time.time() value). Returns {'accepted': JoinVerdict as dict or None, 'tried': [verdicts], 'calls': n}."""
    ex = p.examples_for_model()
    tried: List[JoinVerdict] = []; feedback = ''; calls = 0
    for r in range(rounds):
        if deadline is not None and time.time() > deadline: break
        calls += 1
        try: got = llm.json(_prompt(p, ex, feedback), SYSTEM, model=model, max_tokens=8000, effort=effort, tag='propose_join')
        except Exception as e:
            if log: log(f'proposer failed: {type(e).__name__}: {str(e)[:120]}')
            break
        if not isinstance(got, list) or not got: break
        for g in got[:3]:
            if not isinstance(g, dict): continue
            v = p.verify(str(g.get('left', '')), str(g.get('right', '')), str(g.get('why', ''))[:200], min_gain=min_gain)
            tried.append(v)
            if log: log(f'  proposal: {v.why[:80]} -> {"accepted" if v.accepted else "; ".join(v.reasons)}')
            if v.accepted:
                best = max((t for t in tried if t.accepted), key=lambda t: t.matched_after)
                return {'accepted': best.as_dict(), 'tried': [t.as_dict() for t in tried], 'calls': calls}
        feedback = 'Earlier proposals were rejected by the check on the data:\n' + '\n'.join(
            f'- {t.why[:100]}: {"; ".join(t.reasons)}' for t in tried[-3:]) + '\n'
    return {'accepted': None, 'tried': [t.as_dict() for t in tried], 'calls': calls}


# ------------------------------------------------------------------ decoders from labelled examples
# When labelled pairs exist (a noisy key and the id it names, mined from text of the same row: keysearch.mine_examples),
# the model writes `decode(x)` from a sample of them and is shown, round after round, the training pairs its current
# function gets wrong (counterexample-guided). The pairs held out for testing are never shown and never used to choose.

def score_decoder(fn: Callable, pairs: Sequence[Tuple[str, str]], seconds: float = 60.0) -> Dict[str, Any]:
    got = apply(fn, [k for k, _ in pairs], seconds)
    right = sum(1 for k, v in pairs if got.get(k) == v); none = sum(1 for k, _ in pairs if got.get(k) is None)
    wrong = len(pairs) - right - none
    return {'n': len(pairs), 'right': right, 'wrong': wrong, 'none': none,
            'precision': round(right / max(right + wrong, 1), 4), 'coverage': round(right / max(len(pairs), 1), 4),
            'failures': [(k, v, got.get(k)) for k, v in pairs if got.get(k) != v]}


def _shape(v: str) -> str:
    return re.sub(r'(.)\1+', r'\1', ''.join('A' if c.isalpha() else '9' if c.isdigit() else c for c in v))


def _spread(pairs: Sequence[Tuple[str, str]], k: int, seed: int = 0) -> List[Tuple[str, str]]:
    """k pairs taken round-robin over key shapes, so rarer spellings are shown too."""
    import random
    groups = defaultdict(list)
    for p in pairs: groups[_shape(p[0])].append(p)
    rng = random.Random(seed); order = sorted(groups, key=lambda s: (-len(groups[s]), s))
    for s in order: rng.shuffle(groups[s])
    out = []
    while len(out) < k and any(groups[s] for s in order):
        for s in order:
            if groups[s] and len(out) < k: out.append(groups[s].pop())
    return out


DECODER_SYSTEM = ('You write general Python functions that decode noisy identifier strings into the canonical identifier '
                  'they encode. Reply with JSON only.')


def _decoder_prompt(train_show, current: str = '', failures=(), stats: Optional[Dict[str, Any]] = None, rejected: str = '') -> str:
    j = lambda x: json.dumps(x, ensure_ascii=False)
    ex = '\n'.join(f'  {j(k)}  ->  {j(v)}' for k, v in train_show)
    out = f"""Each noisy key below names one canonical identifier (shown after the arrow). Several encodings may be mixed.

{ex}

Write `def decode(x):` that returns the canonical identifier for a noisy key, or None when it cannot tell. Rules:
- General rules only (parsing, reordering, reversing, base or arithmetic conversion, ...): the function is scored on
  other keys you are not shown, so a table of these examples is useless.
- Returning None is better than guessing: a wrong identifier costs more than no answer.
- Only the modules `re`, `math`, `string` and basic builtins are available; nothing else can be imported.
"""
    if rejected: out += f'\nYour last function could not be run: {rejected}. Keep to the rules above.\n'
    if current:
        fl = '\n'.join(f'  {j(k)}  should be {j(v)}, got {j(g)}' for k, v, g in failures)
        out += f"""
Your current function:
{current}
On the training keys it is right {stats['right']}, wrong {stats['wrong']}, no answer {stats['none']} of {stats['n']}. Some keys it gets wrong or misses:
{fl}
Improve it (keep what works) and return the whole function.
"""
    return out + '\nReply with JSON: {"why": "the encodings you see", "decode": "def decode(x):\\n    ..."}'


def propose_decoder(llm, train: Sequence[Tuple[str, str]], test: Sequence[Tuple[str, str]], *, model: str = PROPOSER_MODEL,
                    rounds: int = 4, show: int = 40, effort: str = 'medium', log: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Counterexample-guided decoder writing. The function kept is the best on the training pairs (right - 5 * wrong);
    its score on `test` is reported, never used. Returns {'best': {...}, 'rounds': [...]}."""
    shown = _spread(train, show)
    history, best, current, stats, fails, rejected = [], None, '', None, [], ''
    for r in range(rounds):
        try: got = llm.json(_decoder_prompt(shown, current, fails, stats, rejected), DECODER_SYSTEM, model=model, max_tokens=16000, effort=effort, tag='propose_decoder')
        except Exception as e:
            if log: log(f'  round {r}: proposer failed: {type(e).__name__}: {str(e)[:120]}')
            break
        src = str((got or {}).get('decode', '')) if isinstance(got, dict) else ''
        try:
            fn = compile_fn(src, 'decode'); s = score_decoder(fn, train)
        except Rejected as e:
            history.append({'round': r, 'rejected': str(e)}); rejected = str(e)
            if log: log(f'  round {r}: rejected: {e}')
            continue
        rejected = ''
        entry ={'round': r, 'why': str(got.get('why', ''))[:300], 'train': {k: v for k, v in s.items() if k != 'failures'}, 'src': src}
        history.append(entry)
        if log: log(f"  round {r}: train right {s['right']} wrong {s['wrong']} none {s['none']} of {s['n']}")
        if best is None or s['right'] - 5 * s['wrong'] > best['train']['right'] - 5 * best['train']['wrong']: best = entry
        current, stats = best['src'], best['train']
        fails = _spread([(k, v) for k, v, g in score_decoder(compile_fn(best['src'], 'decode'), train)['failures']], 25, seed=r + 1)
        fails = [(k, v, apply(compile_fn(best['src'], 'decode'), [k]).get(k)) for k, v in fails]
        if not fails: break
    if best:
        t = score_decoder(compile_fn(best['src'], 'decode'), test)
        best = dict(best, test={k: v for k, v in t.items() if k != 'failures'}, test_failures=t['failures'][:20])
    return {'best': best, 'rounds': history}
