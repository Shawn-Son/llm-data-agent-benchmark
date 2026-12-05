"""Phase E: is the hooked harness (A1) equivalent to `--bare`? (spec Sec. 4, Sec. 8)

Input: per variant ('bare' is the reference; 'simple' = A1 with CLAUDE_CODE_SIMPLE=1; 'plain' = A1 without),
one run folder per question (same question order in every variant). Each folder holds the proxy log
`requests.jsonl`, the Claude Code `events.jsonl`, the client home `client/` and, for hooked variants,
`midrun_checks.jsonl`.

Checks against the reference, per question:
- system prompt and tool schemas of the first main-loop request are equal (after path normalisation);
- every main-loop request that follows a tool call adds only the assistant turn and a user turn made of
  tool_result blocks; extra blocks are listed (a variant fails on extra blocks the reference does not have);
- the `system/init` event fields are equal (session-specific fields excluded);
- the client-home file lists are equal (ids and paths normalised);
- hooked variants: the hook logged every tool call; API errors are not above the reference.
"""
from __future__ import annotations
import json, re
from pathlib import Path
from typing import Dict, List, Sequence, Union

VARIANTS = ('bare', 'simple', 'plain', 'sp')
INIT_IGNORED = {'session_id', 'uuid', 'cwd', 'timestamp'}
_ID = [(re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'), '<UUID>'),
       (re.compile(r'cc-[0-9a-f]{10}'), 'cc-<H>'), (re.compile(r'(?<![0-9a-zA-Z])[0-9a-f]{12,}(?![0-9a-zA-Z])'), '<HEX>'),
       (re.compile(r'\d{6,}'), '<N>')]


def _lines(p: Path) -> List[dict]:
    out = []
    if not Path(p).exists(): return out
    for line in Path(p).read_text(errors='replace').splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        if isinstance(e, dict): out.append(e)
    return out


def normaliser(folder: Path, variants: Sequence[str] = VARIANTS):
    """Replace the run's own paths and the variant names in paths, then volatile ids."""
    folder = Path(folder)
    own = sorted({str(folder), str(folder.resolve())}, key=len, reverse=True)
    vre = re.compile(r'(?<=[/\-_])(' + '|'.join(map(re.escape, variants)) + r')(?=[/\-_]|$)')

    def norm(s: str) -> str:
        for o in own: s = s.replace(o, '<RUN>')
        s = vre.sub('<V>', s)
        for rx, rep in _ID: s = rx.sub(rep, s)
        return s
    return norm


def main_requests(folder: Path) -> List[dict]:
    """Main-loop Messages requests: POST .../v1/messages with a non-empty tool list."""
    return [e['body'] for e in _lines(Path(folder) / 'requests.jsonl')
            if e.get('method', 'POST') == 'POST' and '/v1/messages' in str(e.get('path', '')).split('?')[0]
            and '/count_tokens' not in str(e.get('path', '')) and isinstance(e.get('body'), dict) and e['body'].get('tools')]


def _strip_cache(x):
    if isinstance(x, dict): return {k: _strip_cache(v) for k, v in x.items() if k != 'cache_control'}
    if isinstance(x, list): return [_strip_cache(v) for v in x]
    return x


def _blocks(msg: dict) -> List[dict]:
    c = msg.get('content')
    return [{'type': 'text', 'text': c}] if isinstance(c, str) else [b for b in c or [] if isinstance(b, dict)]


def added_blocks(reqs: List[dict], norm=lambda s: s) -> Dict[str, object]:
    """For consecutive main-loop requests, the blocks added beyond (assistant turn, tool_result user turn)."""
    transitions = 0; extras = []
    for i in range(1, len(reqs)):
        a, b = _strip_cache(reqs[i - 1].get('messages') or []), _strip_cache(reqs[i].get('messages') or [])
        if not b or b[-1].get('role') != 'user' or not any(x.get('type') == 'tool_result' for x in _blocks(b[-1])): continue
        transitions += 1
        if len(b) != len(a) + 2 or b[:len(a)] != a:
            extras.append({'request': i, 'kind': 'history_changed', 'detail': '', 'info': f'{len(a)} -> {len(b)} messages'}); continue
        if b[-2].get('role') != 'assistant': extras.append({'request': i, 'kind': 'no_assistant_turn', 'detail': b[-2].get('role')})
        for x in _blocks(b[-1]):
            if x.get('type') != 'tool_result':
                extras.append({'request': i, 'kind': 'extra_block', 'detail': x.get('type') + ':' + norm(str(x.get('text', '')))[:120]})
    return {'transitions': transitions, 'extras': extras}


def init_event(folder: Path) -> dict:
    for e in _lines(Path(folder) / 'events.jsonl'):
        if e.get('type') == 'system' and e.get('subtype') == 'init': return {k: v for k, v in e.items() if k not in INIT_IGNORED}
    return {}


def client_files(folder: Path, norm) -> List[str]:
    home = Path(folder) / 'client'
    if not home.is_dir(): return []
    return sorted({norm(str(p.relative_to(home))) for p in home.rglob('*') if p.is_file() or p.is_symlink()})


def tool_use_ids(folder: Path, events: str = 'events.jsonl') -> List[str]:
    ids = []
    for e in _lines(Path(folder) / events):
        m = e.get('message') if e.get('type') == 'assistant' else None
        for b in (m.get('content') if isinstance(m, dict) else None) or []:
            if isinstance(b, dict) and b.get('type') == 'tool_use' and b.get('id') not in ids: ids.append(b.get('id'))
    return ids


def hook_events(folder: Path) -> List[str]:
    """Distinct hook descriptors from --include-hook-events system events (to see that only our hook runs)."""
    out = set()
    for e in _lines(Path(folder) / 'events.jsonl'):
        if e.get('type') == 'system' and 'hook' in str(e.get('subtype', '')):
            out.add(str(e.get('hook_name') or e.get('hook_event_name') or e.get('hook_event') or e.get('subtype')))
    return sorted(out)


def api_errors(folder: Path) -> int:
    n = 0
    for e in _lines(Path(folder) / 'events.jsonl'):
        if e.get('type') == 'error' or (e.get('type') == 'result' and e.get('is_error') and e.get('subtype') == 'success'): n += 1
        if e.get('type') == 'system' and e.get('subtype') == 'api_error': n += 1
    for e in _lines(Path(folder) / 'requests.jsonl'):
        if isinstance(e.get('status'), int) and e['status'] >= 400: n += 1
    return n


def _norm_json(x, norm) -> str:
    return norm(json.dumps(_strip_cache(x), sort_keys=True, ensure_ascii=False))


def compare_pair(ref: Path, var: Path, hooked: bool, variants: Sequence[str] = VARIANTS) -> dict:
    nr, nv = normaliser(ref, variants), normaliser(var, variants)
    rr, rv = main_requests(ref), main_requests(var)
    out = {'reference': str(ref), 'folder': str(var), 'main_requests': [len(rr), len(rv)]}
    if rr and rv:
        out['system_equal'] = _norm_json(rr[0].get('system'), nr) == _norm_json(rv[0].get('system'), nv)
        out['tools_equal'] = _norm_json(rr[0].get('tools'), nr) == _norm_json(rv[0].get('tools'), nv)
        out['model_equal'] = rr[0].get('model') == rv[0].get('model')
    else:
        out.update(system_equal=False, tools_equal=False, model_equal=False, error='no main-loop request logged')
    ar, av = added_blocks(rr, nr), added_blocks(rv, nv)
    ref_kinds = {(x['kind'], x['detail']) for x in ar['extras']}
    out['added'] = {'reference': ar, 'variant': av}
    out['added_ok'] = all((x['kind'], x['detail']) in ref_kinds for x in av['extras'])
    ir, iv = init_event(ref), init_event(var)
    diff = sorted(k for k in set(ir) | set(iv) if _norm_json(ir.get(k), nr) != _norm_json(iv.get(k), nv))
    # skills / slash command registries are client-side menus, never sent to the model (request-level checks cover context)
    CLIENT_ONLY = {'skills', 'slash_commands', 'terminal_slash_commands'}
    out['init_diff'] = diff; out['init_equal'] = bool(ir) and bool(iv) and not (set(diff) - CLIENT_ONLY)
    fr, fv = client_files(ref, nr), client_files(var, nv)
    out['client_only_reference'] = sorted(set(fr) - set(fv)); out['client_only_variant'] = sorted(set(fv) - set(fr))
    out['client_equal'] = not out['client_only_reference'] and not out['client_only_variant']
    out['plugin_stores_variant'] = [f for f in fv if 'plugins' in f and 'store' in f]
    out['api_errors'] = [api_errors(ref), api_errors(var)]
    out['api_errors_ok'] = out['api_errors'][1] <= out['api_errors'][0]
    out['hook_events'] = hook_events(var)
    if hooked:
        tools = tool_use_ids(var)
        logged = {e.get('tool_use_id') for e in _lines(Path(var) / 'midrun_checks.jsonl') if str(e.get('round', 1)) == '1'}
        out['hook_missed'] = [t for t in tools if t not in logged]
        out['hook_fired_every_call'] = bool(tools) and not out['hook_missed']
    else: out['hook_fired_every_call'] = None
    keys = ['system_equal', 'tools_equal', 'model_equal', 'added_ok', 'init_equal', 'client_equal', 'api_errors_ok']
    out['pass'] = all(out[k] for k in keys) and (out['hook_fired_every_call'] is not False) and not out['plugin_stores_variant']
    return out


def compare(dirs: Dict[str, Union[Path, Sequence[Path]]], reference: str = 'bare') -> dict:
    """dirs: {variant: folder or [folder per question]}; returns per-variant results and the chosen variant."""
    as_list = {v: [Path(d)] if isinstance(d, (str, Path)) else [Path(x) for x in d] for v, d in dirs.items()}
    ref = as_list[reference]; variants = tuple(as_list)
    res = {}
    for v, folders in as_list.items():
        if v == reference: continue
        assert len(folders) == len(ref), f'{v}: {len(folders)} folders vs {len(ref)} in {reference}'
        qs = [compare_pair(r, f, hooked=True, variants=variants) for r, f in zip(ref, folders)]
        res[v] = {'pass': all(q['pass'] for q in qs), 'questions': qs}
    chosen = next((v for v in ('simple', 'sp', 'plain') if res.get(v, {}).get('pass')), None)
    return {'reference': reference, 'variants': res, 'variant': chosen,
            'verdict': {'simple': 'A1(b)', 'sp': 'A1(sp): minimal-mode prompt and tools pinned', 'plain': 'A1(c)',
                        None: 'no A1 variant passed: decide A2 (variant "a2") with the diff recorded'}[chosen]}
