"""Method conditions of the final terra30 study in the Codex harness (spec Sec. 2 and Sec. 7).

Codes: n0 (null hook), fdj, doc, sqv, int, gen, prb, der. Hooked codes (n0, int, gen, prb) get a PostToolUse hook in
the task's CODEX_HOME and the shared prompt footer; fdj/doc/der stage files before the run; sqv runs
native104.sqlverify_round after the run. Kept free of heavy imports: dabcheck.midrun.steps imports this module.
"""
from __future__ import annotations
import hashlib, json, shlex, shutil, sys
from typing import Optional
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]

CODES = ('n0', 'fdj', 'doc', 'sqv', 'int', 'gen', 'prb', 'der')
HOOKED = {'n0': 'noop', 'int': 'M', 'gen': 'G', 'prb': 'R'}        # hook condition letter (dabcheck/midrun/hook.py)
PREP_METHOD = {'fdj': 'fdj', 'doc': 'docetl', 'der': 'derived'}     # staging source; sqv runs native104.sqlverify_round

# Spec Sec. 7, byte for byte (the leading blank line separates it from the task prompt, as warn2.FOOTER does).
FOOTER = ('\n\nNOTES: Tool results may be followed by a note from an automatic checker. The checker can be wrong: consider '
          'each note, then follow the question. Give one final answer, in the form the question asks for.\n')

# PROVISIONAL (Task 1 spike blocked): the tool_name Codex 0.166.0 reports for a shell command in PostToolUse input.
CODEX_SHELL_TOOLS = ('Bash', 'shell', 'exec_command', 'local_shell', 'unified_exec')
# Append --dangerously-bypass-hook-trust to `codex exec` for hooked codes (the Task 1 rerun confirms whether needed).
BYPASS_HOOK_TRUST = True
BYPASS_FLAG = '--dangerously-bypass-hook-trust'
HOOK_TIMEOUT = 120
CHECKER_ENV = 'MIDRUN_CHECKER'      # checker version for INT/GEN (default 2: G_TEXT and the v2 one-message-per-step path)


def hook_command(folder: Path, code: str, model: str, checker: int = 2, dataset_dir: Optional[Path] = None) -> str:
    letter = HOOKED[code]
    # -I with the script path (as the Claude harness does): neither the hook's cwd (possibly the agent-writable work
    # directory) nor PYTHONPATH reaches sys.path; hook.py puts the project root on sys.path itself.
    argv = [sys.executable, '-I', str(PROJECT / 'dabcheck' / 'midrun' / 'hook.py'), '--harness', 'codex',
            '--folder', str(folder), '--model', model]
    argv += ['--condition', 'B', '--noop'] if letter == 'noop' else ['--condition', letter]
    if letter in ('M', 'G'): argv += ['--checker', str(checker)]
    # R probes the dataset's own databases: its db_config.yaml and query_dataset/ outside the agent-writable work dir
    if letter == 'R' and dataset_dir is not None: argv += ['--dataset-dir', str(dataset_dir)]
    return ' '.join(shlex.quote(x) for x in argv)


def install_hook(home: Path, folder: Path, code: str, model: str, checker: int = 2,
                 dataset_dir: Optional[Path] = None) -> Path:
    """Write <home>/hooks.json (Codex reads it from CODEX_HOME) with one PostToolUse hook on every tool."""
    assert code in HOOKED, code
    home = Path(home); home.mkdir(parents=True, exist_ok=True)
    layout = {'hooks': {'PostToolUse': [{'matcher': '*', 'hooks': [
        {'type': 'command', 'command': hook_command(folder, code, model, checker, dataset_dir), 'timeout': HOOK_TIMEOUT}]}]}}
    p = home / 'hooks.json'
    p.write_text(json.dumps(layout, indent=1))
    return p


def task_prompt(source: str, code: str) -> str:
    """The task prompt plus the shared footer for hooked codes; unchanged otherwise."""
    return source.rstrip('\n') + FOOTER if code in HOOKED else source


CARDED = ('int', 'gen')      # codes whose hook checks steps against the frozen intent card


def stage_card(cards: Path, folder: Path, ds: str, q: int):
    """Copy the frozen card <cards>/<ds>/query<q>.json (or an empty card) to <folder>/card.json, where the hook reads
    it (midrun104.stage_card does the same for the Claude study). Returns (status, sha256)."""
    src, dest = Path(cards) / ds / f'query{q}.json', Path(folder) / 'card.json'
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.exists(): shutil.copyfile(src, dest)
    else:
        from dabcheck.midrun.card import empty_card
        dest.write_text(json.dumps(empty_card('no frozen card at ' + str(src)), indent=2) + '\n')
    try: status = json.loads(dest.read_text()).get('status')
    except ValueError: status = 'invalid'
    return status, hashlib.sha256(dest.read_bytes()).hexdigest()
