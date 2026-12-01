"""Checker spend ledger: a per-question budget and a job-level safety cap, file-locked (spec Sec. 5.4)."""
from __future__ import annotations
import fcntl, json, os, sys, time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator


LOCK_TIMEOUT_S = 2.0
STALE_LOCK_S = 30.0
LOCK_FALLBACK = False      # set once a filesystem without flock forced the lock-file fallback (logged once)


@contextmanager
def _exclusive(f, path: Path) -> Iterator[None]:
    """flock on the open file; where the filesystem has no flock, an O_EXCL `<path>.lock` file with retries for up to
    LOCK_TIMEOUT_S (a lock file older than STALE_LOCK_S is taken over), then TimeoutError."""
    global LOCK_FALLBACK
    try:
        fcntl.flock(f, fcntl.LOCK_EX)
    except OSError as e:
        if not LOCK_FALLBACK:
            LOCK_FALLBACK = True
            try: sys.stderr.write(json.dumps({'event': 'lock_fallback', 'path': str(path), 'error': str(e)[:200]}) + '\n')
            except Exception: pass
        lock = Path(str(path) + '.lock')
        deadline = time.monotonic() + LOCK_TIMEOUT_S
        while True:
            try:
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)); break
            except FileExistsError:
                try:
                    if time.time() - lock.stat().st_mtime > STALE_LOCK_S: lock.unlink(); continue
                except OSError: pass
                if time.monotonic() > deadline: raise TimeoutError(f'lock {lock} held for more than {LOCK_TIMEOUT_S}s')
                time.sleep(0.02)
        try: yield
        finally:
            try: lock.unlink()
            except OSError: pass
        return
    try: yield
    finally:
        try: fcntl.flock(f, fcntl.LOCK_UN)
        except OSError: pass


@contextmanager
def locked_json(path: Path, default: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    """Read-modify-write a JSON file under an exclusive lock; the yielded dict is written back on exit."""
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    with os.fdopen(fd, 'r+') as f, _exclusive(f, path):
        f.seek(0); raw = f.read()
        try: data = json.loads(raw) if raw.strip() else dict(default)
        except ValueError: data = dict(default)
        if not isinstance(data, dict): data = dict(default)
        before = json.dumps(data, sort_keys=True)
        yield data
        if json.dumps(data, sort_keys=True) != before:
            f.seek(0); f.truncate(); f.write(json.dumps(data, indent=1, sort_keys=True) + '\n'); f.flush(); os.fsync(f.fileno())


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
