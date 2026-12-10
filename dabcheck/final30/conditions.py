"""Method conditions of the final terra30 study in the Codex harness (spec Sec. 2 and Sec. 7).

Codes: n0 (null hook), fdj, doc, sqv, int, gen, prb, der. Hooked codes (n0, int, gen, prb) get a PostToolUse hook in
the task's CODEX_HOME and the shared prompt footer; fdj/doc/der stage files before the run; sqv runs
native104.sqlverify_round after the run. Kept free of heavy imports: dabcheck.midrun.steps imports this module.
Nothing the agent sees names its condition: opaque run folders (run_id), hook arguments in CODEX_HOME (hook_argv), prompt
notes and staged files without method names (method_note, anonymize_staged).
"""
from __future__ import annotations
import hashlib, json, re, shlex, shutil, stat, sys
from typing import Optional
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]

CODES = ('n0', 'fdj', 'doc', 'sqv', 'int', 'gen', 'prb', 'der', 'base')
# base (remaining runs, docs/final30/remaining-runs.md): the baseline prompt and harness (no hook, no staging); it serves
# SQV round 1 and FDJ/DOC outside their reach sets.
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


HOOK_ARGS = 'hook-args.json'      # in CODEX_HOME (<folder>/client), outside the sandbox's read list


def hook_argv(folder: Path, code: str, model: str, checker: int = 2, dataset_dir: Optional[Path] = None) -> list:
    """The hook's real arguments (condition letter, --noop, folder ...). They name the condition, so they are kept in a
    file under CODEX_HOME and never appear on the hook's command line (an agent that can list processes sees only the
    opaque --args-file path)."""
    letter = HOOKED[code]
    argv = ['--harness', 'codex', '--folder', str(folder), '--model', model]
    argv += ['--condition', 'B', '--noop'] if letter == 'noop' else ['--condition', letter]
    if letter in ('M', 'G'): argv += ['--checker', str(checker)]
    # R probes the dataset's own databases: its db_config.yaml and query_dataset/ outside the agent-writable work dir
    if letter == 'R' and dataset_dir is not None: argv += ['--dataset-dir', str(dataset_dir)]
    return argv


def hook_command(home: Path) -> str:
    # -I with the script path (as the Claude harness does): neither the hook's cwd (possibly the agent-writable work
    # directory) nor PYTHONPATH reaches sys.path; hook.py puts the project root on sys.path itself.
    argv = [sys.executable, '-I', str(PROJECT / 'dabcheck' / 'midrun' / 'hook.py'), '--args-file', str(Path(home) / HOOK_ARGS)]
    return ' '.join(shlex.quote(x) for x in argv)


def install_hook(home: Path, folder: Path, code: str, model: str, checker: int = 2,
                 dataset_dir: Optional[Path] = None) -> Path:
    """Write <home>/hooks.json (Codex reads it from CODEX_HOME) with one PostToolUse hook on every tool, and the hook's
    arguments to <home>/hook-args.json."""
    assert code in HOOKED, code
    home = Path(home); home.mkdir(parents=True, exist_ok=True)
    (home / HOOK_ARGS).write_text(json.dumps(hook_argv(folder, code, model, checker, dataset_dir)) + '\n')
    layout = {'hooks': {'PostToolUse': [{'matcher': '*', 'hooks': [
        {'type': 'command', 'command': hook_command(home), 'timeout': HOOK_TIMEOUT}]}]}}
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


# ------------------------------------------------------------------ isolation (go-no-go item 10)
# The agent sees its cwd (Codex environment_context), CODEX_HOME and TMPDIR, so a run's folder must not name its code:
# runs live in <base>/terra-final30[-pilot]/r-<8 hex>, hex = sha256(RUN_SALT:code:trial)[:8]. final30.py keeps the
# code <-> folder map in its status directory (outside every run tree). The salt is fixed so the map is reproducible;
# the project tree it lives in is not readable inside the sandbox.
RUN_SALT = 'final30-terra-2026-12-isolation'
STUDY_ROOT, PILOT_ROOT = 'terra-final30', 'terra-final30-pilot'
TRIALS = (1, 2, 3)


def run_id(code: str, trial) -> str:
    assert code in CODES, code
    return 'r-' + hashlib.sha256(f'{RUN_SALT}:{code}:{trial}'.encode()).hexdigest()[:8]


def run_root(pilot=False) -> str:
    """terra-final30 (study), terra-final30-pilot (pilot=True or 'pilot') or terra-final30-<label> (a labelled pilot)."""
    if not pilot: return STUDY_ROOT
    root = PILOT_ROOT if pilot is True or pilot == 'pilot' else f'{STUDY_ROOT}-{pilot}'
    assert re.fullmatch(r'[a-z0-9-]+', root) and not leaks(root), f'pilot label {pilot!r} must be neutral'
    return root


def run_dir(base: Path, code: str, trial, pilot=False) -> Path:
    return Path(base) / run_root(pilot) / run_id(code, trial)


def run_map() -> dict:
    """{run id: {'code', 'trial'}} for every code, trial 1-3 and the isolation-probe runs (trial 'probe')."""
    m = {run_id(c, t): {'code': c, 'trial': t} for c in CODES for t in TRIALS + ('probe',)}
    assert len(m) == len(CODES) * (len(TRIALS) + 1), 'run id collision'
    return m


# Prompt notes of the staged codes without the method's name: November's notes (dabcheck.methods.ADDENDUM) minus the
# phrase `(experimental condition "...")` and the bracketed method name; every other word is unchanged.
_NAMES = [(re.compile(r' \(experimental condition "[a-z]+"\)'), ''), (re.compile(r' \((?:FDJ|DocETL)\)'), '')]


def strip_names(text: str) -> str:
    for pat, rep in _NAMES: text = pat.sub(rep, text)
    return text


def method_note(prep_method: str) -> str:
    from dabcheck.methods import prompt_addendum
    return strip_names(prompt_addendum(prep_method))


_DER_TITLE = re.compile(r' \(condition "der"\)')
_PREP_CSV = re.compile(r'^(?:fdj|docetl)_(.+\.csv)$')


def _rewrite(path: Path, text: str):
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IWUSR); path.write_text(text); path.chmod(mode)


def anonymize_staged(work: Path) -> list:
    """Staged method files without the method's name: dabcheck_prep/<fdj|docetl>_<spec>.csv -> <spec>.csv (README
    references follow) and the README titles without "(FDJ)", "(DocETL)" or `(condition "der")`. Content and
    read-only modes are unchanged. Returns the renames."""
    work, renames = Path(work), []
    prep = work / 'dabcheck_prep'
    if prep.is_dir():
        readme = prep / 'README.md'
        text = readme.read_text() if readme.exists() else None
        for p in sorted(prep.iterdir()):
            m = _PREP_CSV.match(p.name)
            if not m: continue
            new = prep / m.group(1)
            assert not new.exists(), new
            p.rename(new); renames.append((p.name, new.name))
            if text is not None: text = text.replace(f'`{p.name}`', f'`{new.name}`')
        if text is not None: _rewrite(readme, strip_names(text))
    der = work / 'derived' / 'README.md'
    if der.exists(): _rewrite(der, _DER_TITLE.sub('', der.read_text()))
    return renames


# Words that name a condition or its method (go-no-go item 10). A token matches case-insensitively when no letter or
# digit touches it, so `_ - . /` count as separators: `./derived/` and `derived__...` do not match `der`.
LEAK_TOKENS = ('n0', 'noop', 'fdj', 'docetl', 'doc', 'sqlverify', 'sqv', 'intent', 'int', 'gen', 'generic', 'prb', 'probe',
               'probes', 'der')
LEAK = re.compile(r'(?i)(?<![a-z0-9])(' + '|'.join(sorted(LEAK_TOKENS, key=len, reverse=True)) + r')(?![a-z0-9])')


def leaks(text: str) -> list:
    return sorted({m.group(1).lower() for m in LEAK.finditer(text or '')})
