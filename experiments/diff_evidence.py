"""Differential reports for the questions whose attempts disagree (input of the `adjdiff` condition of live_probe.py).

    python experiments/diff_evidence.py [--evidence runs-evid/evidence] [--trials 1 2 3] [--out diffs] [--name dab]
    DAB_LIVE=<other live root> DAB_ROOT=<other benchmark root> python experiments/diff_evidence.py --name krama

Per question, reads the evidence tables the `evidence` sessions wrote (<DAB_LIVE>/<--evidence>/<dataset>/query<N>/
trial<T>/work/evidence.csv: the rows attempt T's answer is computed from), lines them up and compares them with
dabcheck.diffwit, looks the separating rows up in the question's SQLite/DuckDB databases, and writes the report to
<DAB_LIVE>/<--out>/<dataset>/q<N>.md. Where all three tables share a row key it also writes the row-level vote
(the rows most attempts hold, with the values most of them give) to <DAB_LIVE>/<--consensus>/<dataset>/q<N>.csv. No grades and no ground truth are read. A summary of what the program could do per
question (rows, key, separating rows, value differences, raw records) goes to results/diff_evidence_<name>.json.
"""
from __future__ import annotations
import argparse, json, os, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from dabcheck import diffwit as D

LIVE = Path(os.environ.get('DAB_LIVE', Path.home() / 'dab-live')).resolve()


def databases(ds: str) -> dict:
    """{alias: path} of the SQLite and DuckDB files of the dataset as the sessions see them."""
    import yaml
    view = LIVE / 'data' / ds
    try: cfg = yaml.safe_load((view / 'db_config.yaml').read_text())['db_clients']
    except Exception: return {}
    out = {}
    for alias, c in cfg.items():
        p = view / str(c.get('db_path', ''))
        if c.get('db_type') in ('sqlite', 'duckdb') and p.is_file(): out[alias] = str(p.resolve())
    return out


def rerun_note(answer: str) -> str:
    """What the evidence session said about reproducing its attempt."""
    m = re.findall(r'(?i)\bNOT\s+REPRODUCED\b[^\n]{0,160}|\bREPRODUCED\b[^\n]{0,80}', answer or '')
    if not m: return 'the re-run did not say whether it reproduced the attempt'
    last = m[-1].strip().rstrip('.')
    return ('NOT REPRODUCED: its rows may not be the rows behind the attempt\'s answer (' + last[:200] + ')') if last.upper().startswith('NOT') else 'reproduced the attempt\'s answer'


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--evidence', default='runs-evid/evidence'); ap.add_argument('--trials', nargs='*', type=int, default=[1, 2, 3])
    ap.add_argument('--questions', nargs='*', default=[], help='DATASET:N ... (default: every question with evidence sessions)')
    ap.add_argument('--out', default='diffs'); ap.add_argument('--consensus', default='consensus', help='folder for the row-level vote: <dataset>/q<N>.csv'); ap.add_argument('--name', default='dab'); ap.add_argument('--no-sources', action='store_true')
    a = ap.parse_args()
    root = LIVE / a.evidence
    qs = a.questions or sorted({f'{p.parts[-3]}:{p.parts[-2][5:]}' for p in root.glob('*/query*/trial*')}, key=lambda s: (s.split(':')[0], int(s.split(':')[1])))
    summary = {}
    for spec in qs:
        ds, q = spec.split(':')
        tables, notes = [], {}
        for name, t in zip('ABCDEFGH', a.trials):
            f = root / ds / f'query{q}' / f'trial{t}'
            csvs = [f / 'work' / 'evidence.csv'] + sorted((f / 'work').glob('*.csv')) if (f / 'work').exists() else []
            src = next((c for c in csvs if c.is_file()), None)
            tables.append(D.read_table(name, src) if src else D.Table(name, [], [], 'no evidence file'))
            notes[name] = rerun_note((f / 'answer.txt').read_text(errors='replace')) if (f / 'answer.txt').exists() else 'no re-run'
        ds_ = D.compare(tables); d = ds_[0]
        text = D.report_all(ds_, databases=None if a.no_sources else databases(ds), notes=notes)
        out = LIVE / a.out / ds / f'q{q}.md'; out.parent.mkdir(parents=True, exist_ok=True); out.write_text(text + '\n')
        cons = D.consensus(d) if len(ds_) == 1 else None            # the row-level vote (condition `consensus`)
        cfile = LIVE / a.consensus / ds / f'q{q}.csv'
        if cons and cons[0].rows:
            cfile.parent.mkdir(parents=True, exist_ok=True); cfile.write_text(D.to_csv(cons[0]))
            (cfile.with_suffix('.json')).write_text(json.dumps(cons[1]))
        elif cfile.exists(): cfile.unlink()
        summary[spec] = {'rows': {t.name: len(t.rows) for t in tables}, 'reproduced': {n: v.startswith('reproduced') for n, v in notes.items()},
                         'aligned': d.key is not None, 'key': ({n: list(c) for n, c in d.key.columns.items()} if d.key else None),
                         'level': ('none' if d.key is None else 'values' if not d.key.exact else 'rows, all attempts' if len(d.tables) == sum(bool(t.rows) for t in tables) else 'rows, in pairs'),
                         'witnesses': sum(x.witnesses for x in ds_) if d.key else None, 'value_diffs': sum(len(x.value_diffs) for x in ds_) if d.key else None,
                         'patterns': {'+'.join(sorted(p)): len(k) for p, k in d.patterns.items()}, 'raw_records': 'RAW RECORDS' in text,
                         'consensus': (cons[1] if cons and cons[0].rows else None), 'problem': d.problem, 'chars': len(text)}
        s = summary[spec]
        print(f"{spec:28s} rows {'/'.join(str(s['rows'][n]) for n in sorted(s['rows']))}  level={s['level']}  separating={s['witnesses']}  value_diffs={s['value_diffs']}  raw={s['raw_records']}", flush=True)
    (HERE / 'results' / f'diff_evidence_{a.name}.json').write_text(json.dumps(summary, indent=1))
    n = len(summary); al = [s for s in summary.values() if s['aligned']]
    from collections import Counter
    print('levels:', dict(Counter(s['level'] for s in summary.values())))
    print(f"\n{n} questions: evidence for all attempts on {sum(all(v > 0 for v in s['rows'].values()) for s in summary.values())}, rows lined up on {len(al)}, "
          f"separating rows on {sum(bool(s['witnesses']) for s in al)}, value differences on {sum(bool(s['value_diffs']) for s in al)}, "
          f"either on {sum(bool(s['witnesses']) or bool(s['value_diffs']) for s in al)}, raw records found on {sum(s['raw_records'] for s in summary.values())}, "
          f"row-level vote written for {sum(bool(s['consensus']) for s in summary.values())}")


if __name__ == '__main__':
    main()
