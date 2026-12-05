"""One agent session watched across separate hook calls.

Claude Code runs a hook as a new process after every tool call, so nothing lives in memory between steps. A session
directory keeps what is needed to rebuild the monitor each time: the card, the steps seen so far, the warnings already
sent, and the probe results already computed. Each call replays the recorded steps through a fresh `Monitor` (probes
come from the cache, so a replay costs little) and returns only what the newest step adds.

    session = Session(state_dir, dab_root, dataset)
    new = session.observe('Bash', {'command': '...'}, 'output text')     # warnings to send now
    last = session.finish()                                              # when the agent is about to stop
"""
from __future__ import annotations
import json, time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .card import normalize_card
from .check import Finding, Monitor
from .trace import Step, blocks_from_tool


def proposer_from_env():
    """The key-rewrite proposer when DABCHECK_PROPOSE=1 (model DABCHECK_PROPOSER_MODEL, at most DABCHECK_PROPOSE_BUDGET
    USD and DABCHECK_PROPOSE_SECONDS per hook call); None otherwise, or when no API key is configured."""
    import os
    if os.environ.get('DABCHECK_PROPOSE') != '1': return None
    from ..llm import LLM
    from ..propose import PROPOSER_MODEL, propose_join
    model = os.environ.get('DABCHECK_PROPOSER_MODEL', PROPOSER_MODEL)
    try: llm = LLM(model=model, cheap_model=model, budget_usd=float(os.environ.get('DABCHECK_PROPOSE_BUDGET', '0.5')))
    except RuntimeError: return None
    seconds = float(os.environ.get('DABCHECK_PROPOSE_SECONDS', '60'))
    return lambda p: propose_join(llm, p, model=model, deadline=time.time() + seconds)


class Session:
    def __init__(self, state_dir, dab_root=None, dataset: Optional[str] = None, *, probes: bool = True):
        self.dir = Path(state_dir); self.dir.mkdir(parents=True, exist_ok=True)
        self.dab_root, self.dataset, self.use_probes = dab_root, dataset, probes
        self.steps_file, self.sent_file, self.log_file = self.dir / 'steps.jsonl', self.dir / 'sent.json', self.dir / 'log.jsonl'
        self.cache_file = self.dir / 'probes.pkl'

    # ---- state on disk
    def card(self) -> Dict[str, Any]:
        try: return normalize_card(json.loads((self.dir / 'card.json').read_text()))
        except (OSError, ValueError): return normalize_card({})

    def steps(self) -> List[Dict[str, Any]]:
        if not self.steps_file.exists(): return []
        out = []
        for line in self.steps_file.read_text().splitlines():
            try: out.append(json.loads(line))
            except ValueError: continue
        return out

    def sent(self) -> List[str]:
        try: return list(json.loads(self.sent_file.read_text()))
        except (OSError, ValueError): return []

    def _engine(self):
        if not self.use_probes or not self.dab_root or not self.dataset: return None
        from ..dabdata import DABDataset
        from .probe import ProbeEngine
        engine = ProbeEngine(DABDataset(self.dab_root, self.dataset))
        engine.load(self.cache_file)
        engine.proposer = proposer_from_env()
        return engine

    def _monitor(self, steps: List[Dict[str, Any]]):
        engine = self._engine()
        import os
        mute = tuple(k for k in os.environ.get('DABCHECK_MUTE', '').split(',') if k)       # kinds of warning not sent in this run
        defer = os.environ.get('DABCHECK_DEFER_FORKS') == '1'                              # forks checked against the answer (M2)
        mon = Monitor(self.card(), probes=engine, fork_notices=not defer, mute=mute, defer_forks=defer)
        last: List[Finding] = []
        for i, s in enumerate(steps, 1):
            last = mon.observe(Step(i, s['tool'], blocks_from_tool(s['tool'], s.get('input') or {}), s.get('output') or ''))
        return mon, engine, last

    def _record(self, findings: List[Finding], when: str) -> List[Finding]:
        already = set(self.sent())
        new = [f for f in findings if f.key not in already]
        if new:
            self.sent_file.write_text(json.dumps(sorted(already | {f.key for f in new})))
            with self.log_file.open('a') as f:
                for x in new: f.write(json.dumps(dict(x.as_dict(), when=when, time=round(time.time(), 1))) + '\n')
        return new

    # ---- the two moments
    def observe(self, tool: str, tool_input: Dict[str, Any], output: str) -> List[Finding]:
        """Record one tool call and return the warnings it adds."""
        with self.steps_file.open('a') as f:
            f.write(json.dumps({'tool': tool, 'input': tool_input, 'output': (output or '')[:20000]}) + '\n')
        mon, engine, last = self._monitor(self.steps())
        if engine is not None: engine.save(self.cache_file)
        return self._record(last, 'step')

    def finish(self, answer: str = '', answer_form: bool = False) -> List[Finding]:
        """What is still open when the agent wants to stop (each reminder is sent once). With `answer_form`, also how
        the final message states its answer (answer.py)."""
        steps = self.steps()
        mon, engine, _ = self._monitor(steps)
        found = mon.finish(len(steps) + 1, answer=answer)
        if answer_form and answer:
            from .answer import answer_form_findings
            found = found + answer_form_findings(answer)
        return self._record(found, 'stop')


def render(findings: List[Finding], at_stop: bool = False) -> str:
    """The text the agent reads: one line per warning, under a line that says where it comes from."""
    if not findings: return ''
    head = 'Before you answer: a check of your steps against the database found this still open.' if at_stop else \
        'A check of your last step against the database found:'
    steps, form = [f for f in findings if f.kind != 'form'], [f for f in findings if f.kind == 'form']
    parts = [head + '\n' + '\n'.join(f'- {f.message()}' for f in steps)] if steps else []
    if form: parts.append('About how your final answer is written:\n' + '\n'.join(f'- {f.message()}' for f in form))
    return '\n'.join(parts)
