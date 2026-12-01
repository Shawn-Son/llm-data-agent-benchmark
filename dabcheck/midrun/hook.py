"""PostToolUse hook: check the step that just ran against the card and, in conditions M and G, warn (spec Sec. 5.4).

    <venv>/bin/python -I <PROJECT>/dabcheck/midrun/hook.py --folder F --condition B|M|G|P|S --model M [--noop]

Contract: the process always exits 0 (exit 2 would feed stderr to the model). On any failure it prints nothing to
stdout and logs the error to F/midrun_checks.jsonl when it can. Output, when there is any, is one JSON object:
{"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}.
`--round N` (default 1; env MIDRUN_ROUND is read only as a fallback). Env DABCHECK_MIDRUN_FAKE_LLM=1 uses a MockLLM that answers 'unclear' (tests).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import json, os, time   # noqa: E402

CONDITIONS = ('B', 'M', 'G', 'P', 'S')
DELIVER = ('M', 'G')
RECORDED = ('Write', 'Edit', 'MultiEdit', 'NotebookEdit')
CONTEXT_LIMIT = 9500
LLM_TIMEOUT_S = 15.0       # per API request; with check_ops' 40 s deadline the hook ends well inside its 60 s timeout
LLM_MAX_RETRIES = 1


class _ArgError(Exception):
    pass


def _parse(argv):
    import argparse

    class P(argparse.ArgumentParser):
        def error(self, message): raise _ArgError(message)

        def exit(self, status=0, message=None): raise _ArgError(message or 'exit')

    p = P(add_help=False)
    p.add_argument('--folder', required=True)
    p.add_argument('--condition', required=True, choices=CONDITIONS)
    p.add_argument('--model', required=True)
    p.add_argument('--noop', action='store_true')
    p.add_argument('--round', type=int, default=None)
    return p.parse_args(argv)


def _append(folder: Path, rows) -> None:
    with open(folder / 'midrun_checks.jsonl', 'a') as f:
        for r in rows: f.write(json.dumps(r, ensure_ascii=False, default=str) + '\n')


def _llm(model: str, budget: float):
    if os.environ.get('DABCHECK_MIDRUN_FAKE_LLM') == '1':
        from dabcheck.llm import MockLLM
        return MockLLM(handler=lambda u, s, t: json.dumps({'verdict': 'unclear', 'used': '', 'preferred': '', 'reason': 'fake'}))
    import anthropic
    from dabcheck.llm import LLM
    llm = LLM(model=model, cheap_model=model, allowed_models={model}, cache=False, budget_usd=budget, max_retries=LLM_MAX_RETRIES)
    # dabcheck.llm.LLM has no timeout parameter: replace its client with a short-timeout one
    llm._client = anthropic.Anthropic(api_key=llm.api_key, max_retries=LLM_MAX_RETRIES, timeout=LLM_TIMEOUT_S)
    return llm


def _load_card(folder: Path):
    try:
        card = json.loads((folder / 'card.json').read_text())
    except Exception:
        return None
    if not isinstance(card, dict) or card.get('status') != 'ok': return None
    return card


def _run(argv, stdin):
    """Returns the text to print (or None). Raises on any failure; the caller swallows it."""
    args = _parse(argv)
    folder = Path(args.folder)
    if not folder.is_dir(): raise FileNotFoundError(f'folder {folder} does not exist')
    from dabcheck.midrun.warn import WarnState, render
    state = WarnState(folder / 'midrun_state.json')
    raw = stdin.read()
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    step = state.next_step()
    if not isinstance(data, dict):
        _append(folder, [{'step': step, 'condition': args.condition, 'error': 'bad_input', 'ts': time.time()}]); return None
    tool_use_id, tool_name = data.get('tool_use_id'), data.get('tool_name')
    if args.noop:
        _append(folder, [{'step': step, 'tool_use_id': tool_use_id, 'tool_name': tool_name, 'noop': True}]); return None
    rnd = args.round
    if rnd is None:
        try: rnd = int(os.environ.get('MIDRUN_ROUND', '1'))
        except ValueError: rnd = 1
    base = {'step': step, 'tool_use_id': tool_use_id, 'tool_name': tool_name, 'condition': args.condition}
    tail = {'round': rnd, 'ts': time.time()}

    def unchecked(why, **extra):
        _append(folder, [{**base, 'unchecked': why, **extra, 'would_warn': False, 'delivered': False, **tail}])
        return None

    if not isinstance(tool_name, str): return unchecked('bad_input')
    if 'tool_response' not in data: return unchecked('no_tool_response')
    card = _load_card(folder)
    if card is None: return unchecked('card_empty')
    from dabcheck.midrun.steps import step_text, extract_ops
    text = step_text(data, folder / 'work')
    if text is None:
        if tool_name in RECORDED:
            path = (data.get('tool_input') or {}).get('file_path') if isinstance(data.get('tool_input'), dict) else None
            return unchecked('recorded', file_path=path)
        return unchecked('not_checked_tool')
    ops = extract_ops(text)
    if not ops: return unchecked('no_ops')

    from dataclasses import asdict
    from dabcheck.midrun.check import check_ops
    from dabcheck.midrun.ledger import Ledger
    ledger = Ledger(folder.parents[2] / 'midrun-ledger.json')
    qkey = folder.parent.name + '/' + folder.name
    remaining = ledger.remaining(qkey)
    llm, llm_error = None, None
    if remaining > 0:
        try: llm = _llm(args.model, remaining)
        except Exception as e: llm_error = f'{type(e).__name__}: {str(e)[:200]}'
    from dabcheck.midrun import ledger as ledger_mod
    texts = []

    def on_verdict(op, v):
        # charged and logged as each verdict is produced: a kill at the hook timeout loses at most one row
        if v.cost_usd: ledger.charge(qkey, v.cost_usd)
        if llm_error and v.error == 'no_llm': v.error = llm_error
        would = v.verdict == 'mismatch' and not v.error
        delivered = False
        if would and args.condition in DELIVER and state.should_deliver(v):
            text_v = render(args.condition, step, v)
            if sum(len(t) + 2 for t in texts) + len(text_v) <= CONTEXT_LIMIT:
                state.mark(v); texts.append(text_v); delivered = True
        row = {**base, 'op': asdict(op), **asdict(v), 'would_warn': would, 'delivered': delivered, 'round': rnd, 'ts': time.time()}
        if ledger_mod.LOCK_FALLBACK: row['lock_fallback'] = True
        _append(folder, [row])

    check_ops(card, ops, llm, budget_exhausted=remaining <= 0, on_verdict=on_verdict)
    if not texts: return None
    return json.dumps({'hookSpecificOutput': {'hookEventName': 'PostToolUse', 'additionalContext': '\n\n'.join(texts)}})


def main(argv, stdin, stdout) -> int:
    """Always returns 0; prints nothing unless a warning is delivered."""
    out = None
    try:
        out = _run(argv, stdin)
    except BaseException as e:   # SystemExit and KeyboardInterrupt included: the hook never fails the tool call
        out = None
        try:
            folder = None
            if '--folder' in argv and argv.index('--folder') + 1 < len(argv): folder = Path(argv[argv.index('--folder') + 1])
            if folder is not None and folder.is_dir():
                _append(folder, [{'error': f'hook: {type(e).__name__}: {str(e)[:300]}', 'ts': time.time()}])
        except BaseException:
            pass
    if out:
        try:
            stdout.write(out + '\n'); stdout.flush()
        except BaseException:
            pass
    return 0


if __name__ == '__main__':
    try:
        main(sys.argv[1:], sys.stdin, sys.stdout)
    except BaseException:
        pass
    os._exit(0)
