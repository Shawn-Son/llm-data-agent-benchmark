"""KramaBench as a benchmark root for experiments/live_probe.py (the same sessions, hooks and pipeline as on DAB).

    python experiments/kramabench_live.py --repo <Kramabench clone> --root <dir made by kramabench_adapter.py>

Adds to each <root>/query_<domain>/ (which already holds the SQLite copy of the tabular files):
  query_dataset/files/        the domain's data lake as in the repository (hard links), which the agent works from
  db_description.txt          what the agent is told: where the files are, and that the SQLite copy is a convenience
  db_description_withhint.txt empty (KramaBench gives no hints)
  query<N>/query.json         the task's question (N numbers the tasks of the domain in workload order)
  query<N>/task.json          id, answer type and ground truth; read only by the grader, outside the jail
  query<N>/validate.py        calls experiments/krama_grade.py (copied to <root>/krama_grade.py)
and <root>/krama_tasks.json: per (domain, N) the KramaBench id, answer type and whether DataAgentBench's `krama`
dataset asks the same question (those tasks are marked so that they can be left out of a held-out count).
Run sessions with DAB_ROOT=<root>, a DAB_LIVE of its own, and DAB_HIDE naming every folder that holds this repository's
clone or other benchmarks' answers.
"""
from __future__ import annotations
import argparse, json, os, re, shutil, subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOMAINS = ('archeology', 'astronomy', 'biomedical', 'environment', 'legal', 'wildfire')
VALIDATE = '''import json
from pathlib import Path
import krama_grade


def validate(answer):
    here = Path(__file__).resolve().parent
    return krama_grade.grade(answer, json.loads((here / 'task.json').read_text()), json.loads((here / 'query.json').read_text()))
'''
words = lambda s: ' '.join(re.findall(r'[a-z0-9]+', s.lower()))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--repo', required=True); ap.add_argument('--root', required=True)
    ap.add_argument('--dab', default=os.environ.get('DAB_ROOT', str(Path.home() / 'DataAgentBench')))
    a = ap.parse_args()
    repo, root = Path(a.repo).resolve(), Path(a.root).resolve()
    dab_q = set()
    for p in Path(a.dab).resolve().glob('query_krama/query*/query.json'):
        v = json.loads(p.read_text()); dab_q.add(words(v if isinstance(v, str) else v['query'])[:160])
    shutil.copyfile(HERE / 'krama_grade.py', root / 'krama_grade.py')
    index = {}
    for dom in DOMAINS:
        d = root / f'query_{dom}'
        files = d / 'query_dataset' / 'files'
        if not files.exists():
            subprocess.run(['cp', '-al', str(repo / 'data' / dom), str(files)], check=True)
        tables = d / 'db_tables.txt'
        if not tables.exists(): shutil.copyfile(d / 'db_description.txt', tables)      # the adapter's table list, kept once
        listing = '\n'.join(l for l in tables.read_text().splitlines() if l.startswith('- '))
        n_files = sum(1 for p in files.rglob('*') if p.is_file())
        (d / 'db_description.txt').write_text(
            f'The {dom} data lake of KramaBench: {n_files} files under query_dataset/files/ (CSV, Excel, text and other formats). '
            'The question does not say which files it needs: list the folder and find them.\n'
            f'For convenience the CSV and Excel files are also loaded into the SQLite database query_dataset/{dom}.db, one table per '
            'file or sheet with every value kept as text; the files are the source, and files of other formats are only in the folder.\n'
            f'Tables of the SQLite copy (table: file, rows):\n{listing}\n')
        (d / 'db_description_withhint.txt').write_text('')
        for n, t in enumerate(json.loads((repo / 'workload' / f'{dom}.json').read_text()), 1):
            q = d / f'query{n}'; q.mkdir(exist_ok=True)
            (q / 'query.json').write_text(json.dumps(t['query']))
            (q / 'task.json').write_text(json.dumps({'id': t['id'], 'answer_type': t['answer_type'], 'answer': t['answer']}))
            (q / 'validate.py').write_text(VALIDATE)
            index[f'{dom}:{n}'] = {'id': t['id'], 'answer_type': t['answer_type'], 'in_dab': words(t['query'])[:160] in dab_q}
        print(f'{dom}: {n} tasks, {n_files} files', flush=True)
    (root / 'krama_tasks.json').write_text(json.dumps(index, indent=1))
    print(f"{len(index)} tasks; also asked by DataAgentBench's krama dataset: {sum(v['in_dab'] for v in index.values())}")


if __name__ == '__main__':
    main()
