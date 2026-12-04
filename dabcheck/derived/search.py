"""DER steps 2-3: program search with the LLM and the check on the data (spec Sec. 2.3, DER steps 2 and 3).

The LLM sees the column name, the database description (db_description.txt, never the hints) and 30 seeded sample
values, and writes `def read(value: str) -> dict` plus FIELDS (field -> int|float|str|date). The reader runs on every
distinct value in a sandbox (sandbox.run_reader). Checks, in this order (the judge is only paid for when the
mechanical checks pass):
  coverage   share of rows whose output has every field non-null, >= 0.5;
  digits     numbers (int/float fields): the digits of the extracted value equal the digits of a number written in the
             source text ('30,522' -> 30522 passes, 522 fails); at most 1% of numeric rows may fail;
  key rise   join keys: the reader is a canonicalizer {"canonical": str}; the EXACT overlap of canonical with the
             partner's values must exceed the raw source-vs-partner overlap by >= 10 points (the agent joins by equality;
             a key_norm gate would pass an identity reader, since every candidate gains that under key_norm), and the canonical
             keys must stay distinct (>= 20% as many keys as values, no key on more than 20% of values: a constant
             canonicalizer passes the overlap check; first cluster run);
  precision  the LLM judges 30 seeded random rows (value + output) -> {"correct", "reason"}; precision >= 0.95.
Up to `rounds` rounds; failing rows (at most 10, with the reason) go back to the LLM in the same conversation.
"""
from __future__ import annotations
import ast, datetime, json, random, re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..probes.norm import key_norm
from .profile import Candidate
from .sandbox import run_reader

MIN_COVERAGE, MIN_PRECISION, MAX_DIGIT_FAIL, KEY_RISE = 0.5, 0.95, 0.01, 0.10
MIN_DISTINCT_RATIO, MAX_TOP_SHARE = 0.2, 0.2      # join keys: guard against a constant / collapsing canonicalizer
N_SAMPLE, N_JUDGE, N_FEEDBACK = 30, 30, 10
SHOW_CHARS, JUDGE_CHARS = 600, 2000
TYPES = ('int', 'float', 'str', 'date', 'bool')


@dataclass
class Reader:
    source: str
    fields: Dict[str, str]
    coverage: float
    precision: float
    rounds: int
    outputs: Dict[str, Optional[dict]] = field(default_factory=dict, repr=False)   # distinct value -> typed output
    checks: Dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------- prompts

TASK = {
    'number_in_text': ('The values hold numbers inside text. Extract the kinds of numbers the values state (for example '
                       'counts, amounts, sizes, versions) as typed fields with short snake_case names; prefer fields that '
                       'most values state. Return each number as written, with all its digits ("30,522" is 30522); do not '
                       'scale units ("1.2k" is 1.2, with "k" in a separate str field if it matters).'),
    'date_text': ('The values hold dates written in several formats. Return {{"date": "YYYY-MM-DD"}} (type date), and '
                  'optionally further fields such as a time "HH:MM:SS" (str) when the values carry one.'),
    'join_key': ('This column is a join key whose values are written differently from the matching column {partner}. '
                 'Sample values of {partner}: {psample}. Write a canonicalizer: return {{"canonical": str}}, the value '
                 'rewritten in the format of {partner} so that the same entity gets exactly the same key; '
                 'canonical is None when the value is not such a key. FIELDS must be {{"canonical": "str"}}.'),
}

WRITE = '''You write a Python reader program for one column of a database.

Database description:
{description}

Column: "{column}" of table "{table}" in database "{alias}" ({dbkind}).
{task}

{n} sample values of the column (JSON list; values longer than {cut} characters are cut here, the program sees them whole):
{samples}

Write a module that defines
  FIELDS = {{"field_name": "int" | "float" | "str" | "date" | "bool", ...}}    # the fields read() returns, with their types
  def read(value: str) -> dict:                                        # one dict with exactly the FIELDS keys
Rules: Python standard library only (re, datetime, json, math, decimal, unicodedata, string, ...); no file, network,
environment or subprocess access; return None for a field the value does not state, and never invent a value that is
not in the text; dates as "YYYY-MM-DD" strings; read() must not raise. Reply with one ```python code block and nothing else.'''

FEEDBACK = '''Your reader for column "{column}" did not pass the check on the data ({summary}).
Rows that failed (value -> your output: reason), at most {n}:
{rows}
Fix the reader. Reply with the whole corrected module in one ```python code block.'''

JUDGE = '''A program read one value of the database column "{column}" (table "{table}") and returned structured fields.
{task}
Value:
{value}
Program output (JSON):
{output}
The program chose which fields to return (schema: {fields}); judge only the fields it returns. It is fine that the
value states more than these fields, and the JSON type of a field follows the schema. Is the output correct: every
returned field holds what the value states (not invented, not truncated, the right number / date / key / flag), and a
field is null only when the value does not state it? Reply with JSON only: {{"correct": true|false, "reason": "..."}}'''

JUDGE_TASK = {
    'number_in_text': 'The fields are numbers stated in the text.',
    'date_text': 'The fields are the date (YYYY-MM-DD) and possibly time written in the value.',
    'join_key': 'The program rewrites an identifier into the format of {partner} (sample values: {psample}); "canonical" must '
                'denote the same entity as the value.',
}


def _show(v: str, cut: int) -> str: return v if len(v) <= cut else v[:cut] + ' [...]'


def write_prompt(c: Candidate, samples: Sequence[str], description: str, dbkind: str = '',
                 partner_sample: Sequence[str] = ()) -> str:
    p = '.'.join(c.partner) if c.partner else ''
    task = TASK[c.kind].format(partner=p, psample=json.dumps(list(partner_sample)[:10], ensure_ascii=False))
    return WRITE.format(description=(description or '(none)').strip()[:6000], column=c.column, table=c.table, alias=c.alias,
                        dbkind=dbkind or 'database', task=task, n=len(samples), cut=SHOW_CHARS,
                        samples=json.dumps([_show(v, SHOW_CHARS) for v in samples], ensure_ascii=False, indent=0))


# ---------------------------------------------------------------- parsing the reply

_BLOCK = re.compile(r'```(?:python|py)?\s*\n(.*?)```', re.S)


def parse_reader(reply: str) -> Tuple[Optional[str], Optional[Dict[str, str]], str]:
    """(source, FIELDS, error). FIELDS is read with ast.literal_eval from the module text; nothing is executed here."""
    blocks = _BLOCK.findall(reply or '')
    src = max(blocks, key=len) if blocks else (reply or '')
    try: tree = ast.parse(src)
    except SyntaxError as e: return None, None, f'the code does not parse: {e}'
    fields = None
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == 'FIELDS' and node.value:
            node = ast.Assign(targets=[node.target], value=node.value)
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'FIELDS' for t in node.targets):
            try: fields = ast.literal_eval(node.value)
            except ValueError: return None, None, 'FIELDS must be a literal dict'
    if not any(isinstance(n, ast.FunctionDef) and n.name == 'read' for n in tree.body): return None, None, 'no def read(value)'
    if not isinstance(fields, dict) or not fields: return None, None, 'no FIELDS dict'
    if not all(isinstance(k, str) and k.isidentifier() and v in TYPES for k, v in fields.items()):
        return None, None, f'FIELDS must map identifier names to one of {TYPES}'
    if len({k.lower() for k in fields}) != len(fields): return None, None, 'FIELDS names must differ in more than letter case'
    return src, dict(fields), ''


# ---------------------------------------------------------------- checks

_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def typed(out: Optional[dict], fields: Dict[str, str]) -> Tuple[Optional[dict], str]:
    """The output with every field checked against its type (a wrong type becomes None); (None, reason) for no output."""
    if out is None: return None, 'no output (read raised, timed out or did not return a dict)'
    res, bad = {}, []
    for k, t in fields.items():
        v = out.get(k)
        if v is None: res[k] = None; continue
        ok = None
        if t == 'int':
            if isinstance(v, int) and not isinstance(v, bool): ok = v
            elif isinstance(v, float) and v.is_integer(): ok = int(v)
        elif t == 'float':
            if isinstance(v, (int, float)) and not isinstance(v, bool): ok = v
        elif t == 'bool':
            if isinstance(v, bool): ok = v
        elif t == 'str':
            if isinstance(v, str) and v.strip(): ok = v
        elif t == 'date':
            if isinstance(v, str) and _DATE.match(v):
                try: datetime.date.fromisoformat(v); ok = v
                except ValueError: pass
        if ok is None: bad.append(f'{k}: expected {t}, got {type(v).__name__} {str(v)[:40]!r}')
        res[k] = ok
    return res, '; '.join(bad)


_NUMTOK = re.compile(r"\d(?:[\d,._']*\d)?")


def _digits(s: str) -> str: return re.sub(r'\D', '', s)


def digits_ok(value: Any, text: str) -> bool:
    """The digits of `value` are the digits of one number written in `text` (leading zeros ignored; for a float,
    trailing zeros after the point too)."""
    if isinstance(value, bool): return True
    if isinstance(value, int): vd, is_float = str(abs(value)), False
    else:
        s = format(Decimal(repr(float(value))), 'f')
        is_float = '.' in s
        vd = _digits(s.rstrip('0').rstrip('.') if is_float else s)
    vd = vd.lstrip('0') or '0'
    for tok in _NUMTOK.findall(text):
        td = _digits(tok).lstrip('0') or '0'
        if td == vd: return True
        if is_float and (td.rstrip('0') or '0') == (vd.rstrip('0') or '0'): return True
    return False


def overlaps(outputs: Dict[str, Optional[dict]], partner: Sequence[Any]) -> Dict[str, float]:
    """Over the distinct source values: raw overlap with the partner, and the canonical's exact / key_norm overlap."""
    praw = {str(v) for v in partner if v is not None}
    pnorm = {key_norm(v) for v in partner if v is not None} - {''}
    vals = list(outputs)
    n = max(1, len(vals))
    canon = [(outputs[v] or {}).get('canonical') for v in vals]
    return {'raw': sum(1 for v in vals if v in praw) / n,
            'source_norm': sum(1 for v in vals if key_norm(v) and key_norm(v) in pnorm) / n,
            'canonical_exact': sum(1 for c in canon if c is not None and str(c) in praw) / n,
            'canonical_norm': sum(1 for c in canon if c is not None and key_norm(c) and key_norm(c) in pnorm) / n}


def _judge_one(llm, c: Candidate, value: str, out: dict, partner_sample: Sequence[str],
               fields: Optional[Dict[str, str]] = None) -> Tuple[bool, str]:
    p = '.'.join(c.partner) if c.partner else ''
    task = JUDGE_TASK[c.kind].format(partner=p, psample=json.dumps(list(partner_sample)[:10], ensure_ascii=False))
    prompt = JUDGE.format(column=c.column, table=c.table, task=task, value=_show(value, JUDGE_CHARS),
                          output=json.dumps(out, ensure_ascii=False), fields=json.dumps(fields or {}))
    try: r = llm.json(prompt, max_tokens=2000, tag='der.judge')
    except Exception as e:
        if type(e).__name__ == 'BudgetExceeded': raise
        return False, f'judge error: {type(e).__name__}'
    if not isinstance(r, dict): return False, 'judge reply was not an object'
    return r.get('correct') is True, str(r.get('reason') or '')[:300]


def _fmt_rows(rows: List[Tuple[str, Any, str]]) -> str:
    return '\n'.join(f'- {json.dumps(_show(v, 300), ensure_ascii=False)} -> {json.dumps(o, ensure_ascii=False)}: {why}'
                     for v, o, why in rows)


def search_reader(c: Candidate, values: List[str], description: str, llm, rounds: int = 3, *,
                  partner_values: Optional[Sequence[Any]] = None, dbkind: str = '', seed: int = 0,
                  log: Optional[list] = None, judge_n: int = N_JUDGE, workers: int = 8,
                  timeout_s: float = 120) -> Optional[Reader]:
    """Search a reader for column `c` over its row values (duplicates weight coverage by rows). None when no round
    passes; each round's outcome is appended to `log`."""
    log = log if log is not None else []
    rows = [str(v) for v in values if v is not None and str(v).strip()]
    if not rows: return None
    counts = Counter(rows); distinct = list(counts)
    rng = random.Random(f'{seed}:{c.ref}:{c.kind}')
    samples = rng.sample(distinct, min(N_SAMPLE, len(distinct)))
    pdist = list(dict.fromkeys(str(v) for v in (partner_values or []) if v is not None))
    psample = random.Random(f'{seed}:partner:{c.ref}').sample(pdist, min(10, len(pdist))) if pdist else []
    messages = [{'role': 'user', 'content': write_prompt(c, samples, description, dbkind, psample)}]
    for rnd in range(1, rounds + 1):
        reply = llm.chat(messages, max_tokens=8000, effort='medium', tag='der.write')
        messages.append({'role': 'assistant', 'content': reply})
        src, fields, err = parse_reader(reply)
        rec: Dict[str, Any] = {'round': rnd}
        if c.kind == 'join_key' and fields is not None and set(fields) != {'canonical'}:
            src, err = None, 'a join-key reader must have FIELDS = {"canonical": "str"}'
        if src is None:
            rec.update(passed=False, reason=err); log.append(rec)
            messages.append({'role': 'user', 'content': f'Your reply for column "{c.column}" could not be used: {err}. Reply with the whole module '
                                                        'in one ```python code block.'})
            continue
        raw = run_reader(src, distinct, timeout_s=timeout_s)
        outputs: Dict[str, Optional[dict]] = {}
        failing: List[Tuple[str, Any, str]] = []
        nulls: List[Tuple[str, Any, str]] = []
        covered = num_rows = digit_fail_rows = 0
        for v, o in zip(distinct, raw):
            t, why = typed(o, fields)
            outputs[v] = t
            if t is not None and all(t[k] is not None for k in fields): covered += counts[v]
            elif len(nulls) < 200: nulls.append((v, o, why or 'a field is null (coverage counts rows with every field)'))
            if t is None: continue
            nums = [(k, t[k]) for k, ty in fields.items() if ty in ('int', 'float') and t[k] is not None]
            if nums:
                num_rows += counts[v]
                bad = [k for k, x in nums if not digits_ok(x, v)]
                if bad:
                    digit_fail_rows += counts[v]
                    failing.append((v, o, 'digit check: ' + ', '.join(f'{k}={t[k]}' for k in bad) +
                                    ' is not a number written in the value (all digits of the written number are needed)'))
        coverage = covered / len(rows)
        digit_fail = digit_fail_rows / num_rows if num_rows else 0.0
        rec.update(fields=fields, coverage=round(coverage, 4), numeric_rows=num_rows, digit_fail_rows=digit_fail_rows)
        problems = []
        if coverage < MIN_COVERAGE: problems.append(f'coverage {coverage:.1%} < {MIN_COVERAGE:.0%}')
        if digit_fail > MAX_DIGIT_FAIL: problems.append(f'digit check failed on {digit_fail:.1%} of numeric rows')
        ov = None
        if c.kind == 'join_key':
            ov = overlaps(outputs, partner_values or [])
            rec['overlap'] = {k: round(x, 4) for k, x in ov.items()}
            canon = [o.get('canonical') for o in outputs.values() if o and o.get('canonical') is not None]
            if canon:   # a canonicalizer keeps entities apart: not a constant or a handful of keys for many values
                top = Counter(canon).most_common(1)[0][1] / len(canon)
                rec['canonical_distinct_ratio'] = round(len(set(canon)) / len(canon), 4); rec['canonical_top_share'] = round(top, 4)
                if len(canon) >= 10 and (len(set(canon)) < MIN_DISTINCT_RATIO * len(canon) or top > MAX_TOP_SHARE):
                    problems.append(f'canonical keys are not distinct enough ({len(set(canon))} distinct for {len(canon)} values; '
                                    f'the most common covers {top:.0%}): different entities must keep different keys')
            # exact: the README tells the agent to join keymap.canonical = partner by equality, and every key
            # candidate already gains >= 10 points under key_norm, so a normalized gate would pass an identity reader
            if ov['canonical_exact'] - ov['raw'] < KEY_RISE:
                problems.append(f"exact overlap of canonical with {'.'.join(c.partner)} is {ov['canonical_exact']:.1%}, "
                                f"not >= 10 points above the raw overlap {ov['raw']:.1%} (canonical must equal a partner value exactly)")
                pset = set(pdist)
                failing += [(v, outputs[v], 'canonical does not equal any partner key exactly')
                            for v in distinct if outputs[v] and str(outputs[v].get('canonical')) not in pset][:N_FEEDBACK]
        if problems:
            show = (failing + random.Random(rnd).sample(nulls, min(len(nulls), N_FEEDBACK)))[:N_FEEDBACK]
            rec.update(passed=False, reason='; '.join(problems)); log.append(rec)
            messages.append({'role': 'user', 'content': FEEDBACK.format(column=c.column, summary='; '.join(problems), n=N_FEEDBACK, rows=_fmt_rows(show))})
            continue
        judged_vals = [v for v in distinct if outputs[v] is not None]
        jr = random.Random(f'{seed}:judge:{c.ref}:{rnd}')
        pick = jr.sample(judged_vals, min(judge_n, len(judged_vals)))
        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            verdicts = list(ex.map(lambda v: _judge_one(llm, c, v, outputs[v], psample, fields), pick))
        good = sum(1 for ok, _ in verdicts if ok)
        precision = good / len(pick) if pick else 0.0
        wrong = [(v, outputs[v], why) for v, (ok, why) in zip(pick, verdicts) if not ok]
        rec.update(judged=len(pick), judged_correct=good, precision=round(precision, 4),
                   wrong=[{'value': _show(v, 300), 'output': o, 'reason': why} for v, o, why in wrong])
        if precision >= MIN_PRECISION:
            rec['passed'] = True; log.append(rec)
            checks = {'coverage': coverage, 'precision': precision, 'judged': len(pick), 'judged_correct': good,
                      'numeric_rows': num_rows, 'digit_fail_rows': digit_fail_rows, 'rows': len(rows), 'distinct': len(distinct)}
            if ov: checks['overlap'] = ov
            return Reader(src, fields, round(coverage, 4), round(precision, 4), rnd, outputs, checks)
        rec.update(passed=False, reason=f'judged precision {precision:.1%} < {MIN_PRECISION:.0%}'); log.append(rec)
        messages.append({'role': 'user', 'content': FEEDBACK.format(column=c.column, summary=rec['reason'], n=N_FEEDBACK, rows=_fmt_rows(wrong[:N_FEEDBACK]))})
    return None
