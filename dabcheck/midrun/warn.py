"""Warning text (spec Sec. 5.3, byte-exact) and per-question delivery state.

At most one warning per (field, used) pair and at most 3 delivered per question; every would-warn is logged
by the hook whether delivered or not."""
from __future__ import annotations
from pathlib import Path
from typing import Any, Dict, List, Optional

from .ledger import locked_json

M_TEMPLATE = ('CHECK (step {n}): this step uses {used} for {field}. The question reads as {preferred} ({reason}). Before '
              'answering, either compare both results or explain why {used} is right. Your final answer must still be a '
              'single value, alone on its last line.')
G_TEMPLATE = ('CHECK (step {n}): re-check that this step matches what the question asks. Before answering, either compare '
              'both results or explain why your choice is right. Your final answer must still be a single value, alone on '
              'its last line.')
POST_RUN_PREFIX = 'A checker reviewed the steps of your previous session:'
MAX_DELIVERED = 3


def _key(v: Any) -> List[str]:
    get = v.get if isinstance(v, dict) else (lambda k: getattr(v, k, ''))
    return [str(get('field') or ''), str(get('used') or '')]


def render(condition: str, n: int, v: Any) -> str:
    """G -> the generic text; any other condition -> the specific (M) text."""
    if condition == 'G': return G_TEMPLATE.format(n=n)
    get = v.get if isinstance(v, dict) else (lambda k: getattr(v, k, ''))
    return M_TEMPLATE.format(n=n, used=get('used'), field=get('field'), preferred=get('preferred'), reason=get('reason'))


def render_post_run(would_warns: List[Dict[str, Any]]) -> Optional[str]:
    """M text for at most 3 distinct (field, used) keys of round 1's would-warns, under a one-line header."""
    seen, texts = set(), []
    for w in would_warns or []:
        k = tuple(_key(w))
        if k in seen: continue
        seen.add(k); texts.append(render('M', w.get('step', 0), w))
        if len(texts) >= MAX_DELIVERED: break
    if not texts: return None
    return POST_RUN_PREFIX + '\n\n' + '\n\n'.join(texts)


class WarnState:
    """{step, delivered_keys, delivered_count} persisted as JSON (file-locked: hooks of parallel tool calls may overlap)."""

    def __init__(self, path: Path):
        self.path = Path(path)

    @staticmethod
    def _default() -> Dict[str, Any]: return {'step': 0, 'delivered_keys': [], 'delivered_count': 0}

    def _read(self) -> Dict[str, Any]:
        with locked_json(self.path, self._default()) as d: return dict(d)

    def next_step(self) -> int:
        with locked_json(self.path, self._default()) as d:
            d['step'] = int(d.get('step', 0)) + 1
            d.setdefault('delivered_keys', []); d.setdefault('delivered_count', 0)
            return d['step']

    def should_deliver(self, v: Any) -> bool:
        d = self._read()
        return _key(v) not in d.get('delivered_keys', []) and int(d.get('delivered_count', 0)) < MAX_DELIVERED

    def mark(self, v: Any) -> None:
        with locked_json(self.path, self._default()) as d:
            keys = d.setdefault('delivered_keys', [])
            if _key(v) not in keys: keys.append(_key(v))
            d['delivered_count'] = int(d.get('delivered_count', 0)) + 1
            d.setdefault('step', 0)
