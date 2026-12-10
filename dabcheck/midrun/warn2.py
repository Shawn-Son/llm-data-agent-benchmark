"""Warning text and delivery state of checker v2 (design 2026-12-02, Sec. 5.2 and 5.3).

One message per step, covering at most two fields; a (field, item) pair is delivered at most once; at most three
messages per question. The warning carries no instruction about the answer format: that sentence is in the task
prompt footer of every condition.
"""
from __future__ import annotations
from pathlib import Path
from typing import Any, Dict, List, Optional

from .ledger import locked_json

M_FIRST = ('CHECK (step {n}): this step uses {used} for {field}. The question reads as {preferred} ({reason}). Before '
           'answering, either compare both results or explain why {used} is right.')
M_MORE = ' It also uses {used} for {field}, where the question reads as {preferred} ({reason}).'
G_TEXT = ('CHECK (step {n}): re-check that this step matches what the question asks. Before answering, either compare both '
          'results or explain why your choice is right.')
FOOTER = ('\n\nNOTES: Tool results may be followed by a CHECK note from an automatic checker that compares your steps with the '
          'question. The checker can be wrong: consider each note, then follow the question. Give one final answer, in the form '
          'the question asks for.\n')
MAX_MESSAGES = 3
MAX_FIELDS = 2


def key(v: Any) -> List[str]:
    """Delivery key: the field and, for list fields, the card item."""
    item = getattr(v, 'item', None)
    return [str(getattr(v, 'field', '') or ''), '' if item is None else str(item)]


def render(condition: str, n: int, verdicts: List[Any]) -> str:
    """G: the generic text. Any other condition: the specific text for up to MAX_FIELDS verdicts."""
    if condition == 'G': return G_TEXT.format(n=n)
    vs = verdicts[:MAX_FIELDS]
    text = M_FIRST.format(n=n, used=vs[0].used, field=vs[0].field, preferred=vs[0].preferred, reason=vs[0].reason)
    for v in vs[1:]:
        text += M_MORE.format(used=v.used, field=v.field, preferred=v.preferred, reason=v.reason)
    return text


class WarnState2:
    """{step, delivered_keys, delivered_count} in the same file as v1's state (file-locked)."""

    def __init__(self, path: Path):
        self.path = Path(path)

    @staticmethod
    def _default() -> Dict[str, Any]: return {'step': 0, 'delivered_keys': [], 'delivered_count': 0}

    def next_step(self) -> int:
        with locked_json(self.path, self._default()) as d:
            d['step'] = int(d.get('step', 0)) + 1
            d.setdefault('delivered_keys', []); d.setdefault('delivered_count', 0)
            return d['step']

    def select(self, would_warns: List[Any]) -> List[Any]:
        """The verdicts of this step that may still be delivered (new keys, cap not reached), at most MAX_FIELDS."""
        with locked_json(self.path, self._default()) as d:
            if int(d.get('delivered_count', 0)) >= MAX_MESSAGES: return []
            keys = d.get('delivered_keys', [])
            out, seen = [], []
            for v in would_warns:
                k = key(v)
                if k in keys or k in seen: continue
                seen.append(k); out.append(v)
            return out[:MAX_FIELDS]

    def mark(self, delivered: List[Any]) -> None:
        """Record one delivered message that covered `delivered`."""
        if not delivered: return
        with locked_json(self.path, self._default()) as d:
            keys = d.setdefault('delivered_keys', [])
            for v in delivered:
                if key(v) not in keys: keys.append(key(v))
            d['delivered_count'] = int(d.get('delivered_count', 0)) + 1
            d.setdefault('step', 0)


def simulate(steps: List[List[Any]]) -> List[List[Any]]:
    """Delivery over a whole run without a state file (replay): for each step's would-warns, what would be delivered."""
    keys: List[List[str]] = []; count = 0; out = []
    for ww in steps:
        chosen = []
        if count < MAX_MESSAGES:
            seen = []
            for v in ww:
                k = key(v)
                if k in keys or k in seen: continue
                seen.append(k); chosen.append(v)
            chosen = chosen[:MAX_FIELDS]
        if chosen:
            keys += [key(v) for v in chosen]; count += 1
        out.append(chosen)
    return out
