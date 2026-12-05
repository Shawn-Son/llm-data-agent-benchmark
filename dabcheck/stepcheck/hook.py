"""Claude Code hook: deliver the monitor's warnings inside the running session.

Installed for two events in the settings file the harness passes with --settings (hooks do not run under --bare):

    "hooks": {"PostToolUse": [{"matcher": "Bash|Write|Edit", "hooks": [{"type": "command", "command": "<python> <this file>", "timeout": 90}]}],
              "Stop":        [{"hooks": [{"type": "command", "command": "<python> <this file>", "timeout": 90}]}]}

The hook reads the event from stdin. After a tool call it records the step and, if the monitor has something new,
returns it as additional context next to the tool result. When the agent wants to stop it returns what is still open
once, as a reason to continue. Environment:

    DABCHECK_STATE     directory of this session's state (must be outside what the agent can read or write)
    DABCHECK_DAB_ROOT  the DataAgentBench checkout, DABCHECK_DATASET the dataset name: both needed for probes
    DABCHECK_MODE      "warn" (default) sends warnings; "silent" records them and sends nothing (the control condition)
    DABCHECK_ANSWER_FORM  "1" also checks how the final message states its answer (answer.py); off by default
    DABCHECK_PG_ENGINE    "sqlite" when the agent is given sqlite copies of the PostgreSQL databases (LIKE then ignores case)

A hook must never break the session: any error is written to <state>/hook_errors.log and the hook exits 0 in silence.
"""
from __future__ import annotations
import json, os, sys, time, traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _text(response) -> str:
    """The output the agent saw, from the tool_response of a PostToolUse event (shape differs by tool)."""
    if isinstance(response, str): return response
    if isinstance(response, dict):
        parts = [str(response.get(k)) for k in ('stdout', 'stderr', 'output', 'content') if response.get(k)]
        return '\n'.join(parts) if parts else json.dumps(response)[:20000]
    if isinstance(response, list): return '\n'.join(_text(x) for x in response)
    return '' if response is None else str(response)


def handle(event: dict, env=os.environ) -> dict:
    """The hook's reply for one event ({} = say nothing)."""
    from dabcheck.stepcheck.session import Session, render
    state = env.get('DABCHECK_STATE')
    if not state: return {}
    session = Session(state, env.get('DABCHECK_DAB_ROOT'), env.get('DABCHECK_DATASET'))
    silent = env.get('DABCHECK_MODE', 'warn') == 'silent'
    name = event.get('hook_event_name')
    if name == 'PostToolUse':
        new = session.observe(str(event.get('tool_name', '')), event.get('tool_input') or {}, _text(event.get('tool_response')))
        if not new or silent: return {}
        return {'hookSpecificOutput': {'hookEventName': 'PostToolUse', 'additionalContext': render(new)}}
    if name == 'Stop':
        if event.get('stop_hook_active'): return {}                 # already continuing because of this hook: let it stop
        new = session.finish(str(event.get('last_assistant_message') or ''), answer_form=env.get('DABCHECK_ANSWER_FORM', '') == '1')
        if not new or silent: return {}
        # the last message of the session is what gets graded: it has to be the answer again, not a reply to this note
        tail = 'Rewrite the final answer accordingly.' if all(f.kind == 'form' for f in new) else \
            ('Resolve it, or state in one line why it does not change the answer. Then write the complete final answer again, as your last message: '
             'that message is the answer, so it must stand on its own.')
        return {'decision': 'block', 'reason': render(new, at_stop=True) + '\n' + tail}
    return {}


def main() -> int:
    t0 = time.time(); state = os.environ.get('DABCHECK_STATE')
    try:
        event = json.load(sys.stdin)
        reply = handle(event)
        if reply: print(json.dumps(reply))
        if state:
            with open(Path(state) / 'hook_calls.log', 'a') as f:
                f.write(json.dumps({'event': event.get('hook_event_name'), 'tool': event.get('tool_name'), 'seconds': round(time.time() - t0, 2),
                                    'replied': bool(reply)}) + '\n')
    except Exception:
        try:
            if state:
                Path(state).mkdir(parents=True, exist_ok=True)
                with open(Path(state) / 'hook_errors.log', 'a') as f: f.write(traceback.format_exc() + '\n')
        except Exception: pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
