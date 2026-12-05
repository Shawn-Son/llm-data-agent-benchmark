"""Do the attempts at a question give the same final answer? Judged from the answers alone (no grades, no ground truth).

    python experiments/answer_agreement.py [--runs runs-derived/probe-silent] [--trials 1 2 3]

Per question, JUDGE_MODEL reads the question and the attempts' answers and groups the attempts whose final answers are
the same (same values and entities; wording, explanation and extra detail do not count). An attempt without a final
answer is a group of its own. Writes results/answer_agreement_<name>.json: {"dataset:q": {"groups": [["A","B"],["C"]],
"final": {...}}}. Used as the disagreement trigger of experiments/exp_adjudicate.py.
"""
from __future__ import annotations
import argparse, concurrent.futures, json, os, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dabcheck.llm import LLM

LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()
DAB = Path(os.environ.get('DAB_ROOT', Path.home() / 'DataAgentBench')).resolve()
JUDGE_MODEL = 'claude-haiku-5-5'
ASK = '''Group the attempts that give the SAME FINAL ANSWER to the question.
- Compare only what answers the question: the values, names or list it asks for. Ignore wording, explanations, caveats and extra detail.
- Numbers are the same when they agree at the precision the question asks for (or to 3 significant figures when it names none). Lists are the same when they hold the same items.
- An attempt that gives no final answer (it says it cannot answer, or is empty) is a group of its own.
Reply with JSON only: {"final": {"A": "the final answer of A in a few words", "B": "...", "C": "..."}, "groups": [["A", "B"], ["C"]]}'''


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--runs', default='runs-derived/probe-silent'); ap.add_argument('--trials', nargs='*', type=int, default=[1, 2, 3])
    ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--name', default='', help='name of the output file (default: from --runs and --trials); set it for another benchmark root')
    a = ap.parse_args()
    key = next(l.split('=', 1)[1].strip() for l in (HERE.parent / '.env').read_text().splitlines() if l.startswith('ANTHROPIC_API_KEY='))
    llm = LLM(model=JUDGE_MODEL, cheap_model=JUDGE_MODEL, api_key=key, allowed_models={JUDGE_MODEL}, budget_usd=1.0, cache_dir=LIVE / 'notes-cache')
    root = LIVE / a.runs
    jobs = sorted({(p.parts[-4], int(p.parts[-3][5:])) for p in root.glob('*/query*/trial*/answer.txt')})

    def judge(job):
        ds, q = job
        v = json.loads((DAB / f'query_{ds}' / f'query{q}' / 'query.json').read_text()); question = (v if isinstance(v, str) else v['query']).strip()
        names = 'ABCDEFGH'[:len(a.trials)]
        answers = {n: ((root / ds / f'query{q}' / f'trial{t}' / 'answer.txt').read_text(errors='replace').strip()[:2500]
                       if (root / ds / f'query{q}' / f'trial{t}' / 'answer.txt').exists() else '') for n, t in zip(names, a.trials)}
        user = f'QUESTION:\n{question}\n\n' + '\n\n'.join(f'ATTEMPT {n}:\n{x or "(empty)"}' for n, x in answers.items()) + '\n\n' + ASK
        try: r = llm.json(user, max_tokens=1500, tag=f'agree:{ds}:{q}') or {}
        except Exception as e: r = {'error': f'{type(e).__name__}: {e}'[:120]}
        groups = [g for g in r.get('groups') or [] if isinstance(g, list) and g]
        return f'{ds}:{q}', {'groups': groups, 'final': r.get('final') or {}, 'error': r.get('error')}

    with concurrent.futures.ThreadPoolExecutor(a.workers) as pool: out = dict(pool.map(judge, jobs))
    name = a.name or a.runs.replace('/', '_') + ('' if a.trials == [1, 2, 3] else '_t' + ''.join(map(str, a.trials)))
    (HERE / 'results' / f'answer_agreement_{name}.json').write_text(json.dumps(out, indent=1))
    one = sum(1 for v in out.values() if len(v['groups']) == 1)
    print(f"{len(out)} questions: all attempts agree on {one}, disagree on {len(out) - one}; errors {sum(1 for v in out.values() if v['error'])}; ${llm.usage.cost_usd:.2f}")


if __name__ == '__main__':
    main()
