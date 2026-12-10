"""Agent trajectories as a list of steps (one per tool call), for the monitor and for offline replay.

Three formats are read:
  events.jsonl of the Claude Code harness   assistant tool_use blocks (Bash, Write, Edit) + tool_result blocks
  events.jsonl of the Codex harness         item.completed / command_execution, file_change
  a DAB tool-call run (the pilot's JSON)    {"tool_calls": [{"tool": "query_db" | "execute_python" | ..., "input": .., "output_as_seen": ..}]}
  a failure-review digest run               {"steps": [{"k": "tool", "name": "Bash", "input": "<json>", "out": ..} | {"k": "cmd", "cmd": .., "out": ..} | ..]}

A step's code is split into blocks of one language each: shell commands are searched for Python heredocs,
`python -c`, files written with `cat >`, and SQL passed to sqlite3 / duckdb / psql.
"""
from __future__ import annotations
import json, re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .ops import Op, _parse_python, ops_from_code

_HEREDOC = re.compile(r'''(?s)^(?P<head>[^\n]*?)<<-?\s*(?P<q>['"]?)(?P<tag>\w+)(?P=q)[^\n]*\n(?P<body>.*?)\n[ \t]*(?P=tag)[ \t]*$''', re.M)
_WRAPPED = re.compile(r'''(?s)^\s*(?:\S*/)?(?:bash|sh|zsh)\s+-l?c\s+(?P<q>['"])(?P<body>.*)(?P=q)\s*$''')


def _unwrap(cmd: str) -> str:
    """bash -lc "<script>" (how the Codex harness records commands) -> <script>, with the shell's escapes undone."""
    m = _WRAPPED.match(cmd)
    if not m: return cmd
    try:                                    # '...'"'"'...' and "..."'$x'"..." are one argument to the shell
        import shlex
        parts = shlex.split(cmd, posix=True)
        if len(parts) == 3 and parts[1].lstrip('-') in ('c', 'lc', 'ic'): return parts[2]
    except ValueError: pass                 # a command cut short: fall back to the outer quotes
    body = m.group('body')
    return re.sub(r'\\(["$`\\])', r'\1', body) if m.group('q') == '"' else body.replace("'\\''", "'")
_PY_C = re.compile(r'''(?s)\bpython[\d.]*\s+(?:-[A-Za-z]+\s+)*-c\s+(?P<q>['"])(?P<body>.*?)(?<!\\)(?P=q)''')
_SQL_CLI = re.compile(r'''(?is)\b(?:sqlite3|duckdb|psql|mysql)\b[^\n'"]*?(?P<q>['"])(?P<body>\s*(?:WITH|SELECT)\b.*?)(?<!\\)(?P=q)''')
_SQL_ANY = re.compile(r'(?is)\b((?:WITH\b.{0,2000}?\bSELECT|SELECT)\b.{0,4000}?\bFROM\b.*?)(?:;|"""|\'\'\'|\n\s*\n|$)')


def blocks_from_shell(cmd: str) -> List[Tuple[str, str]]:
    """(language, code) blocks inside a shell command line."""
    out: List[Tuple[str, str]] = []
    cmd = _unwrap(cmd)
    rest = cmd
    for m in _HEREDOC.finditer(cmd):
        head, body = m.group('head').lower(), m.group('body')
        if 'python' in head or re.search(r'\.py\b', head): lang = 'python'
        elif re.search(r'\b(sqlite3|duckdb|psql|mysql)\b|\.sql\b', head): lang = 'sql'
        elif re.search(r'\b(mongosh|mongo|node|bash|sh)\b', head): lang = ''
        else: lang = 'python' if _parse_python(body) is not None else ('sql' if _SQL_ANY.search(body) else '')
        if lang: out.append((lang, body))
        rest = rest.replace(m.group(0), ' ')
    for m in _PY_C.finditer(rest):
        body = m.group('body')
        if m.group('q') == '"': body = body.replace('\\"', '"').replace('\\$', '$').replace('\\\\', '\\')
        out.append(('python', body))
    for m in _SQL_CLI.finditer(rest):
        out.append(('sql', m.group('body').replace('\\"', '"')))
    return out


def blocks_from_tool(tool: str, inp: Dict[str, Any]) -> List[Tuple[str, str]]:
    inp = inp if isinstance(inp, dict) else {}
    if tool == 'query_db':                                   # DAB tools
        q = str(inp.get('query', '')).strip()
        return [('mongo' if q.startswith('{') else 'sql', q)] if q else []
    if tool == 'execute_python': return [('python', str(inp.get('code', '')))]
    if tool in ('Bash', 'shell', 'command_execution'): return blocks_from_shell(str(inp.get('command', '')))
    if tool in ('Write', 'Edit'):                            # Claude Code file tools
        path = str(inp.get('file_path', '')).lower()
        text = inp.get('content') if tool == 'Write' else inp.get('new_string')
        if not isinstance(text, str) or not text.strip(): return []
        if path.endswith('.py'): return [('python', text)]
        if path.endswith('.sql'): return [('sql', text)]
    return []


@dataclass
class Step:
    index: int
    tool: str
    blocks: List[Tuple[str, str]] = field(default_factory=list)
    output: str = ''
    final: bool = False          # the step that delivers the answer
    turn: int = 0                # the model turn the call belongs to, when the trajectory records it (several calls can share a turn)
    db: str = ''                 # the logical database a query step names, when the tool says so
    result_key: str = ''         # the name later steps use to read this step's result, when the harness stores results
    _ops: Optional[List[Op]] = None

    def ops(self) -> List[Op]:
        if self._ops is None: self._ops = [op for lang, code in self.blocks for op in ops_from_code(lang, code)]
        return self._ops

    def code(self) -> str:
        return '\n\n'.join(f'[{lang}]\n{code}' for lang, code in self.blocks)


def steps_from_tool_calls(calls: List[Dict[str, Any]]) -> List[Step]:
    """A DAB tool-call run (the pilot format)."""
    out = []
    for i, t in enumerate(calls or [], 1):
        tool = str(t.get('tool', ''))
        inp = t.get('input') or {}
        out.append(Step(i, tool, blocks_from_tool(tool, inp), str(t.get('output_as_seen', '') or ''), final=tool == 'return_answer',
                        turn=int(t.get('step') or i), db=str(inp.get('db_name', '') if isinstance(inp, dict) else ''),
                        result_key=('var_' + str(t['tool_call_id'])) if t.get('tool_call_id') else ''))
    return out


def _result_text(content: Any) -> str:
    if isinstance(content, str): return content
    if isinstance(content, list): return '\n'.join(str(b.get('text', '')) for b in content if isinstance(b, dict))
    return ''


def steps_from_events(path) -> List[Step]:
    """events.jsonl of the Claude Code or the Codex harness."""
    steps: List[Step] = []; by_id: Dict[str, Step] = {}
    for line in Path(path).read_text(errors='replace').splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        if not isinstance(e, dict): continue
        item = e.get('item') or {}
        if e.get('type') == 'item.completed' and isinstance(item, dict):                       # Codex
            if item.get('type') == 'command_execution':
                steps.append(Step(len(steps) + 1, 'command_execution', blocks_from_shell(str(item.get('command', ''))),
                                  str(item.get('aggregated_output', '') or '')))
            elif item.get('type') == 'file_change':
                blocks = []
                for ch in item.get('changes') or []:
                    added = '\n'.join(l[1:] for l in str(ch.get('diff', '')).splitlines() if l.startswith('+') and not l.startswith('+++'))
                    if str(ch.get('path', '')).endswith('.py') and added.strip(): blocks.append(('python', added))
                steps.append(Step(len(steps) + 1, 'file_change', blocks))
            continue
        m = e.get('message')
        for b in (m.get('content') if isinstance(m, dict) else None) or []:                    # Claude Code
            if not isinstance(b, dict): continue
            if b.get('type') == 'tool_use':
                s = Step(len(steps) + 1, str(b.get('name', '')), blocks_from_tool(str(b.get('name', '')), b.get('input') or {}))
                steps.append(s); by_id[str(b.get('id', ''))] = s
            elif b.get('type') == 'tool_result' and str(b.get('tool_use_id', '')) in by_id:
                by_id[str(b['tool_use_id'])].output = _result_text(b.get('content'))
    return steps


def steps_from_digest(run: Dict[str, Any]) -> List[Step]:
    """One run of a failure-review digest (`export_digest.py`): Claude Code tool calls and Codex commands in order, with
    long inputs and outputs cut. `turn` is the position in the digest's step list, which the review's step numbers use."""
    out: List[Step] = []
    for pos, s in enumerate(run.get('steps') or []):
        k = s.get('k')
        if k == 'tool':
            raw = s.get('input')
            try: inp = json.loads(raw) if isinstance(raw, str) else (raw or {})
            except ValueError:                                  # an input cut at the digest's length limit: keep what is there
                m = re.search(r'"command":\s*"(.*)', raw or '', re.S)
                inp = {'command': m.group(1).encode().decode('unicode_escape', errors='replace')} if m else {}
            name = str(s.get('name', ''))
            out.append(Step(len(out) + 1, name, blocks_from_tool(name, inp if isinstance(inp, dict) else {}), str(s.get('out', '') or ''), turn=pos))
        elif k == 'cmd':
            out.append(Step(len(out) + 1, 'command_execution', blocks_from_shell(str(s.get('cmd', ''))), str(s.get('out', '') or ''), turn=pos))
    return out


def load_steps(path) -> List[Step]:
    p = Path(path)
    if p.suffix == '.json':
        d = json.loads(p.read_text())
        return steps_from_tool_calls(d.get('tool_calls') if isinstance(d, dict) else d)
    return steps_from_events(p)
