"""Live test of the counterfactual probes: Claude Code sessions on DAB questions, with and without the warnings.

    python experiments/live_probe.py --questions DEPS_DEV_V1:2 GITHUB_REPOS:1 --trials 3 --parallel 3
    python experiments/live_probe.py --report                      # summarise what is in --root

Conditions, everything else identical:
  probe          dabcheck.stepcheck runs as PostToolUse and Stop hooks and sends its warnings into the session
  probe-answer   the same, plus the optional check of how the final answer is written (stepcheck/answer.py)
  probe-silent   the same hooks record their findings and send nothing (the control)
  tools          as probe-silent, plus the tables derived by the program search (experiments/derive_tables.py) as one more
                 SQLite database, described in the prompt
  hybrid         as tools where the dataset has tables written for it (derive_tables.py), else as derived (generic tables);
                 the baseline prompt where it has neither
  derived        as tools, with the tables of dabcheck.derive (experiments/derive_generic.py): nothing written for the dataset
  full           derived and probe together: the generic derived tables, and the hooks send their warnings (the frozen method)
  profile        as probe-silent, plus a profile of the data in the prompt (dabcheck.profile, experiments/make_profiles.py)
  forks          as probe, with fork probes checked against the final answer at Stop (DABCHECK_DEFER_FORKS)
  all            profile + derived tables + forks
  propose        as probe, and a join whose keys mostly find no partner gets a rewrite of its keys proposed by
                 PROPOSER_MODEL and verified on the data (dabcheck.propose); only a verified rewrite is sent
  checklist      as probe-silent, plus working rules for messy data in the prompt (the checks our probes run, as advice;
                 the same text for every dataset)
  sqlfirst, pyfirst  as probe-silent, with one line that asks for the work in SQL, or in pandas (attempts that differ
                 in approach, for adjudication over diverse attempts)
  notes          as probe-silent, plus notes on the data that sessions on the dataset's OTHER questions established
                 (experiments/make_notes.py; no grades or ground truth are read to make them)
  adjtools       as adjudicate, plus the dataset's derived tables (experiments/derive_tables.py) as one more database:
                 the adjudicating session can check the attempts against values already read and checked on the data
  adjprobe       as adjudicate, and the hooks send the probes' defect warnings (a filter that misses near spellings, keys
                 that do not match, a number cut by a pattern, unparsed dates); card rules and fork notices stay muted
  adjderived     as adjudicate, plus the generic derived tables of dabcheck.derive (nothing written for the dataset)
  evidence       not an answer to the question: the session gets ONE earlier attempt (trial t of the condition reads
                 trial t of DAB_ATTEMPTS), re-runs its final computation unchanged and saves the rows the answer is
                 computed from as work/evidence.csv. Input of experiments/diff_evidence.py; its grade means nothing
  adjdiff        as adjudicate, plus the differential report of experiments/diff_evidence.py for the question (from
                 DAB_DIFFS, by default <DAB_LIVE>/diffs/<dataset>/q<N>.md): the rows that separate the attempts' evidence
                 tables and their raw records in the data
  consensus      the row-level vote: the session gets the three attempts and consensus.csv, the rows most attempts hold
                 with the values most of them give (experiments/diff_evidence.py, DAB_CONSENSUS), and only applies
                 the question's last step (ranking, count, sum, ...) to these rows
  verify         for questions whose three attempts AGREE but whose answer a self-check doubts (experiments/exp_alarm.py):
                 the session gets the three attempts, looks for a mistake they share, checks it on the data, and keeps
                 the answer unless the data show it is wrong
  adjudicate     as probe-silent, with three earlier attempts at the question in the prompt (their steps and answers,
                 from DAB_ATTEMPTS, by default runs-derived/probe-silent trials 1-3; never whether they passed): the
                 session finds where the attempts diverge, checks that point on the data, and gives its own answer

Each session runs `claude -p` with the agent's model inside a bubblewrap jail that shows only the question's databases,
a copy of the dabcheck package (for the hook), Python and the Claude Code binary; the DAB checkout (with the ground
truth), the runs folder (other sessions and their grades), this repository and the user's own Claude settings are hidden. The prompt is the 104-question harness's prompt
(question + database description + hints). PostgreSQL dumps are given to the agent as SQLite files (no database server
here); MongoDB datasets are not supported. Answers are graded with the question's unchanged validate.py, outside the jail.

Known gaps compared with native104.py: no Claude Code sandbox for Bash (socat is missing here), so the agent's commands
have network access (each transcript is scanned for network use) and the API key file is readable inside the jail.
"""
from __future__ import annotations
import argparse, sqlite3, concurrent.futures, datetime, json, os, re, shutil, signal, subprocess, sys, time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Optional

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
# real paths: bubblewrap cannot create mount points along a symlink (/scratch -> /gpfs/accounts, ~/dab-live -> scratch)
DAB = Path(os.environ.get('DAB_ROOT', Path.home() / 'DataAgentBench')).resolve()
ROOT = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()
DERIVED = ROOT / 'derived'          # per dataset: derived.sqlite + README.md (experiments/derive_tables.py), shown in the `tools` condition
DERIVED_GENERIC = ROOT / 'derived-generic'   # the same from dabcheck.derive (experiments/derive_generic.py), shown in the `derived` condition


def derived_dir(condition: str, ds: str):
    if condition == 'hybrid':       # the dataset's own tables where they were written, else the generic ones
        for d in (DERIVED, DERIVED_GENERIC):
            if (d / ds / 'derived.sqlite').exists(): return d / ds
        return None
    d = {'tools': DERIVED, 'adjtools': DERIVED, 'derived': DERIVED_GENERIC, 'full': DERIVED_GENERIC, 'all': DERIVED_GENERIC, 'adjderived': DERIVED_GENERIC}.get(condition)
    return d / ds if d is not None and (d / ds / 'derived.sqlite').exists() else None
CLAUDE = Path(os.environ.get('CLAUDE_BIN', Path.home() / '.local/bin/claude')).resolve()
PY = Path(sys.executable)
VENV = PY.parent.parent
MODEL = os.environ.get('DAB_AGENT_MODEL', 'claude-haiku-5-5')     # the agent's model (claude -p --model)
CARD_MODEL = 'claude-haiku-5-5'      # cards are written once per question and shared by every agent model
EMPTY = ROOT / 'empty'                    # an empty file to mask profile scripts with
CONDITIONS = ('probe', 'probe-answer', 'probe-silent', 'tools', 'propose', 'derived', 'full', 'profile', 'forks', 'all', 'adjudicate', 'adjprobe', 'adjtools', 'adjderived', 'adjdiff', 'evidence', 'verify', 'consensus', 'notes', 'checklist', 'sqlfirst', 'pyfirst', 'hybrid')
ADJ = ('adjudicate', 'adjprobe', 'adjtools', 'adjderived', 'adjdiff')      # conditions that read the three attempts
ATTEMPTS = Path(os.environ.get('DAB_ATTEMPTS', ROOT / 'runs-derived' / 'probe-silent'))   # the attempts the adjudicate condition reads
ATTEMPT_TRIALS = tuple(int(x) for x in os.environ.get('DAB_ATTEMPT_TRIALS', '1,2,3').split(','))   # which trials of ATTEMPTS it reads
CONSENSUS = Path(os.environ.get('DAB_CONSENSUS', ROOT / 'consensus'))      # <dataset>/q<N>.csv from experiments/diff_evidence.py (condition consensus)
DIFFS = Path(os.environ.get('DAB_DIFFS', ROOT / 'diffs'))      # <dataset>/q<N>.md from experiments/diff_evidence.py (condition adjdiff)
PROFILES = ROOT / 'profiles'      # per dataset: <ds>.md from experiments/make_profiles.py (conditions profile and all)
PROPOSER_MODEL = os.environ.get('DABCHECK_PROPOSER_MODEL', 'claude-opus-5-5')
FULL_MUTE = 'window,as_of,rank,aggregate'   # experiments/results/replay_derived.md: these card-rule warnings fired on passing sessions
TAG = ''                 # --tag: sessions of one round live in runs-<tag>, so that rounds with different method versions stay apart


def runs_dir() -> Path:
    return ROOT / (f'runs-{TAG}' if TAG else 'runs')
NET = re.compile(r'(?i)\b(curl|wget|git\s+clone|pip\s+install|requests\.get|urllib\.request|huggingface|github\.com|httpx)\b')


def api_key() -> str:
    key = os.environ.get('ANTHROPIC_API_KEY', '').strip()
    if not key and (PROJECT / '.env').exists():
        for line in (PROJECT / '.env').read_text().splitlines():
            if line.startswith('ANTHROPIC_API_KEY='): key = line.split('=', 1)[1].strip().strip('"\'')
    if not key: raise SystemExit('no ANTHROPIC_API_KEY (environment or .env)')
    return key


def question(ds: str, q: int) -> str:
    v = json.loads((DAB / f'query_{ds}' / f'query{q}' / 'query.json').read_text())
    return (v if isinstance(v, str) else v['query']).strip()


def description(ds: str) -> str:
    d = DAB / f'query_{ds}'
    return (d / 'db_description.txt').read_text().strip() + '\n\n' + (d / 'db_description_withhint.txt').read_text().strip()


def prompt(ds: str, q: int, condition: str = '') -> str:
    """The 104-question harness's prompt (codex104/run.py: prompt), plus a note where MongoDB is given as SQLite and, in the
    `tools` condition, the description of the derived tables."""
    import yaml
    text = 'QUERY:\n' + question(ds, q) + '\n\nDATABASE DESCRIPTION:\n' + description(ds)
    if any(c['db_type'] == 'mongo' for c in yaml.safe_load((DAB / f'query_{ds}' / 'db_config.yaml').read_text())['db_clients'].values()):
        text += MONGO_NOTE
    if derived_dir(condition, ds): text += '\n\n' + (derived_dir(condition, ds) / 'README.md').read_text()
    if condition in ('profile', 'all') and (PROFILES / f'{ds}.md').exists(): text += '\n\n' + (PROFILES / f'{ds}.md').read_text()
    if condition in ADJ: text += '\n\n' + attempts_block(ds, q, trials=ATTEMPT_TRIALS)
    if condition == 'verify': text += '\n\n' + attempts_block(ds, q, trials=ATTEMPT_TRIALS, head=VERIFY)
    if condition == 'consensus': text += '\n\n' + attempts_block(ds, q, trials=ATTEMPT_TRIALS, head=consensus_note(ds, q))
    if condition == 'adjdiff' and (DIFFS / ds / f'q{q}.md').exists(): text += '\n\n' + DIFF_NOTE + '\n\n' + (DIFFS / ds / f'q{q}.md').read_text().strip()
    if condition in STYLE: text += '\n\n' + STYLE[condition]
    notes = ROOT / os.environ.get('DAB_NOTES', 'notes') / ds / f'q{q}.md'      # DAB_NOTES: another notes folder (make_witness_notes.py)
    if condition == 'notes' and notes.exists() and notes.read_text().strip():
        text += ('\n\nNOTES ON THIS DATA. Agents that worked on other questions over these databases wrote down what they found out about '
                 'the data. Nobody has verified the notes, and some may be wrong or may not matter for this question. Where a note bears on '
                 'what you are computing, check it with a query and then act on it.\n' + notes.read_text().strip())
    return text


STYLE = {
    'checklist': ('WORKING RULES FOR MESSY DATA. Apply the ones that bear on this question.\n'
                  '- Before you filter on a text value, look at the distinct values close to it (other case, spacing or punctuation; the '
                  'value as one item of a longer list) and include the ones that mean the same thing.\n'
                  '- Before a join, compare the two key columns. If many keys of one side find no partner, the keys are written '
                  'differently (a prefix, symbols, padding, case): normalise both sides and count the matches again.\n'
                  '- Read a number out of text with a pattern that takes the whole number (thousands separators, decimals, K/M units), '
                  'and check a few raw strings against what you extracted.\n'
                  '- Compare dates as dates: see how the column writes them (several formats, times of day) and parse before filtering or sorting.\n'
                  '- After each filter or join, compare the row count with what you expected; explain a count that drops or multiplies.\n'
                  '- Do not put LIMIT on a result you go on to compute with.\n'
                  '- Give one final answer in the form the question asks for, even when you are unsure; put the doubt in one line after it.'),
    'sqlfirst': ('APPROACH FOR THIS RUN: do the filtering, joining and aggregation in SQL statements against the databases, and use '
                 'Python only to combine results that come from different databases.'),
    'pyfirst': ('APPROACH FOR THIS RUN: load the tables you need into pandas data frames first, then do the filtering, joining and '
                'aggregation in Python, printing the row count after each step.')}
ADJUDICATE = ('EARLIER ATTEMPTS. Three independent attempts at this question are below, each with the steps it ran and its '
              'answer. Nobody has checked them: any of them may be wrong, and so may all three. Do not vote and do not trust an '
              'attempt because it is longer or more confident. Work like this:\n'
              '1. Compare the attempts and find where they diverge: a different filter value, join, parse of a text field, column, '
              'period, or reading of the question. Differences of wording in the answers do not matter.\n'
              '2. Check each point of divergence against the data yourself with your own queries (row counts, the rows one attempt '
              'keeps and another drops, the raw values behind a parsed number). Also check any step all three share that looks unsafe.\n'
              '3. Decide from what the data show. If the attempts differ only in how they read the question and the data cannot '
              'settle it, take the reading the wording of the question supports best.\n'
              '4. Give your own final answer to the question, in the form the question asks for. Do not describe the attempts in '
              'the answer.')


VERIFY = ('EARLIER ATTEMPTS. Three independent attempts at this question are below, each with the steps it ran and its answer. '
          'They give the same answer. Nobody has checked it, and agreement does not make it right: the three may share a mistake. '
          'Work like this:\n'
          '1. List what the three attempts have in common and never tested: their reading of the question, the tables and columns '
          'they chose, their filter values, join keys, the way they parse text, dates and numbers, and what they left out.\n'
          '2. Test each of these on the data with your own queries (the distinct values near a filter value, keys that find no '
          'partner, raw strings behind parsed numbers, rows dropped by each step). Also read the question again word by word '
          'and check that the answer has the form and the scope it asks for.\n'
          '3. Keep the attempts\' answer unless the data show a mistake. If you find one, correct it and recompute.\n'
          '4. Give the final answer to the question, in the form the question asks for. Do not describe the attempts in the answer.')
def consensus_note(ds: str, q: int) -> str:
    stats = json.loads((CONSENSUS / ds / f'q{q}.json').read_text()) if (CONSENSUS / ds / f'q{q}.json').exists() else {}
    kept = sum(v for k, v in stats.items() if k != 'dropped')
    return ('ROWS BY MAJORITY. Three independent attempts at this question are below, each with the steps it ran and its answer. Their answers '
            'differ. A program lined up the rows each attempt computed its answer from and voted row by row: the file consensus.csv in the '
            f'working directory holds the {kept} rows that at least two of the three attempts include, each with the value most of them give '
            f"(column held_by names the attempts that include the row). {stats.get('dropped', 0)} rows that only one attempt includes were left out. "
            'Nobody has checked the attempts, and the program does not know which is right.\n'
            '1. Read consensus.csv and the attempts\' last steps to see what the rows are and which last step the question asks for '
            '(a ranking, a top-N, a count, a sum, an average, a share, one selected row).\n'
            '2. Apply that last step to the rows of consensus.csv. Do not rebuild the row set from the databases, and do not add or remove '
            'rows. If the last step needs a value that the file lacks, look it up in the databases for the rows in the file only.\n'
            '3. Give the final answer to the question, in the form the question asks for. Do not describe the attempts or the file in the answer.')


DIFF_NOTE = ('DIFFERENTIAL REPORT. A program re-ran the final computation of each attempt, saved the rows its answer is computed from, '
             'lined the three row sets up by their key and compared them. The report below lists the rows that separate the attempts and, '
             'where the program found them, the raw records of those rows in the data. The program does not know which attempt is right, '
             'and a row set is incomplete where the re-run did not reproduce its attempt (the report says so). Start your check from '
             'these rows: for each group of separating rows, decide on the data whether the rows belong in the result. Then go through '
             'the steps for whatever the report does not cover.')
EVIDENCE = ('EVIDENCE TABLE FOR AN EARLIER ATTEMPT. One earlier attempt at this question is below: the steps it ran and its answer. '
            'Nobody has checked it. You are NOT asked to answer the question, and you must not correct or improve the attempt, even '
            'where you think it is wrong. Your task is to make the rows behind its answer visible:\n'
            '1. Re-run the attempt\'s final computation the way the attempt did it: the same tables, filters, joins, parsing and reading '
            'of the question. Reuse its code.\n'
            '2. Save as evidence.csv in the working directory the rows its answer is computed from:\n'
            '   - one row per record or entity that passes the attempt\'s filters and joins, taken BEFORE the last aggregation, ranking or '
            'top-N cut. For "the top 5 by X" write every candidate with its X, not only the five. For a count, sum, average or share '
            'write the rows that are counted or averaged, with the value used for each. For one looked-up value write the row(s) it is read from.\n'
            '   - columns: first the identifying columns as they are written in the data (ids, names, dates; do not reformat them), then '
            'the values the answer uses. If only some of the rows end up in the final answer (a top-N, a maximum), add a column in_answer '
            'with 1 for those rows and 0 for the others.\n'
            '   - a header line, comma separated, at most 20000 rows (if there are more: the rows with in_answer = 1 first, then the first rows in order).\n'
            '3. Check that the re-run gives the attempt\'s answer again.\n'
            'Finish with one line: EVIDENCE: <number of rows> rows; REPRODUCED or NOT REPRODUCED (and why not).')


def evidence_block(ds: str, q: int, trial: int) -> str:
    """One earlier attempt in full (its code is needed to re-run it), with the task of saving its evidence rows."""
    body = attempts_block(ds, q, trials=(trial,), per_step=8000, per_attempt=40000, head=EVIDENCE)
    return body.replace('===== ATTEMPT A =====', '===== THE ATTEMPT =====').replace('ANSWER OF ATTEMPT A:', 'ANSWER OF THE ATTEMPT:')


def attempts_block(ds: str, q: int, trials=(1, 2, 3), per_step: int = 900, per_attempt: int = 9000, head: str = '') -> str:
    """The steps and answers of earlier sessions of this question, without any grading."""
    parts = [head or ADJUDICATE]
    for name, t in zip('ABC', trials):
        f = ATTEMPTS / ds / f'query{q}' / f'trial{t}'
        if not (f / 'answer.txt').exists(): continue
        steps, used = [], 0
        sj = f / 'stepcheck' / 'steps.jsonl'
        for i, line in enumerate(sj.read_text(errors='replace').splitlines() if sj.exists() else [], 1):
            try: st = json.loads(line)
            except ValueError: continue
            inp = st.get('input') or {}
            code = str(inp.get('command') or inp.get('content') or inp.get('new_string') or '')[:per_step]
            out = str(st.get('output') or '')[:min(per_step // 2, 1500)]
            piece = f'[step {i}] {code}\n-> {out}'
            if used + len(piece) > per_attempt: steps.append('[later steps left out]'); break
            steps.append(piece); used += len(piece)
        answer = (f / 'answer.txt').read_text(errors='replace').strip()[:3000] or '(no answer given)'
        parts.append(f'===== ATTEMPT {name} =====\n' + '\n'.join(steps) + f'\n\nANSWER OF ATTEMPT {name}:\n{answer}')
    text = '\n\n'.join(parts)
    text = re.sub(r'/[\w./-]*?/trial\d+/work', '.', text)              # the attempts' own folders do not exist in this session
    return re.sub(r'/(?:gpfs|home|scratch)/[\w./-]*', '<path>', text)


# ------------------------------------------------------------------ preparation shared by every session of a question

def code_copy() -> Path:
    """The dabcheck package without anything else from the repository (no results, no ground truth). One copy per
    process (Slurm array tasks start together and must not delete each other's copy while their sessions run)."""
    dst = ROOT / 'code' / (os.environ.get('SLURM_JOB_ID', '') + '-' + str(os.getpid()))
    if dst.exists(): shutil.rmtree(dst)
    shutil.copytree(PROJECT / 'dabcheck', dst / 'dabcheck', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    return dst


MONGO_NOTE = ('\n\nNOTE FOR THIS RUN: there is no MongoDB server. Each MongoDB database is given as a SQLite file (see '
              'db_config.yaml): one table per collection, one row per document, one column per top-level field; nested values '
              'are stored as JSON text.')


def mongo_to_sqlite(folder: Path, out: Path) -> None:
    """A MongoDB dump folder as one SQLite table per collection (top-level fields as columns, nested values as JSON)."""
    import bson
    tmp = out.with_suffix('.part'); tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    for f in sorted(folder.rglob('*.bson')):
        docs = list(bson.decode_file_iter(open(f, 'rb')))
        cols = list(dict.fromkeys(k for d in docs for k in d))
        con.execute(f'CREATE TABLE "{f.stem}" (' + ', '.join(f'"{c}"' for c in cols) + ')')
        val = lambda v: v if v is None or isinstance(v, (str, int, float)) else int(v) if isinstance(v, bool) else json.dumps(v, default=str)
        con.executemany(f'INSERT INTO "{f.stem}" VALUES (' + ', '.join('?' * len(cols)) + ')', [[val(d.get(c)) for c in cols] for d in docs])
    con.commit(); con.close(); tmp.rename(out)


def dataset_view(ds: str) -> Path:
    """query_dataset as the agent sees it: links to the original files, with PostgreSQL dumps converted to SQLite, and
    a db_config.yaml that names the converted files."""
    import yaml
    from dabcheck.util.pgdump import load_pgdump
    view = ROOT / 'data' / ds
    cfg_path = view / 'db_config.yaml'
    if cfg_path.exists(): return view
    src = DAB / f'query_{ds}'
    cfg = yaml.safe_load((src / 'db_config.yaml').read_text())
    (view / 'query_dataset').mkdir(parents=True, exist_ok=True)
    for f in (src / 'query_dataset').iterdir():
        link = view / 'query_dataset' / f.name
        if not link.exists(): link.symlink_to(f.resolve())
    for alias, c in cfg['db_clients'].items():
        if c['db_type'] == 'mongo':                       # no MongoDB server here: one SQLite table per collection
            out = view / 'query_dataset' / f'{alias}.sqlite'
            if not out.exists(): mongo_to_sqlite(src / c['dump_folder'], out)
            cfg['db_clients'][alias] = {'db_type': 'sqlite', 'db_path': f'query_dataset/{alias}.sqlite'}
        if c['db_type'] == 'postgres':
            out = view / 'query_dataset' / f'{alias}.sqlite'
            if not out.exists():
                tmp = out.with_suffix('.part'); tmp.unlink(missing_ok=True)
                load_pgdump(str(src / c['sql_file']), sqlite_path=str(tmp)).close(); tmp.rename(out)
            cfg['db_clients'][alias] = {'db_type': 'sqlite', 'db_path': f'query_dataset/{alias}.sqlite'}
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False))
    return view


def card_for(ds: str, q: int, key: str) -> dict:
    """One intent card per question (shared by both conditions), with its date forks resolved on the data."""
    path = ROOT / 'cards' / f'{ds}_q{q}.json'
    if path.exists(): return json.loads(path.read_text())
    from dabcheck.dabdata import DABDataset
    from dabcheck.llm import LLM
    from dabcheck.stepcheck import make_card, save_card
    from dabcheck.stepcheck.resolve import resolve_forks
    llm = LLM(model=CARD_MODEL, cheap_model=CARD_MODEL, api_key=key, allowed_models={CARD_MODEL}, budget_usd=0.2)
    card = make_card(llm, question(ds, q), description(ds))
    card['resolution'] = resolve_forks(card, DABDataset(DAB, ds))
    save_card(card, path)
    return card


# ------------------------------------------------------------------ one session

PROXY_VARS = ('http_proxy', 'https_proxy', 'HTTP_PROXY', 'HTTPS_PROXY', 'no_proxy', 'NO_PROXY', 'all_proxy', 'ALL_PROXY')


def jail(folder: Path, view: Path, ds: str, code: Path) -> list:
    home = Path.home()
    src = DAB / f'query_{ds}'
    # the benchmark checkout (ground truth, graders) and the runs folder (other sessions, their grades) are hidden whole,
    # wherever they live; only what this session needs is bound back in below
    # DAB_HIDE: further folders to hide (':'-separated), e.g. another benchmark's clone with its answers
    hide = [x for h in os.environ.get('DAB_HIDE', '').split(':') if h.strip() for x in ('--tmpfs', str(Path(h).resolve()))]
    binds = ['--ro-bind', '/', '/', '--tmpfs', str(home), '--tmpfs', '/tmp'] + hide + ['--tmpfs', str(DAB), '--tmpfs', str(ROOT), '--dev', '/dev', '--proc', '/proc',
             '--ro-bind', str(CLAUDE), str(CLAUDE), '--ro-bind', str(VENV), str(VENV), '--ro-bind', str(code), str(code),
             '--ro-bind', str(src / 'query_dataset'), str(src / 'query_dataset'), '--ro-bind', str(src / 'db_config.yaml'), str(src / 'db_config.yaml'),
             '--ro-bind', str(view), str(view), '--bind', str(folder), str(folder)]
    for profile in ('/etc/profile.d/tmout.sh', '/etc/profile.d/tmout.csh'):     # a read-only TMOUT breaks Claude Code's shell start-up
        if Path(profile).exists(): binds += ['--ro-bind', str(EMPTY), profile]
    pg = Path(os.environ.get('DABCHECK_PG_CACHE', ROOT / 'pgcache')).resolve()
    if pg.exists(): binds += ['--ro-bind', str(pg), str(pg)]
    for d in (DERIVED / ds, DERIVED_GENERIC / ds):
        if d.exists(): binds += ['--ro-bind', str(d), str(d)]
    return ['bwrap'] + binds + ['--chdir', str(folder / 'work'), '--die-with-parent']


def session(ds: str, q: int, condition: str, trial: int, key: str, code: Path, budget: float, timeout: int) -> dict:
    folder = runs_dir() / condition / ds / f'query{q}' / f'trial{trial}'
    if (folder / 'result.json').exists(): return json.loads((folder / 'result.json').read_text())
    if folder.exists(): shutil.rmtree(folder)
    work, config, state, tmp = folder / 'work', folder / 'config', folder / 'stepcheck', folder / 'tmp'
    for d in (work, config, state, tmp): d.mkdir(parents=True)
    view = dataset_view(ds)
    (work / 'query_dataset').symlink_to(view / 'query_dataset')
    shutil.copyfile(view / 'db_config.yaml', work / 'db_config.yaml')
    if derived_dir(condition, ds):
        (work / 'derived').symlink_to(derived_dir(condition, ds))
        with (work / 'db_config.yaml').open('a') as f: f.write('  derived_db:\n    db_type: sqlite\n    db_path: derived/derived.sqlite\n')
    if condition == 'consensus' and (CONSENSUS / ds / f'q{q}.csv').exists(): shutil.copyfile(CONSENSUS / ds / f'q{q}.csv', work / 'consensus.csv')
    card = card_for(ds, q, key)
    (state / 'card.json').write_text(json.dumps(card, indent=2))
    keyfile = config / 'key'; keyfile.write_text(key); keyfile.chmod(0o600)
    hook = f'{PY} {code}/dabcheck/stepcheck/hook.py'
    settings = {'apiKeyHelper': f'cat {keyfile}',
                'permissions': {'allow': ['Bash', 'Read', 'Glob', 'Grep', 'Write', 'Edit'], 'deny': ['WebFetch', 'WebSearch', 'Agent']},
                'env': {'DISABLE_AUTOUPDATER': '1'},
                'hooks': {'PostToolUse': [{'matcher': 'Bash|Write|Edit', 'hooks': [{'type': 'command', 'command': hook, 'timeout': 90 if condition != 'propose' else 180}]}],
                          'Stop': [{'hooks': [{'type': 'command', 'command': hook, 'timeout': 90 if condition != 'propose' else 180}]}]}}
    (config / 'settings.json').write_text(json.dumps(settings, indent=2))
    text = prompt(ds, q, condition) + ('\n\n' + evidence_block(ds, q, trial) if condition == 'evidence' else '')     # evidence: the attempt of the same trial number
    (folder / 'prompt.txt').write_text(text)
    env = {'HOME': str(folder), 'PATH': f'{VENV}/bin:/usr/local/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8', 'TMPDIR': str(tmp),
           'CLAUDE_CONFIG_DIR': str(config), 'CLAUDE_CODE_TMPDIR': str(tmp), 'DISABLE_AUTOUPDATER': '1', 'DISABLE_TELEMETRY': '1',
           'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1', 'CLAUDE_AGENT_SDK_DISABLE_BUILTIN_AGENTS': '1', 'CLAUDE_CODE_DISABLE_BACKGROUND_TASKS': '1',
           'DABCHECK_STATE': str(state), 'DABCHECK_DAB_ROOT': str(DAB), 'DABCHECK_DATASET': ds, 'DABCHECK_PG_BUILD': '0',
           'DABCHECK_PG_CACHE': str(Path(os.environ.get('DABCHECK_PG_CACHE', ROOT / 'pgcache')).resolve()),
           'DABCHECK_MODE': 'silent' if condition in ('probe-silent', 'tools', 'derived', 'hybrid', 'profile', 'adjudicate', 'adjtools', 'adjderived', 'adjdiff', 'evidence', 'verify', 'consensus', 'notes', 'checklist', 'sqlfirst', 'pyfirst') else 'warn', 'DABCHECK_PG_ENGINE': 'sqlite'}
    if condition == 'adjprobe':         # evidence-bearing defects only: everything that rests on the card or on a reading is muted
        env['DABCHECK_MUTE'] = FULL_MUTE + ',date_field,population,denominator,keyword_scope,exclusion,answer'
    if condition == 'probe-answer': env['DABCHECK_ANSWER_FORM'] = '1'      # the probes plus the check of how the answer is written
    if condition in ('full', 'forks', 'all'):   # the kinds that fired almost only on passing sessions in the replay are not sent
        env['DABCHECK_MUTE'] = FULL_MUTE
    if condition in ('forks', 'all'):           # M2/M3: forks are checked against the final answer at Stop, with the rows that change
        env['DABCHECK_DEFER_FORKS'] = '1'
        env['DABCHECK_MUTE'] = FULL_MUTE + ',date_field:fork'     # the card's in-run date fork: checked against the answer instead
    if condition == 'propose':          # the hook calls the proposer with the session's key; its replies are cached in the session folder
        env.update(DABCHECK_PROPOSE='1', DABCHECK_PROPOSER_MODEL=PROPOSER_MODEL, DABCHECK_KEY_FILE=str(keyfile),
                   DABCHECK_CACHE=str(folder / 'llmcache'), DABCHECK_PROPOSE_BUDGET='0.5', DABCHECK_PROPOSE_SECONDS='60')
    for name in PROXY_VARS:                      # compute nodes reach the API only through the cluster proxy
        if os.environ.get(name): env[name] = os.environ[name]
    cmd = jail(folder, view, ds, code) + [str(CLAUDE), '-p', '--model', MODEL, '--output-format', 'stream-json', '--verbose',
                                         '--settings', str(config / 'settings.json'), '--permission-mode', 'acceptEdits',
                                         '--tools', 'Bash,Read,Edit,Write,Glob,Grep', '--disallowedTools', 'WebFetch,WebSearch,Agent',
                                         '--no-session-persistence', '--max-budget-usd', str(budget)]
    if os.environ.get('DAB_EFFORT'): cmd += ['--effort', os.environ['DAB_EFFORT']]      # reasoning effort (CLI default when unset)
    record = {'dataset': ds, 'query': q, 'condition': condition, 'trial': trial, 'model': MODEL, 'effort': os.environ.get('DAB_EFFORT', ''), 'started': datetime.datetime.now().isoformat(timespec='seconds')}
    t0 = time.time(); status = 'completed'
    with (folder / 'events.jsonl').open('w') as out, (folder / 'stderr.log').open('w') as err:
        proc = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=out, stderr=err, text=True, start_new_session=True)
        try: proc.communicate(text, timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGTERM)
            try: proc.wait(timeout=10)
            except subprocess.TimeoutExpired: os.killpg(proc.pid, signal.SIGKILL); proc.wait()
            status = 'timeout'
    keyfile.unlink(missing_ok=True)
    final = None
    for line in (folder / 'events.jsonl').read_text(errors='replace').splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        if isinstance(e, dict) and e.get('type') == 'result': final = e
    answer = final.get('result') if final and isinstance(final.get('result'), str) else ''
    (folder / 'answer.txt').write_text(answer)
    if final is None and status == 'completed': status = 'no_result'
    if final is not None and final.get('is_error') and re.match(r'(?i)\s*(api error|connection error|request timed out)', answer or 'api error'):
        print(f"{condition:13s} {ds} q{q} t{trial}: the API was not reached ({answer[:80]!r}); no result written, a rerun retries it", flush=True)
        return dict(record, status='api_error')
    grade = grade_answer(ds, q, folder / 'answer.txt')
    events = (folder / 'events.jsonl').read_text(errors='replace')
    net = sorted(set(m.group(0).lower() for m in NET.finditer(events)))
    log = [json.loads(l) for l in (state / 'log.jsonl').read_text().splitlines()] if (state / 'log.jsonl').exists() else []
    calls = [json.loads(l) for l in (state / 'hook_calls.log').read_text().splitlines()] if (state / 'hook_calls.log').exists() else []
    record.update(status=status, passed=grade.get('passed'), grader_reason=str(grade.get('reason'))[:300], answer=answer[:600],
                  seconds=round(time.time() - t0, 1), cost_usd=token_cost((final or {}).get('usage')), cc_estimate_usd=(final or {}).get('total_cost_usd'),
                  turns=(final or {}).get('num_turns'),
                  terminal=(final or {}).get('subtype'), findings=[{'when': x.get('when'), 'kind': x.get('kind'), 'key': x.get('key'), 'step': x.get('step')} for x in log],
                  hook_calls=len(calls), hook_seconds=round(sum(c.get('seconds', 0) for c in calls), 1), hook_errors=(state / 'hook_errors.log').exists(),
                  network_mentions=net)
    (folder / 'result.json').write_text(json.dumps(record, indent=2))
    print(f"{condition:13s} {ds} q{q} t{trial}: {status} passed={record['passed']} findings={len(log)} ${record['cost_usd']} {record['seconds']}s", flush=True)
    return record


def token_cost(u) -> Optional[float]:
    """USD from the session's token counts at the model's list price (dabcheck.llm.PRICES); cache writes at 1.25x, reads at 0.1x."""
    if not isinstance(u, dict): return None
    from dabcheck.llm import PRICES
    pi, po = PRICES[MODEL]
    return round(((u.get('input_tokens') or 0) * pi + (u.get('cache_creation_input_tokens') or 0) * pi * 1.25
                  + (u.get('cache_read_input_tokens') or 0) * pi * 0.1 + (u.get('output_tokens') or 0) * po) / 1e6, 5)


def grade_answer(ds: str, q: int, answer: Path) -> dict:
    """The question's unchanged validate.py, run in its own directory (as codex104/run.py: official_grade)."""
    code = ('from pathlib import Path\nimport importlib.util,json,os,sys\np=Path(sys.argv[1]);os.chdir(p.parent);sys.path.insert(0,sys.argv[2])\n'
            's=importlib.util.spec_from_file_location("v",p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)\n'
            'r=m.validate(Path(sys.argv[3]).read_text())\nprint(json.dumps({"passed":bool(r[0]),"reason":str(r[1])}))\n')
    try:
        r = subprocess.run([sys.executable, '-c', code, str(DAB / f'query_{ds}' / f'query{q}' / 'validate.py'), str(DAB), str(answer)],
                           capture_output=True, text=True, timeout=120)
        return json.loads(r.stdout.splitlines()[-1]) if r.returncode == 0 else {'passed': None, 'reason': r.stderr[-300:]}
    except Exception as e: return {'passed': None, 'reason': f'{type(e).__name__}: {e}'}


# ------------------------------------------------------------------ report

def report() -> str:
    rows = [json.loads(p.read_text()) for p in sorted(runs_dir().glob('*/*/*/*/result.json'))]
    if not rows: return 'no runs yet'
    conds_seen = [c for c in CONDITIONS if any(r['condition'] == c for r in rows)]
    by = defaultdict(lambda: defaultdict(list))
    for r in rows: by[f"{r['dataset']} q{r['query']}"][r['condition']].append(r)
    md = ['# Live test of the counterfactual probes' + (f' ({TAG})' if TAG else ''), '',
          f'{len(rows)} sessions, model {MODEL}. probe = warnings sent in the session; probe-answer = the same plus the check of how the final '
          'answer is written; probe-silent = the same hooks, nothing sent (the control). Cells: right / runs (sessions with a finding).', '',
          '| Question | ' + ' | '.join(conds_seen) + ' |', '|---|' + '---|' * len(conds_seen)]
    tot = defaultdict(lambda: [0, 0, 0, 0.0])
    for qn, conds in sorted(by.items()):
        cells = []
        for c in conds_seen:
            rs = [r for r in conds.get(c, []) if r['status'] == 'completed']
            cells.append(f"{sum(1 for r in rs if r['passed'])} / {len(rs)} ({sum(1 for r in rs if r['findings'])})" if rs else '-')
            t = tot[c]; t[0] += sum(1 for r in rs if r['passed']); t[1] += len(rs); t[2] += sum(1 for r in rs if r['findings']); t[3] += sum(r['cost_usd'] or 0 for r in rs)
        md.append(f"| {qn} | " + ' | '.join(cells) + ' |')
    md.append('| **all** | ' + ' | '.join(f"{tot[c][0]} / {tot[c][1]} ({tot[c][2]}), ${tot[c][3]:.2f}" for c in conds_seen) + ' |')
    md += ['', '## Sessions', '']
    for r in rows:
        f = ', '.join(f"{x['kind']}:{x['key'].split(':')[0]}@{x['step']}{'(stop)' if x['when'] == 'stop' else ''}" for x in r['findings']) or '-'
        flags = (' NETWORK:' + ','.join(r['network_mentions'])) if r['network_mentions'] else ''
        flags += ' HOOK-ERROR' if r['hook_errors'] else ''
        md.append(f"- {r['condition']} {r['dataset']} q{r['query']} t{r['trial']}: {r['status']}, passed={r['passed']}, {r['turns']} turns, "
                  f"${r['cost_usd']}, hooks {r['hook_seconds']}s; findings {f}{flags}. Answer: {r['answer'][:120]!r}")
    out = '\n'.join(md) + '\n'
    (ROOT / (f'REPORT-{TAG}.md' if TAG else 'REPORT.md')).write_text(out)
    return out


def spent() -> float:
    """API cost recorded by the finished sessions of this tag."""
    total = 0.0
    for p in runs_dir().glob('*/*/*/*/result.json'):
        try: total += json.loads(p.read_text()).get('cost_usd') or 0.0
        except (OSError, ValueError): pass
    return total


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--questions', nargs='*', default=[], help='DATASET:N ...')
    ap.add_argument('--conditions', nargs='*', default=['probe', 'probe-silent'], choices=list(CONDITIONS))
    ap.add_argument('--tag', default='', help='name of this round: its sessions go to runs-<tag> and its report to REPORT-<tag>.md')
    ap.add_argument('--trials', type=int, default=1)
    ap.add_argument('--first-trial', type=int, default=1, help='number of the first trial to run (trials first..trials)')
    ap.add_argument('--parallel', type=int, default=2)
    ap.add_argument('--budget', type=float, default=5.0, help='cap per session in Claude Code\'s own estimate (--max-budget-usd); this Claude Code '
                    'version does not know the model and prices it about 50 times too high, so the real cost is recomputed from tokens')
    ap.add_argument('--timeout', type=int, default=1800, help='seconds per session')
    ap.add_argument('--cap-usd', type=float, default=0.0, help='stop starting sessions once the sessions of this tag have cost this much (0: no cap)')
    ap.add_argument('--report', action='store_true')
    args = ap.parse_args()
    global TAG
    TAG = args.tag
    if args.report or not args.questions: print(report()); return
    key = api_key(); ROOT.mkdir(parents=True, exist_ok=True)
    EMPTY.write_text('')
    code = code_copy()
    jobs = [(ds, int(q), c, t) for spec in args.questions for ds, q in [spec.split(':')] for t in range(args.first_trial, args.trials + 1) for c in args.conditions]
    for ds in {j[0] for j in jobs}: dataset_view(ds)
    for ds, q in {(j[0], j[1]) for j in jobs}: card_for(ds, q, key)
    with concurrent.futures.ThreadPoolExecutor(args.parallel) as pool:
        def run(j):
            if args.cap_usd and spent() >= args.cap_usd:
                print(f'cap of ${args.cap_usd} reached (${spent():.2f} spent): {j} not started', flush=True); return None
            return session(*j, key, code, args.budget, args.timeout)
        list(pool.map(run, jobs))
    print(report())


if __name__ == '__main__':
    main()
