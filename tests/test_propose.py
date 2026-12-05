import json, random

import pytest

from dabcheck import propose as pr
from dabcheck.llm import MockLLM


def _problem():
    rng = random.Random(5)
    ids = rng.sample(range(10000, 99999), 400)
    left = [f'#{i}' if i % 3 else f'KW{str(i)[::-1]}X' for i in ids]             # a third spelled reversed
    right = [str(i) for i in ids] + [str(i) for i in rng.sample(range(100000, 200000), 100)]
    return ids, pr.JoinProblem('orders.kw', 'keywords.id', left, right, baseline=lambda x: x.strip().lstrip('#'))


RIGHT = "def right(x):\n    return x.strip()"
GOOD = "def left(x):\n    x = x.strip().lstrip('#')\n    m = re.fullmatch(r'KW(\\d+)X', x)\n    return m.group(1)[::-1] if m else x"


def test_a_general_rule_is_accepted_and_reaches_keys_it_was_not_shown():
    ids, p = _problem()
    v = p.verify(GOOD, RIGHT)
    assert v.accepted, v.reasons
    assert v.matched_before == sum(1 for i in ids if i % 3) and v.matched_after == len(ids)
    assert v.unseen_gained == v.unseen_unmatched > 0


def test_a_table_of_the_shown_examples_is_rejected():
    ids, p = _problem()
    ex = p.examples_for_model()
    table = {v: v[2:-1][::-1] for v in ex['left_unmatched']}
    cheat = f"def left(x):\n    t = {json.dumps(table)}\n    x = x.strip().lstrip('#')\n    return t.get(x, x)"
    v = p.verify(cheat, RIGHT)
    assert not v.accepted and any('not shown' in r for r in v.reasons)
    assert all(pr._half(k) == 0 for k in ex['left_unmatched'])                      # the model sees one half only


def test_merging_everything_is_rejected():
    _, p = _problem()
    v = p.verify("def left(x):\n    return 'k'", "def right(x):\n    return 'k'")
    assert not v.accepted and any('merges' in r for r in v.reasons)


def test_breaking_matches_that_held_is_rejected():
    _, p = _problem()
    v = p.verify("def left(x):\n    m = re.fullmatch(r'KW(\\d+)X', x.strip())\n    return m.group(1)[::-1] if m else None", RIGHT)
    assert not v.accepted and any('breaks' in r for r in v.reasons)


@pytest.mark.parametrize('src', ["import os\ndef left(x):\n    return x", "def left(x):\n    return x.__class__",
                                 "def left(x):\n    return open('/etc/passwd').read()", "def left(x):\n    return eval(x)"])
def test_unsafe_code_is_not_run(src):
    with pytest.raises(pr.Rejected): pr.compile_fn(src, 'left')


def test_a_proposal_that_never_ends_is_stopped():
    with pytest.raises(pr.Rejected): pr.apply(pr.compile_fn("def left(x):\n    while True: pass", 'left'), ['a'], seconds=0.5)


def test_propose_join_retries_with_the_reasons_and_keeps_the_verified_proposal():
    _, p = _problem()
    replies = [json.dumps([{'why': 'everything is one key', 'left': "def left(x):\n    return 'k'", 'right': "def right(x):\n    return 'k'"}]),
               json.dumps([{'why': 'reversed digits inside KW..X', 'left': GOOD, 'right': RIGHT}])]
    llm = MockLLM(responses=replies)
    out = pr.propose_join(llm, p, model='mock')
    assert out['calls'] == 2 and out['accepted'] and out['accepted']['why'].startswith('reversed')
    assert 'merges' in llm.log[1]['user']                                         # the second ask carries the rejection
    assert 'orders.kw' in llm.log[0]['user'] and 'question' not in llm.log[0]['user'].lower()


def test_propose_decoder_feeds_back_training_failures_and_reports_test_only_at_the_end():
    train = [(f'id-{n}', str(n)) for n in range(40)] + [(f'rv~{str(n)[::-1]}', str(n)) for n in range(100, 140)]
    test = [(f'id-{n}', str(n)) for n in range(500, 520)] + [(f'rv~{str(n)[::-1]}', str(n)) for n in range(600, 620)]
    first = "def decode(x):\n    m = re.fullmatch(r'id-(\\d+)', x)\n    return m.group(1) if m else None"
    second = first.replace("return m.group(1) if m else None", "if m: return m.group(1)\n    m = re.fullmatch(r'rv~(\\d+)', x)\n    return m.group(1)[::-1] if m else None")
    llm = MockLLM(responses=[json.dumps({'why': 'a', 'decode': first}), json.dumps({'why': 'b', 'decode': second})])
    out = pr.propose_decoder(llm, train, test, model='mock', rounds=3)
    assert [r['train']['right'] for r in out['rounds']] == [40, 80]
    assert 'rv~' in llm.log[1]['user'] and 'got null' in llm.log[1]['user']          # the misses of round 1 are shown in round 2
    assert all(k not in ''.join(m['user'] for m in llm.log) for k, _ in test)        # test keys are never shown
    assert out['best']['test']['right'] == 40 and out['best']['test']['wrong'] == 0
