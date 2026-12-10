"""Where Haiku's failures come from, with Sonnet as the reference: capability, shared reading, benchmark defect.

    python experiments/failure_taxonomy.py          # needs runs-derived/probe-silent (Haiku) and runs-sonnet/probe-silent

Per question, the pass rate of each model over its baseline (probe-silent) trials 1-3, with known grader defects
rescored (googlelocal q2: the documented 50-character window). A question Haiku fails in most trials is put in:
  benchmark   a defect found in the failure analysis (missing data, grader, ground-truth quirk): BENCHMARK below
  capability  Sonnet passes it in most trials: the knowledge is reachable from the prompt and the data
  shared      both models fail it and their failed answers agree (the same values): one reading both take
  open        both fail with different answers: read the sessions; the reading is recorded in MANUAL below
  beyond both read: neither model gets there (Sonnet gets closer); a capability gap for both
A session is 'abstained' when the answer says it gives no number (a loud failure, not a silent one).
Writes results/failure_taxonomy.{json,md}.
"""
from __future__ import annotations
import json, os, re, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dabcheck.stepcheck.check import answer_tokens

LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()
MODELS = {'haiku': LIVE / 'runs-derived' / 'probe-silent', 'sonnet': LIVE / 'runs-sonnet' / 'probe-silent'}
# found while reading sessions (experiments/results/live_derived_failures.md, live_small_validation.md)
BENCHMARK = {('usaspending', 1): 'amounts are prose in the data; the ground truth uses hidden amounts',
             ('usaspending', 2): 'amounts are prose in the data', ('usaspending', 5): 'amounts are prose in the data',
             ('usaspending', 9): 'amounts are prose in the data',
             ('usaspending', 8): 'amounts are prose in the data (2 of 32 awards say only "substantial"; Sonnet counts them in)',
             ('usaspending', 4): 'grader takes the last "agency:" match', ('usaspending', 6): 'ground truth keeps one trailing-comma name apart',
             ('googlelocal', 2): 'grader reads 10 characters after a name, documents 50 (rescored here)'}
# from reading the sessions of the 'open' questions (2026-12-01)
MANUAL = {('agnews', 3): ('benchmark', 'no category labels in the data; an exact answer (tol 0.01) needs the original AG News labels'),
          ('agnews', 2): ('benchmark', 'categories judged by the agent; Haiku t2 gave 16/111 as "14.4%" (GT 16/111), outside tol 1e-4'),
          ('GITHUB_REPOS', 1): ('shared', 'both read README.md from contents (105-138 files, 12-17%); GT counts 3 files'),
          ('civic_unstructured', 10): ('beyond both', 'statuses read by hand from agenda text, 0.56-0.77; the one Sonnet pass is "$0.686M"'),
          **{('cve', q): ('beyond both', 'keys in ~25 encodings: Haiku abstains, Sonnet decodes most and lands close')
             for q in (3, 4, 6, 8, 9, 10)}}
NOTES = ['', '## Notes from reading the sessions', '',
         '- Grader false passes (graded passed, no answer given): Haiku cve q9 t2 and q10 t2 (abstained; "8" and "5" appear in',
         '  the explanation), Sonnet agnews q4 t2, usaspending q4 t2, q7 t3 (abstained), civic_unstructured q10 t2 ("$0.686M"',
         '  matches 0.69). Left as graded in the pass rates above.',
         '- Sonnet reached the 30-minute limit in 6 cve sessions (empty answers, no cost recorded); one cve q10 session never',
         '  reached the API.',
         '- Sonnet is worse than Haiku on civic_unstructured q4 (0.00 vs 0.67) and crmarenapro q3 (0.33 vs 1.00).', '',
         '## The capability class, read session by session (Haiku failed, Sonnet passed)', '',
         '- music_brainz_20k q1: Haiku sums 4 of the 5 track records of the song, missing "GetMe Bodied" (track 5281). The',
         '  filter_values probe finds exactly that record in all 3 silent sessions; with the notice sent (runs-v2/v3 `probe`,',
         '  `probe-answer`) Haiku passes 10/10, silent 0/10. Solved by the method; the baseline does not show it.',
         '- DEPS_DEV_V1 q2: fork counts parsed from prose miss some phrasings (moment/moment or semantic-ui drop out). The',
         '  extract probe fires in 2 of 3 sessions; with derived tables (extracted fields) Haiku passes 10/10 (`derived`, `full`)',
         '  against 1/5 silent. Solved by the method.',
         "- imdb q6: \"name contains 'An'\" read case-insensitively (SQLite LIKE, or `.lower()` in Python) gives 17 credits",
         '  and another answer; the literal reading gives 3. Sonnet takes the literal reading 2 of 3 times. A reading fork',
         '  (case), not a capability gap; no probe tests it yet.',
         '- cve q1: the CVE key decoding of the beyond-both class; Sonnet decodes with KEV notes as labels.',
         '- civic_unstructured q6, crmarenapro q7 (a 365-day validity window: 367 days elapsed), krama q8 (patient id S016',
         '  vs the case number 358), bookreview q2 (English and category from prose; Haiku drops books): judgment and',
         '  reasoning depth in one question each; no common step to check.', '',
         '## The shared class, read against the data (both models fail with the same answer)', '',
         '- PANCANCER_ATLAS q1: two columns hold a histology: histological_type (3 names) and icd_o_3_histology (5 ICD-O',
         '  codes). The ground truth groups by the codes (log10(x+1) reproduces it); all 6 sessions group by the names, and',
         "  the question's square-bracket clause fits the names (only histological_type has '[Discrepancy]'). A column fork",
         '  in a GROUP BY, the same kind as the date-column fork of crmarenapro q12.',
         '- crmarenapro q2: the quote breaks two articles. It has PulseSim Pro without the bundle the "Mandatory Bundles"',
         '  article requires (the answer of all 6 sessions). The ground truth names "Volume-Based Discounts", whose',
         '  thresholds read $5 / $10 / $20 in the data; as written, the quote does not break it. A ground-truth problem.',
         '- crmarenapro q12: "April 2023" by CreatedDate (all sessions) or by the contract\'s CompanySignedDate (ground',
         '  truth): the date-column fork the probe already reports.',
         '- DEPS_DEV_V1 q1: the ground truth ranks dependency-path names (\'@dmrvos/infrajs>0.0.6>typescript\') as packages',
         '  and breaks a tie at 5th place; sessions that list those names and the tie still fail on the 5th row.',
         '- civic_unstructured q2-q7: funding names that are one project (FEMA / CalOES suffixes, a leading year, a typo)',
         "  and a report whose header date (2021-10-27) is three months before events its text reports as past (rid_0010);",
         '  the profile now states both (experiments/results/profile_rules_check.txt). Projects renamed between agendas',
         '  (matching project descriptions) are a third. The derived tables (experiments/derive_tables.py civic_unstructured)',
         '  give q2, q3, q7, q8, q10 exactly; q5 and q6 stay off (2023 agendas have no descriptions to show renames).',
         '- civic_unstructured q9: graded passed in all 6 sessions, which answer "no source qualifies"; the ground truth is',
         '  Public-Private Partnership, and the answers name it in their tables (a grader false pass).']
ABSTAIN = re.compile(r"(?i)\b(could not|couldn't|can't|cannot) (give|produce|compute|get|determine|answer)|not giving|not returning|don't have an answer")
GL2 = [('Elite Massage', 5.0), ('Angel-A Massage', 4.333333333333333), ('Aurora Massage', 4.178571428571429), ('J B Oriental Inc', 4.166666666666667)]


def rescore(ds, q, answer, passed):
    if (ds, q) != ('googlelocal', 2): return passed
    for name, s in GL2:
        i = answer.find(name)
        if i < 0 or not any(round(float(m), 2) == round(s, 2) for m in re.findall(r'(\d+\.\d+)', answer[i + len(name):i + len(name) + 50])): return False
    return True


def load(root: Path):
    out = defaultdict(list)
    for f in root.glob('*/query*/trial*/result.json'):
        ds, q, t = f.parts[-4], int(f.parts[-3][5:]), int(f.parts[-2][5:])
        if t > 3: continue
        r = json.loads(f.read_text())
        a = (f.parent / 'answer.txt').read_text() if (f.parent / 'answer.txt').exists() else ''
        out[(ds, q)].append({'passed': rescore(ds, q, a, bool(r.get('passed'))), 'answer': a,
                             'abstained': not a.strip() or bool(ABSTAIN.search(a[:300]))})
    return out


def agree(a: list, b: list) -> float:
    """Mean overlap of the values in two sets of failed answers (numbers and names)."""
    sims = []
    for x in a:
        for y in b:
            tx, ty = answer_tokens(x['answer']), answer_tokens(y['answer'])
            sims.append(len(tx & ty) / max(min(len(tx), len(ty)), 1))
    return sum(sims) / len(sims) if sims else 0.0


def main():
    data = {m: load(p) for m, p in MODELS.items()}
    keys = sorted(set(data['haiku']) | set(data['sonnet']))
    rows, counts = [], defaultdict(int)
    for k in keys:
        h, s = data['haiku'].get(k, []), data['sonnet'].get(k, [])
        hp = sum(x['passed'] for x in h) / len(h) if h else None
        sp = sum(x['passed'] for x in s) / len(s) if s else None
        if hp is None: continue
        if hp > 0.5: cls = 'haiku passes'
        elif k in BENCHMARK: cls = 'benchmark'
        elif sp is not None and sp > 0.5: cls = 'capability'
        elif sp is not None and agree([x for x in h if not x['passed']], [x for x in s if not x['passed']]) >= 0.5: cls = 'shared'
        else: cls = 'open'
        if cls == 'open' and k in MANUAL: cls = MANUAL[k][0]
        counts[cls] += 1
        rows.append({'dataset': k[0], 'query': k[1], 'haiku': round(hp, 2), 'sonnet': None if sp is None else round(sp, 2), 'class': cls,
                     'note': BENCHMARK.get(k) or MANUAL.get(k, ('', ''))[1],
                     'haiku_abstained': sum(x['abstained'] and not x['passed'] for x in h), 'haiku_failed': sum(not x['passed'] for x in h)})
    mean = lambda m: sum(r[m] for r in rows if r[m] is not None) / max(sum(1 for r in rows if r[m] is not None), 1)
    silent = {m: (sum(not x['passed'] and not x['abstained'] for v in data[m].values() for x in v),
                  sum(not x['passed'] and x['abstained'] for v in data[m].values() for x in v)) for m in data}
    (HERE / 'results' / 'failure_taxonomy.json').write_text(json.dumps({'counts': counts, 'rows': rows}, indent=1))
    md = ['# Haiku failures with Sonnet as reference (baseline, 3 trials each, grader defects rescored)', '',
          f"{len(rows)} questions. Mean pass@1: Haiku {mean('haiku'):.3f}, Sonnet {mean('sonnet'):.3f}.", '',
          'Failed sessions, answered (silent) vs abstained or empty (loud): ' +
          ', '.join(f'{m} {a} answered, {b} abstained' for m, (a, b) in silent.items()) + '.', '',
          '| Class | questions |', '|---|---|'] + [f'| {c} | {n} |' for c, n in sorted(counts.items(), key=lambda x: -x[1])] + \
         ['', '| Question | Haiku | Sonnet | class | Haiku abstained / failed | note |', '|---|---|---|---|---|---|'] + \
         [f"| {r['dataset']} q{r['query']} | {r['haiku']:.2f} | {'-' if r['sonnet'] is None else format(r['sonnet'], '.2f')} | {r['class']} | {r['haiku_abstained']}/{r['haiku_failed']} | {r['note']} |"
          for r in rows if r['class'] != 'haiku passes']
    (HERE / 'results' / 'failure_taxonomy.md').write_text('\n'.join(md + NOTES) + '\n')
    print(silent)
    print(dict(counts), f"Haiku {mean('haiku'):.3f} Sonnet {mean('sonnet'):.3f}")


if __name__ == '__main__':
    main()
