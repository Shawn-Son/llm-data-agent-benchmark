"""Notice text and delivery state of the data probes (spec Sec. 2.3).

A (probe, column, literal) key is delivered once; at most MAX_NOTICES notices reach the agent per question (later
findings are logged as would_notice). State `probe_state.json` in the task folder, file-locked like warn2's.
"""
from __future__ import annotations
from pathlib import Path
from typing import Any, Dict, List, Tuple

from ..midrun.ledger import locked_json

TEXT = 'DATA PROBE (step {n}): {finding}. This is evidence from the data, not an instruction; decide whether it matters for the question.'
LIMIT = 2000
MAX_NOTICES = 3


def render(n: int, f: Any, limit: int = LIMIT) -> str:
    """The notice for one finding, at most `limit` characters (the finding text is cut, the frame kept)."""
    finding = str(f.text).strip().rstrip('.')
    room = limit - len(TEXT.format(n=n, finding=''))
    if len(finding) > room: finding = finding[:max(0, room - 3)].rstrip() + '...'
    return TEXT.format(n=n, finding=finding)


class ProbeState:
    """{delivered_keys, delivered_count} (count = notices delivered)."""

    def __init__(self, path: Path):
        self.path = Path(path)

    @staticmethod
    def _default() -> Dict[str, Any]: return {'delivered_keys': [], 'delivered_count': 0}

    def take(self, findings: List[Any]) -> Tuple[List[Any], List[Any]]:
        """(findings delivered now, findings whose key was delivered before), in one locked read-modify-write so that
        hooks running at the same time cannot both pass the cap or deliver one key twice. Delivered ones are marked."""
        with locked_json(self.path, self._default()) as d:
            keys = d.setdefault('delivered_keys', [])
            left = MAX_NOTICES - int(d.get('delivered_count', 0))
            chosen, dups, seen = [], [], []
            for f in findings:
                k = f.key()
                if k in keys: dups.append(f); continue
                if k in seen: continue
                seen.append(k)
                if len(chosen) < left: chosen.append(f)
            for f in chosen: keys.append(f.key())
            d['delivered_count'] = int(d.get('delivered_count', 0)) + len(chosen)
            return chosen, dups
