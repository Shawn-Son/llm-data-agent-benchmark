"""Where the gain comes from: the per-question scores of experiments/exp_final.py by dataset and by kind of split.

    python experiments/exp_breakdown.py --name dab --agreement results/answer_agreement_runs-derived_probe-silent.json
    python experiments/exp_breakdown.py --name krama --agreement results/answer_agreement_krama.json

Reads results/final_<name>_t123.json and the groups of the agreement judge. A question is "agree" when its three
answers fall in one group, "two against one" when the largest group has two, "three different" otherwise.
"Any attempt" is the share of questions where at least one of the three attempts is right: the limit of a method
that only chooses among them. Writes results/breakdown_<name>.md.
"""
from __future__ import annotations
import argparse, json
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
COLUMNS = ['one attempt', 'vote over 3', 'any attempt']


def kind(judged):
    sizes = sorted((len(g) for g in judged.get('groups') or [] if g), reverse=True)
    return 'agree' if len(sizes) == 1 else 'two against one' if sizes and sizes[0] == 2 else 'three different'


def table(title, groups, columns, split=None):
    out = [f'| {title} | questions |' + (' split |' if split else '') + ''.join(f' {c} |' for c in columns),
           '|---|---|' + ('---|' if split else '') + '---|' * len(columns)]
    for key, rows in groups.items():
        cells = ''.join(f' {sum(r[c] for r in rows) / len(rows):.3f} |' for c in columns)
        out.append(f'| {key} | {len(rows)} |' + (f' {split[key]} |' if split else '') + cells)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--name', default='dab'); ap.add_argument('--agreement', required=True)
    ap.add_argument('--adj', default='adjudication (high)')
    a = ap.parse_args()
    rows = json.loads((HERE / 'results' / f'final_{a.name}_t123.json').read_text())['rows']
    judged = json.loads((HERE / a.agreement).read_text())
    columns = COLUMNS[:2] + [a.adj] + COLUMNS[2:]
    by_set, by_kind, split = defaultdict(list), {k: [] for k in ('agree', 'two against one', 'three different')}, defaultdict(int)
    for key, row in rows.items():
        k = kind(judged[key])
        by_set[key.split(':')[0]].append(row); by_kind[k].append(row); split[key.split(':')[0]] += k != 'agree'
    by_set['all'] = list(rows.values()); split['all'] = sum(v for d, v in split.items() if d != 'all')
    wrong = sum(1 for key, row in rows.items() if kind(judged[key]) == 'agree' and row['one attempt'] < 0.5)
    out = [f'# Breakdown on {a.name}', '', f'{len(rows)} questions; the attempts disagree on {split["all"]}. '
           f'The three attempts agree and are wrong on {wrong} questions.', '']
    out += table('Dataset', dict(sorted(by_set.items(), key=lambda kv: (kv[0] == 'all', kv[0].lower()))), columns, split) + ['']
    out += table('Kind of split', {k: v for k, v in by_kind.items() if v}, columns)
    text = '\n'.join(out) + '\n'
    (HERE / 'results' / f'breakdown_{a.name}.md').write_text(text)
    print(text)


if __name__ == '__main__':
    main()
