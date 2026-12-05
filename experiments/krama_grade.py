"""Grader for KramaBench tasks answered in free text (used by the validate.py that experiments/kramabench_live.py writes).

KramaBench scores a structured answer per answer type (benchmark/metrics.py of its repository). Our sessions end with a
free-text answer, so grading has two steps:
  1. EXTRACT_MODEL reads the question and the answer text and returns the final answer as a number, a short text or a
     list. It never sees the ground truth.
  2. The extracted value is compared with the ground truth by KramaBench's rule for the answer type:
       numeric_exact       equal, or |difference| < 1e-4 of the larger magnitude when either is a float (metric `success`)
       numeric_approximate score 1 / (1 + relative error) (metric `rae_score`); passed when the relative error is <= 5%
       string_exact        equal after normalising case, spaces and punctuation; otherwise the paraphrase judge
       string_approximate  the paraphrase judge (metric `llm_paraphrase`, here JUDGE_MODEL)
       list_exact          F1 over items, numbers within 1e-6 relative, texts equal after normalising; passed when F1 = 1
       list_approximate    the same with numbers within 1%
grade() returns (passed, reason); the reason carries the extracted value and the score, so a KramaBench-style mean
score can be computed from the result files. LLM replies are cached, so regrading an answer gives the same grade.
"""
from __future__ import annotations
import json, os, re, sys, unicodedata
from pathlib import Path

PROJECT = Path(os.environ.get('KRAMA_PROJECT', Path.home() / 'llm-data-agent-benchmark'))
CACHE = Path(os.environ.get('KRAMA_GRADE_CACHE', Path(__file__).resolve().parent / 'grade-cache'))
EXTRACT_MODEL = JUDGE_MODEL = 'claude-haiku-5-5'
PASS_RAE = 0.05

EXTRACT = '''Below are a question and the answer text a data analyst wrote for it. Extract the FINAL ANSWER the text gives, as {kind}.
- Take the value the text presents as its answer, not intermediate values, alternatives it rejects, or row counts.
- A number: write it as a plain JSON number in the unit the question asks for, without thousands separators, currency or percent signs; expand words such as "million". Keep every digit the text gives.
- A text: the name or value only, without explanation.
- A list: a JSON array of the items, each a number or a short text, in the order the text gives them.
- If the text gives no final answer (it says it cannot answer, or is empty), use null.
Reply with JSON only: {{"answer": ...}}'''
KIND = {'numeric_exact': 'one number', 'numeric_approximate': 'one number', 'string_exact': 'one short text (for a yes/no question: "True" or "False" style words as the text gives them)',
        'string_approximate': 'one text (a name or a sentence)', 'list_exact': 'a list', 'list_approximate': 'a list'}
JUDGE = '''A question, the reference answer and a candidate answer are below. Does the candidate give the same answer as the reference?
Same means: the same entity, value or statement. Differences of wording, abbreviation, case, an added qualifier or extra detail do not matter; Yes/True and No/False are the same pairs. A different entity, value or conclusion is not the same.
Reply with JSON only: {"same": true or false}'''


def _llm():
    sys.path.insert(0, str(PROJECT))
    from dabcheck.llm import LLM
    key = os.environ.get('ANTHROPIC_API_KEY', '').strip()
    if not key:
        key = next(l.split('=', 1)[1].strip().strip('"\'') for l in (PROJECT / '.env').read_text().splitlines() if l.startswith('ANTHROPIC_API_KEY='))
    return LLM(model=EXTRACT_MODEL, cheap_model=EXTRACT_MODEL, api_key=key, allowed_models={EXTRACT_MODEL}, budget_usd=0.2, cache_dir=CACHE)


def norm(s) -> str:
    s = unicodedata.normalize('NFKD', str(s)).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9.\-+ ]+', ' ', s)).strip().strip('.')


def num(v):
    if isinstance(v, bool): return None
    if isinstance(v, (int, float)): return v
    s = str(v).strip().replace(',', '').replace('$', '').rstrip('%').strip()
    try: return int(s)
    except ValueError: pass
    try: return float(s)
    except ValueError: return None


def success(p, t) -> bool:
    """benchmark/metrics.py: Success, numeric branch."""
    if p == t: return True
    if isinstance(p, float) or isinstance(t, float):
        if t == 0: return abs(p) < 1e-6
        d = abs(p - t)
        return d / abs(t) < 1e-6 or d < 1e-6 or d < max(abs(p), abs(t)) * 1e-4
    return False


def item_match(p, t, tol: float) -> bool:
    if isinstance(t, (int, float)) and not isinstance(t, bool):
        pn = num(p)
        return pn is not None and abs(pn - t) / max(abs(t), 1e-12) <= tol
    return norm(p) == norm(t)


def f1(pred: list, target: list, tol: float) -> float:
    if not target or not pred: return 0.0
    used, hit = set(), 0
    for t in target:
        for j, p in enumerate(pred):
            if j not in used and item_match(p, t, tol): used.add(j); hit += 1; break
    rec, prec = hit / len(target), len(used) / len(pred)
    return 0.0 if hit == 0 else 2 * prec * rec / (prec + rec)


def grade(answer: str, task: dict, question: str):
    kind, target = task['answer_type'], task['answer']
    text = (answer or '').strip()
    if not text: return False, 'score=0 empty answer'
    if len(text) > 9000: text = text[:3000] + '\n[...]\n' + text[-6000:]
    llm = _llm()
    r = llm.json(f'QUESTION:\n{question}\n\nANSWER TEXT:\n{text}\n\n' + EXTRACT.format(kind=KIND[kind]), max_tokens=1500, tag=f"kgrade:{task['id']}", retries=3) or {}
    got = r.get('answer')
    show = json.dumps(got, ensure_ascii=False)[:160]
    if got is None: return False, 'score=0 no final answer extracted'
    if kind.startswith('numeric'):
        p, t = num(got), num(target)
        if p is None: return False, f'score=0 extracted={show} is not a number'
        if kind == 'numeric_exact':
            ok = success(p, t); return ok, f'score={int(ok)} extracted={show}'
        rae = abs(p - t) / abs(t) if t else abs(p)
        return rae <= PASS_RAE, f'score={1 / (1 + rae):.4f} extracted={show} relative_error={rae:.4g}'
    if kind.startswith('string'):
        if isinstance(got, list): got = ', '.join(map(str, got))
        if norm(got) == norm(target): return True, f'score=1 extracted={show}'
        j = llm.json(f'QUESTION:\n{question}\n\nREFERENCE ANSWER:\n{target}\n\nCANDIDATE ANSWER:\n{got}\n\n{JUDGE}', max_tokens=200, tag=f"kjudge:{task['id']}", retries=3) or {}
        ok = j.get('same') is True
        return ok, f'score={int(ok)} extracted={show} judged'
    pred = got if isinstance(got, list) else [got]
    s = f1(pred, list(target), 0.01 if kind == 'list_approximate' else 1e-6)
    return s >= 0.999, f'score={s:.4f} extracted={show}'
