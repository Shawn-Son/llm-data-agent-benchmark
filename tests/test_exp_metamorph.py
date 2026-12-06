"""The comparison of the metamorphic test: what counts as the same output, and which values of an answer are looked for."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'experiments'))
import exp_metamorph as E


def test_canon_folds_what_the_rewrite_changes():
    assert E.canon('March 03, 2016 at 03:45 AM') == E.canon('2016-03-03 03:45:00') == E.canon('03 Mar 2016, 03:45')
    assert E.canon('Closed ') == E.canon('closed')
    assert E.canon('total 1,234,567 rows') == 'total 1234567 rows'
    assert E.canon('count 41') != E.canon('count 14')


def test_answer_tokens_are_numbers_and_new_words():
    t = E.answer_tokens('The average rating is **3.50** over 117 reviews of Acme Diner.', 'What is the average rating of the reviews?')
    assert {'3.5', '117', 'acme', 'diner'} <= t
    assert 'average' not in t and 'rating' not in t          # words of the question say nothing about the answer


def test_inner_replays_commands_and_keeps_the_directory(tmp_path):
    import json
    work = tmp_path / 'work'; (work / 'sub').mkdir(parents=True)
    steps = [{'tool': 'Write', 'input': {'file_path': str(work / 'a.py'), 'content': 'print(6*7)'}},
             {'tool': 'Bash', 'input': {'command': 'cd sub && python3 ../a.py'}},
             {'tool': 'Edit', 'input': {'file_path': str(work / 'a.py'), 'old_string': '6*7', 'new_string': '6*8'}},
             {'tool': 'Bash', 'input': {'command': 'pwd; python3 ../a.py'}}]
    f = tmp_path / 'steps.jsonl'; f.write_text('\n'.join(json.dumps(s) for s in steps))
    E.inner(str(f), str(tmp_path / 'out'), str(work))
    assert (tmp_path / 'out' / '1.txt').read_text().strip() == '42'
    last = (tmp_path / 'out' / '3.txt').read_text().split()
    assert last[0].endswith('/work/sub') and last[1] == '48'
