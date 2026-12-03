"""Checker v2: one judgement per step (design 2026-12-02, Sec. 5.1).

The v1 checker judged each extracted operation alone and could not tell a diagnostic query from the computation
of the answer. v2 makes one LLM call per step. The call sees the card, the step text, the agent's own Bash
`description`, the start of the step's output and the extracted operations, and returns

    {"role": "explore|build|answer", "verdicts": [{"field", "item", "verdict", "used", "preferred", "reason"}]}

The description and the output are used to decide the role; the verdict compares the code with the card.
A would-warn needs role build or answer and a mismatch (from a v1 rule or from the LLM). Cards, operation
extraction and the deterministic rules are those of v1.
"""
from __future__ import annotations
import json, time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .check import Verdict, _rules
from .steps import Op

ROLES = ('explore', 'build', 'answer')
FIELDS = ('population', 'filters', 'event_date_field', 'time_window', 'as_of_logic', 'aggregate', 'ranking')
LIST_FIELDS = ('filters',)
STEP_CHARS = 6000
OUTPUT_CHARS = 1500
MAX_ANCHORS = 12
MAX_VERDICTS = 4
SYSTEM = ('You check one step of a data-analysis agent against an intent card written for the question before the run. '
          'Reply with JSON only.')
EXAMPLE = ('Example (invented): the card lists filters ["0: order is shipped", "1: region is EU"]; the step is described as '
           '"Compute shipped EU revenue" and runs SELECT SUM(amount) FROM orders WHERE status = \'created\' AND region = \'EU\' '
           '-> {"role": "answer", "verdicts": [{"field": "filters", "item": 0, "verdict": "mismatch", "used": "status = created", '
           '"preferred": "order is shipped", "reason": "the question says shipped"}]}. The same card with a step described as '
           '"Check status values" that runs SELECT status, COUNT(*) FROM orders GROUP BY status -> {"role": "explore", "verdicts": []}.')


@dataclass
class Verdict2:
    field: str
    item: Optional[int]
    verdict: str          # consistent | mismatch | unclear
    source: str           # rule | llm
    used: str = ''
    preferred: str = ''
    reason: str = ''
    kind: str = ''


@dataclass
class StepResult:
    role: str = 'unknown'                 # explore | build | answer | unknown (no usable reply)
    verdicts: List[Verdict2] = field(default_factory=list)
    cost_usd: float = 0.0
    latency_s: float = 0.0
    error: Optional[str] = None

    def would_warns(self) -> List[Verdict2]:
        """Mismatches of a step that builds or computes the answer; nothing when the role is explore or unknown."""
        if self.role not in ('build', 'answer'): return []
        return [v for v in self.verdicts if v.verdict == 'mismatch']


def output_text(tool_response: Any) -> str:
    """Text of a tool response: the hook passes a dict (stdout, stderr), a replay passes the recorded string."""
    if isinstance(tool_response, str): return tool_response
    if isinstance(tool_response, dict):
        parts = [str(tool_response.get(k) or '') for k in ('stdout', 'stderr', 'output', 'content') if tool_response.get(k)]
        return '\n'.join(p for p in parts if p)
    if isinstance(tool_response, list):
        return '\n'.join(str(b.get('text') or '') if isinstance(b, dict) else str(b) for b in tool_response)
    return ''


def card_view(card: Dict[str, Any]) -> Dict[str, Any]:
    """The card as the checker sees it: list fields are numbered so that a verdict can name its item."""
    view = {k: v for k, v in card.items() if k not in ('status', 'candidates', 'reason')}
    for f in LIST_FIELDS:
        if isinstance(view.get(f), list): view[f] = [f'{i}: {x}' for i, x in enumerate(view[f])]
    return view


def step_prompt(card: Dict[str, Any], text: str, ops: List[Op], description: str, output: str) -> str:
    anchors = '\n'.join(f'- [{o.kind} -> {o.field}] {o.snippet[:200]}' for o in ops[:MAX_ANCHORS]) or '(none)'
    return ('Intent card for the question:\n' + json.dumps(card_view(card), ensure_ascii=False, default=str) +
            '\n\nThe agent ran this step. Its own one-line description of the step: "' + (description or '').strip()[:300] + '"\n'
            '\nStep code' + (' (truncated)' if len(text) > STEP_CHARS else '') + ':\n' + text[:STEP_CHARS] +
            '\n\nStart of the step\'s output:\n' + (output or '(no output)')[:OUTPUT_CHARS] +
            '\n\nOperations found in the code:\n' + anchors +
            '\n\n1. Role of the step. "explore": it looks at the data (schemas, formats, samples, counts, distinct values, sanity '
            'checks, connection tests), or it is a draft that failed or did not run. "build": it creates a table, file or variable '
            'set that later steps use. "answer": it computes the value, ranking or list the question asks for, even when the agent calls it a first attempt or '
            'goes on to verify it afterwards. Use the description and the output to decide.\n'
            '2. Only for "build" and "answer": for each card field among ' + ', '.join(FIELDS) + ' that the MAIN computation of the '
            'step sets, compare the code with the card. Ignore diagnostic queries and prints inside the step. "mismatch" only '
            'when the main computation clearly differs from the card in a way that would change the answer; "consistent" when it '
            'matches; leave out fields the step does not set and fields you cannot judge. A step need not apply every filter of '
            'the card: report a filter as missing only for an "answer" step. Showing more rows than the requested limit is not a '
            'mismatch. For filters, give "item" as the number of the card filter you compared with (null if none fits).\n'
            + EXAMPLE + '\nReply with JSON: {"role": "explore|build|answer", "verdicts": [{"field": "...", "item": null, '
            '"verdict": "consistent|mismatch", "used": "what the step does, a few words", "preferred": "the card\'s reading, a few '
            'words", "reason": "one short clause citing the question"}]}')


def _item(x: Any, card: Dict[str, Any], fld: str) -> Optional[int]:
    if fld not in LIST_FIELDS: return None
    try: i = int(x)
    except (TypeError, ValueError): return None
    n = len(card.get(fld) or []) if isinstance(card.get(fld), list) else 0
    return i if 0 <= i < n else None


def parse_reply(out: Any, card: Dict[str, Any]) -> Optional[StepResult]:
    """StepResult from the model's JSON, or None when the reply is unusable."""
    if not isinstance(out, dict) or out.get('role') not in ROLES: return None
    res = StepResult(role=out['role'])
    raw = out.get('verdicts')
    for v in (raw if isinstance(raw, list) else [])[:MAX_VERDICTS]:
        if not isinstance(v, dict) or v.get('field') not in FIELDS or v.get('verdict') not in ('consistent', 'mismatch'): continue
        used, pref, reason = (str(v.get(k) or '').strip()[:200] for k in ('used', 'preferred', 'reason'))
        if v['verdict'] == 'mismatch' and not (used and pref): continue      # an incomplete mismatch is not delivered
        res.verdicts.append(Verdict2(v['field'], _item(v.get('item'), card, v['field']), v['verdict'], 'llm', used, pref, reason))
    return res


def _rule_verdicts(card: Dict[str, Any], ops: List[Op]) -> List[Verdict2]:
    out: List[Verdict2] = []
    for op in ops:
        r: Optional[Verdict] = _rules(card, op)
        if r is None or r.verdict != 'mismatch': continue
        if any(v.field == r.field for v in out): continue
        out.append(Verdict2(r.field, None, 'mismatch', 'rule', r.used, r.preferred, r.reason, op.kind))
    return out


def check_step(card: Dict[str, Any], text: str, ops: List[Op], description: str, output: str, llm,
               budget_exhausted: bool = False) -> StepResult:
    """One StepResult per step. Never raises. Without a usable model reply the role is 'unknown' and nothing warns."""
    rules = _rule_verdicts(card, ops)
    if llm is None or budget_exhausted:
        return StepResult(verdicts=rules, error='budget' if budget_exhausted else 'no_llm')
    from ..llm import BudgetExceeded
    usage = getattr(llm, 'usage', None)
    before = float(getattr(usage, 'cost_usd', 0.0) or 0.0)
    t0 = time.time()
    try:
        out = llm.json(step_prompt(card, text, ops, description, output), SYSTEM, retries=1, max_tokens=700, tag='midrun.check2')
        err = None
    except BudgetExceeded:
        out, err = None, 'budget'
    except Exception as e:
        out, err = None, f'{type(e).__name__}: {str(e)[:200]}'
    cost = max(0.0, float(getattr(usage, 'cost_usd', 0.0) or 0.0) - before)
    lat = round(time.time() - t0, 3)
    res = parse_reply(out, card) if err is None else None
    if res is None:
        return StepResult(verdicts=rules, cost_usd=cost, latency_s=lat, error=err or 'bad_reply')
    seen = {v.field for v in rules}
    res.verdicts = rules + [v for v in res.verdicts if v.field not in seen]     # a rule's verdict wins for its field
    res.cost_usd, res.latency_s = cost, lat
    return res
