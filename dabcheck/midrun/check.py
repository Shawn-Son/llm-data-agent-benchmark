"""Check one operation against the intent card (spec Sec. 5.2, step 3).

Deterministic rules first (date column, window bounds with inclusivity, ranking limit, as-of rule without a
dated join); otherwise one LLM call per operation returning consistent | mismatch | unclear. Only mismatch warns.
"""
from __future__ import annotations
import calendar, datetime as dt, json, re, time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .steps import Op, _DATEY


@dataclass
class Verdict:
    field: str
    kind: str
    verdict: str          # consistent | mismatch | unclear
    source: str           # rule | llm
    used: str
    preferred: str
    reason: str
    cost_usd: float = 0.0
    latency_s: float = 0.0
    error: Optional[str] = None


VERDICTS = ('consistent', 'mismatch', 'unclear')
SYSTEM = ('You check one step of a data-analysis agent against an intent card written for the question before the run. '
          'Reply with JSON only.')
EXAMPLE = ('Example (invented): the card prefers "order shipped" (orders.shipped_at) for event_date_field and the step '
           "filters WHERE created_at >= '2020-03-01' -> {\"verdict\": \"mismatch\", \"used\": \"created_at\", \"preferred\": "
           '"order shipped", "reason": "the question says shipped"}.')


def _norm(col: Any) -> str:
    return str(col or '').split('.')[-1].strip('`"[] ').lower().replace('_', '')


def _range(lit: str) -> Optional[Tuple[dt.date, dt.date]]:
    """First and last day covered by a date literal ('2023-04-05', '2023-04' or '2023')."""
    m = re.match(r'^\s*(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?', str(lit or ''))
    if not m: return None
    try:
        y = int(m.group(1))
        if m.group(3): d = dt.date(y, int(m.group(2)), int(m.group(3))); return d, d
        if m.group(2):
            mo = int(m.group(2)); return dt.date(y, mo, 1), dt.date(y, mo, calendar.monthrange(y, mo)[1])
        return dt.date(y, 1, 1), dt.date(y, 12, 31)
    except ValueError:
        return None


def _date_fork(card: Dict[str, Any]) -> Tuple[Set[str], Set[str], str, str]:
    """(preferred columns, alternative columns, preferred reading, reason) for event_date_field."""
    for f in card.get('forks') or []:
        if isinstance(f, dict) and f.get('field') == 'event_date_field':
            pref, alts = set(), set()
            for o in f.get('options') or []:
                if not isinstance(o, dict): continue
                target = pref if o.get('reading') == f.get('preferred') else alts
                target.update(_norm(c) for c in o.get('columns') or [])
            return pref, alts - pref, str(f.get('preferred') or ''), str(f.get('reason') or '')
    edf = card.get('event_date_field')
    return ({_norm(edf)} if isinstance(edf, str) and edf else set()), set(), str(edf or ''), 'the question names this date'


def _window_rule(card: Dict[str, Any], op: Op) -> Optional[Verdict]:
    tw = card.get('time_window') or {}
    if not isinstance(tw, dict): return None
    s, e = _range(tw.get('start')), _range(tw.get('end'))
    incl = str(tw.get('end_inclusive', True)).strip().lower() != 'false'
    cs = s[0] if s else None
    ce = (e[1] if incl else e[0] - dt.timedelta(days=1)) if e else None
    if not (cs or ce): return None
    lowers, uppers = [], []
    for b in op.bounds or []:
        if len(b) != 2: continue
        r = _range(b[1])
        if not r: continue
        cmp = b[0]
        if cmp == '>=': lowers.append(r[0])
        elif cmp == '>': lowers.append(r[1] + dt.timedelta(days=1))
        elif cmp == '<=': uppers.append(r[1])
        elif cmp == '<': uppers.append(r[0] - dt.timedelta(days=1))
        elif cmp in ('=', 'prefix'): lowers.append(r[0]); uppers.append(r[1])
    lo = max(lowers) if lowers else None
    hi = min(uppers) if uppers else None
    if (lo and cs and lo != cs) or (hi and ce and hi != ce):
        used = f"{lo.isoformat() if lo else 'open start'} to {hi.isoformat() if hi else 'open end'}"
        preferred = f"{cs.isoformat() if cs else 'open start'} to {ce.isoformat() if ce else 'open end'}"
        reason = (f"the window runs from {tw.get('start') or 'the beginning'} to {tw.get('end') or 'the end'}, "
                  f"end {'included' if incl else 'excluded'}")
        return Verdict('time_window', op.kind, 'mismatch', 'rule', used, preferred, reason)
    return None


def _rules(card: Dict[str, Any], op: Op) -> Optional[Verdict]:
    if op.kind == 'date_filter':
        pref, alts, reading, reason = _date_fork(card)
        cols = {_norm(c) for c in op.columns}
        if pref and cols & pref:
            w = _window_rule(card, op)
            if w: return w
            return Verdict('event_date_field', op.kind, 'consistent', 'rule', ', '.join(op.columns), reading, 'preferred date column and window')
        if cols & alts:
            return Verdict('event_date_field', op.kind, 'mismatch', 'rule', ', '.join(op.columns), reading, reason)
        return None
    if op.kind == 'rank':
        rk = card.get('ranking') or {}
        lim = rk.get('limit') if isinstance(rk, dict) else None
        try: lim = int(lim) if lim not in (None, '', 'null') else None
        except (TypeError, ValueError): lim = None
        got = next((int(x) for x in op.literals if str(x).strip().isdigit()), None)
        if lim is not None and got is not None and got < lim:   # showing more rows than asked is inspection, not a wrong answer
            metric = rk.get('metric') if isinstance(rk, dict) else None
            return Verdict('ranking', op.kind, 'mismatch', 'rule', f'top {got}', f'top {lim}',
                           f'the question asks for {lim} result{"s" if lim != 1 else ""}' + (f' by {metric}' if metric else ''))
    if op.kind == 'join' and card.get('as_of_logic'):
        dated = any(_DATEY.search(str(c)) for c in op.columns) or 'asof' in op.literals
        if not dated:
            return Verdict('as_of_logic', op.kind, 'mismatch', 'rule', 'a join on ' + (', '.join(op.columns) or 'keys only') + ' with no date condition',
                           str(card['as_of_logic']), 'the question asks for values as of a date')
    return None


def _prompt(card: Dict[str, Any], op: Op) -> str:
    view = {k: v for k, v in card.items() if k not in ('status', 'candidates', 'reason')}
    ctx = getattr(op, 'context', '') or ''
    return ('Intent card for the question:\n' + json.dumps(view, ensure_ascii=False, default=str) +
            f'\n\nAgent step (operation kind {op.kind}, card field {op.field}; columns {op.columns}; literals {op.literals}):\n'
            f'{op.snippet}\n' + (f'\nSurrounding code (to tell what the columns mean):\n{ctx}\n' if ctx and ctx != op.snippet else '') +
            f'\nDoes the step\'s value for {op.field} match the card\'s preferred reading? A step that computes, orders, limits or '
            'filters the final ranking, aggregate or population IS about that field, even when columns are positional (r[1], '
            'row[2]): use the surrounding code (e.g. the SELECT that produced the rows) to tell what they are. Answer "mismatch" '
            'only when it clearly differs (listing more rows than the requested limit to inspect them is not a mismatch; judge '
            'the ordering metric and the population instead); "consistent" when it matches; "unclear" only for exploration, peeks, lookups or steps '
            f'not about this field.\n{EXAMPLE}\nReply with JSON: {{"verdict": "consistent|mismatch|unclear", "used": "the step\'s '
            'value, a few words", "preferred": "the card\'s reading, a few words", "reason": "one short clause citing the question"}')


def check_op(card: Dict[str, Any], op: Op, llm) -> Verdict:
    r = _rules(card, op)
    if r is not None: return r
    if llm is None: return Verdict(op.field, op.kind, 'unclear', 'llm', '', '', '', error='no_llm')
    from ..llm import BudgetExceeded
    usage = getattr(llm, 'usage', None)
    before = float(getattr(usage, 'cost_usd', 0.0) or 0.0)
    t0 = time.time()
    try:
        out = llm.json(_prompt(card, op), SYSTEM, retries=1, max_tokens=400, tag='midrun.check')
        err = None
    except BudgetExceeded:
        out, err = None, 'budget'
    except Exception as e:
        out, err = None, f'{type(e).__name__}: {str(e)[:200]}'
    cost = max(0.0, float(getattr(usage, 'cost_usd', 0.0) or 0.0) - before)
    lat = round(time.time() - t0, 3)
    v = Verdict(op.field, op.kind, 'unclear', 'llm', '', '', '', cost, lat, err)
    if err: return v
    if not isinstance(out, dict) or out.get('verdict') not in VERDICTS:
        v.error = 'bad_reply'; return v
    v.verdict = out['verdict']
    v.used, v.preferred, v.reason = (str(out.get(k) or '').strip()[:200] for k in ('used', 'preferred', 'reason'))
    if v.verdict == 'mismatch' and not (v.used and v.preferred):
        v.verdict, v.error = 'unclear', 'incomplete_mismatch'
    return v


MAX_OPS_PER_STEP = 12
DEADLINE_S = 40.0


def check_ops(card: Dict[str, Any], ops: List[Op], llm, budget_exhausted: bool = False, deadline_s: float = DEADLINE_S,
              on_verdict: Optional[Callable[[Op, Verdict], None]] = None, max_ops: int = MAX_OPS_PER_STEP) -> List[Verdict]:
    """One verdict per operation, in order; `on_verdict(op, v)` is called as each one is produced (the hook logs and
    charges there, so a kill loses at most one row). Operations past `max_ops` get error='op_cap'; once `deadline_s`
    has passed, the remaining ones get error='deadline'; after the budget is exhausted (before or during the
    question) they get error='budget'. All of these have verdict 'unclear', so nothing more is delivered."""
    out: List[Verdict] = []
    t0 = time.monotonic()
    for i, op in enumerate(ops):
        err = ('op_cap' if i >= max_ops else 'budget' if budget_exhausted
               else 'deadline' if time.monotonic() - t0 > deadline_s else None)
        if err: v = Verdict(op.field, op.kind, 'unclear', 'llm' if err == 'budget' else 'rule', '', '', '', error=err)
        else:
            v = check_op(card, op, llm)
            if v.error == 'budget': budget_exhausted = True
        out.append(v)
        if on_verdict is not None: on_verdict(op, v)
    return out
