"""Run an untrusted reader program (written by the LLM) on a list of values, isolated from this process.

Layers (the reader's output ends up in a table the agent reads, so a reader must not be able to read secrets,
reach the network or touch files):
  * a separate process: `python -I -S` (no user site, no PYTHONPATH, no cwd on sys.path), in a fresh temp dir,
    with a minimal environment (no proxy variables, no key-file paths, HOME = the temp dir);
  * no network namespace when `unshare -rn` works unprivileged (Linux), recorded as isolation()['netns'];
  * resource limits: CPU seconds, address space (Linux), no file writes (RLIMIT_FSIZE 0), few file descriptors;
  * inside the process an audit hook installed before the reader is compiled: no file opens, no os/socket/subprocess/
    ctypes/... events, and no import of a module outside a stdlib allowlist;
  * values in on stdin, results out on stdout (no files are opened after the hook is installed);
  * a wall-clock timeout that kills the whole process group; a per-value timer inside the process.
"""
from __future__ import annotations
import json, os, signal, subprocess, sys, tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

CHUNK = 5000
PER_VALUE_S = 2.0
MEM_BYTES = 2 * 1024 ** 3

RUNNER = r'''
import sys, json, signal, io
import re, math, datetime, decimal, fractions, string, unicodedata, calendar, time, collections, itertools, functools
import statistics, html, textwrap, operator, copy, enum, dataclasses, typing, numbers, locale, heapq, bisect
datetime.datetime.strptime("2020-01-02", "%Y-%m-%d"); time.strptime("2020", "%Y")       # loads _strptime now
src = open(sys.argv[1], encoding="utf-8").read()
per_value = float(sys.argv[2])
payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
out = sys.stdout.buffer
sys.stdout = io.StringIO(); sys.stderr = io.StringIO()
ALLOWED = set(sys.modules) | {"_strptime", "_decimal", "_pydecimal", "_datetime", "_json", "_heapq", "_bisect",
                              "_statistics", "_random", "random", "difflib", "zoneinfo", "_zoneinfo"}
DENY = ("open", "os.", "socket.", "subprocess.", "ctypes.", "shutil.", "pty.", "glob.", "tempfile.", "urllib.",
        "http.", "ftplib.", "smtplib.", "sqlite3.", "webbrowser.", "mmap.", "fcntl.", "resource.", "gc.", "code.",
        "cpython.run_", "marshal.", "pickle.", "syslog.", "sys.addaudithook", "sys.setprofile", "sys.settrace",
        "sys.monitoring", "_posixsubprocess", "winreg.", "msvcrt.", "builtins.input", "imaplib.", "poplib.",
        "nntplib.", "telnetlib.", "ensurepip.", "shelve.", "dbm.", "socketserver.", "ssl.")
def _hook(ev, args):
    if ev == "import":
        if str(args[0]).split(".")[0] not in ALLOWED: raise PermissionError("import " + str(args[0]))
    elif ev.startswith(DENY): raise PermissionError(ev)
class _Slow(Exception): pass
def _alarm(*a): raise _Slow()
signal.signal(signal.SIGALRM, _alarm)
sys.addaudithook(_hook)
results = []
try:
    ns = {"__name__": "reader", "__builtins__": __builtins__}
    exec(compile(src, "reader.py", "exec"), ns)
    read = ns["read"]
except BaseException as e:
    read = None
def _ok(r):
    if not isinstance(r, dict) or len(r) > 50: return None
    clean = {}
    for k, v in r.items():
        if not isinstance(k, str): return None
        if v is not None and not isinstance(v, (str, int, float, bool)): v = str(v)
        if isinstance(v, str) and len(v) > 2000: v = v[:2000]
        if isinstance(v, float) and not math.isfinite(v): v = None
        clean[k] = v
    return clean
for v in payload:
    if read is None: results.append(None); continue
    try:
        signal.setitimer(signal.ITIMER_REAL, per_value)
        try: r = read(v)
        finally: signal.setitimer(signal.ITIMER_REAL, 0)
        results.append(_ok(r))
    except BaseException:
        results.append(None)
out.write(b"\n@@DER-RESULTS@@\n" + json.dumps(results).encode("utf-8"))
out.flush()
'''


@lru_cache(maxsize=1)
def _netns_prefix() -> tuple:
    """('unshare', '-rn') when an unprivileged network namespace works here, else ()."""
    if not sys.platform.startswith('linux'): return ()
    try:
        r = subprocess.run(['unshare', '-rn', sys.executable, '-I', '-S', '-c', 'pass'], capture_output=True, timeout=20,
                           env={'PATH': '/usr/bin:/bin'}, preexec_fn=_limits(10))   # with the same limits as a real run
        return ('unshare', '-rn') if r.returncode == 0 else ()
    except Exception:
        return ()


def isolation() -> Dict[str, Any]:
    return {'netns': bool(_netns_prefix()), 'audit_hook': True, 'python_flags': '-I -S', 'clean_env': True,
            'rlimits': ['CPU', 'AS (linux)', 'FSIZE=0', 'NOFILE=32'], 'process_group_kill': True}


def _limits(cpu_s: int):
    def apply():
        import resource
        for res, val in ((resource.RLIMIT_CPU, cpu_s), (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_NOFILE, 32),
                         (getattr(resource, 'RLIMIT_AS', None), MEM_BYTES), (resource.RLIMIT_CORE, 0)):
            if res is None: continue
            if res == getattr(resource, 'RLIMIT_AS', None) and not sys.platform.startswith('linux'): continue
            try: resource.setrlimit(res, (val, val))
            except (ValueError, OSError): pass
    return apply


def _run_chunk(src_path: Path, cwd: Path, values: List[str], timeout_s: float) -> List[Optional[dict]]:
    argv = list(_netns_prefix()) + [sys.executable, '-I', '-S', str(cwd / 'runner.py'), str(src_path),
                                     str(min(PER_VALUE_S, timeout_s))]
    env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8', 'HOME': str(cwd), 'TMPDIR': str(cwd)}
    p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=cwd, env=env,
                         start_new_session=True, preexec_fn=_limits(int(timeout_s) + 5), close_fds=True)
    try:
        out, _ = p.communicate(json.dumps(values).encode('utf-8'), timeout=timeout_s)
    except subprocess.TimeoutExpired:
        try: os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError: pass
        p.communicate()
        return [None] * len(values)
    finally:
        if p.poll() is None:
            try: os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError: pass
    marker = b'\n@@DER-RESULTS@@\n'
    if marker not in out: return [None] * len(values)
    try: res = json.loads(out.rsplit(marker, 1)[1].decode('utf-8'))
    except ValueError: return [None] * len(values)
    if not isinstance(res, list) or len(res) != len(values): return [None] * len(values)
    return [r if isinstance(r, dict) else None for r in res]


def run_reader(source: str, values: List[str], timeout_s: float = 120, chunk: int = CHUNK) -> List[Optional[dict]]:
    """read(value) for every value in an isolated subprocess (see the module docstring); None where the reader raised,
    returned a non-dict, ran over the per-value timer, or where its chunk ran over `timeout_s` (the whole chunk)."""
    out: List[Optional[dict]] = []
    with tempfile.TemporaryDirectory(prefix='der-reader-') as td:
        cwd = Path(td)
        (cwd / 'runner.py').write_text(RUNNER)
        src = cwd / 'reader.py'; src.write_text(source)
        for i in range(0, len(values), chunk):
            out += _run_chunk(src, cwd, [str(v) for v in values[i:i + chunk]], timeout_s)
    return out
