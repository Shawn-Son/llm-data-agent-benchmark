"""Card -> Check -> Warn: feedback for a multi-step data agent while it works (cohort and temporal errors).

  card.py   step 1: write the intent card before the agent starts (make_card, normalize_card, render_card)
  ops.py    what a step does, read from its SQL / Python / Mongo code without running it
  check.py  steps 2 and 3: check each step against the card field it touches and word the warning
            (Monitor.observe after each tool call, Monitor.finish before the answer; replay for finished runs)
  trace.py  trajectories as steps (Claude Code and Codex events.jsonl, DAB tool-call runs)
"""
from .card import make_card, normalize_card, render_card, load_card, save_card
from .ops import Op, ops_from_sql, ops_from_python, ops_from_mongo, ops_from_code, summarize
from .check import Finding, Monitor, State, rule_findings, finish_findings, llm_findings, replay
from .trace import Step, load_steps, steps_from_digest, steps_from_events, steps_from_tool_calls, blocks_from_shell, blocks_from_tool

__all__ = ['make_card', 'normalize_card', 'render_card', 'load_card', 'save_card', 'Op', 'ops_from_sql', 'ops_from_python',
           'ops_from_mongo', 'ops_from_code', 'summarize', 'Finding', 'Monitor', 'State', 'rule_findings', 'finish_findings',
           'llm_findings', 'replay', 'Step', 'load_steps', 'steps_from_digest', 'steps_from_events', 'steps_from_tool_calls', 'blocks_from_shell', 'blocks_from_tool']
