"""Checker spend ledger: a per-question budget and a job-level safety cap, file-locked (spec Sec. 5.4)."""
from __future__ import annotations
import fcntl, json, os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator


@contextmanager
def locked_json(path: Path, default: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    """Read-modify-write a JSON file under an exclusive flock; the yielded dict is written back on exit."""
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    with os.fdopen(fd, 'r+') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            f.seek(0); raw = f.read()
            try: data = json.loads(raw) if raw.strip() else dict(default)
            except ValueError: data = dict(default)
            if not isinstance(data, dict): data = dict(default)
            before = json.dumps(data, sort_keys=True)
            yield data
            if json.dumps(data, sort_keys=True) != before:
                f.seek(0); f.truncate(); f.write(json.dumps(data, indent=1, sort_keys=True) + '\n'); f.flush(); os.fsync(f.fileno())
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


class Ledger:
    def __init__(self, path: Path, per_question: float = 0.15, job_cap: float = 60.0):
        self.path, self.per_question, self.job_cap = Path(path), float(per_question), float(job_cap)

    def _default(self) -> Dict[str, Any]: return {'questions': {}, 'total': 0.0}

    def remaining(self, qkey: str) -> float:
        with locked_json(self.path, self._default()) as d:
            spent = float(d.get('questions', {}).get(qkey, 0.0)); total = float(d.get('total', 0.0))
        return max(0.0, min(self.per_question - spent, self.job_cap - total))

    def charge(self, qkey: str, usd: float) -> None:
        if not usd: return
        with locked_json(self.path, self._default()) as d:
            q = d.setdefault('questions', {})
            q[qkey] = round(float(q.get(qkey, 0.0)) + float(usd), 9)
            d['total'] = round(float(d.get('total', 0.0)) + float(usd), 9)
