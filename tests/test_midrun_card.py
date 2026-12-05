"""Mid-run intent checks, Task 1: card builder and MongoDB field listing (synthetic data only)."""
import json, sqlite3, sys
from pathlib import Path

from dabcheck.llm import MockLLM
from dabcheck.sqlverify.schema import Schema, Table, Column, render_schema
from dabcheck.midrun.card import CARD_KEYS, build_card, build_all, empty_card, validate_card
from dabcheck.midrun.mongo_schema import mongo_fields

SCHEMA = {'shop': Schema(dialect='sqlite').add(Table('orders', [Column('id', 'INTEGER'), Column('created_at', 'TEXT'),
                                                               Column('shipped_at', 'TEXT'), Column('total', 'REAL')]))}
GOOD = {
    'candidates': {'event_date_field': ['orders.created_at', 'orders.shipped_at']},
    'population': 'orders', 'filters': [], 'event_date_field': 'orders.shipped_at',
    'time_window': {'start': '2020-03-01', 'end': '2020-03-31', 'end_inclusive': True},
    'as_of_logic': None, 'aggregate': 'sum of total', 'denominator': None, 'group_by': [],
    'ranking': {'metric': None, 'direction': None, 'limit': None}, 'output': ['total'],
    'forks': [{'field': 'event_date_field',
               'options': [{'reading': 'order placed', 'columns': ['orders.created_at']},
                           {'reading': 'order shipped', 'columns': ['orders.shipped_at']}],
               'preferred': 'order shipped', 'reason': 'the question says shipped'}],
}


def test_build_card_has_all_keys_and_forks():
    card = build_card('Total value shipped in March 2020?', 'A shop database.', SCHEMA, MockLLM(responses=[json.dumps(GOOD)]))
    assert set(CARD_KEYS) <= card.keys()
    assert card['status'] == 'ok'
    assert card['forks'][0]['preferred'] in [o['reading'] for o in card['forks'][0]['options']]
    assert validate_card(card) == []


def test_validate_card_flags_bad_fork():
    bad = dict(GOOD, forks=[{'field': 'event_date_field', 'options': [{'reading': 'a', 'columns': ['x']}], 'preferred': 'zzz', 'reason': ''}])
    assert validate_card(bad)
    assert validate_card({'population': 'x'})   # missing keys


def test_empty_card():
    c = empty_card('build_failed')
    assert c['status'] == 'empty' and c['reason'] == 'build_failed' and set(CARD_KEYS) <= c.keys()


def _dataset(root: Path, name='toy', q=1):
    d = root / f'query_{name}'
    (d / f'query{q}').mkdir(parents=True)
    (d / f'query{q}' / 'query.json').write_text(json.dumps('How many orders shipped in March 2020?'))
    (d / 'db_description.txt').write_text('A toy shop.')
    (d / 'db_description_withhint.txt').write_text('Dates are ISO strings.')
    con = sqlite3.connect(d / 'shop.db'); con.execute('CREATE TABLE orders (id INTEGER, created_at TEXT, shipped_at TEXT)'); con.commit(); con.close()
    (d / 'db_config.yaml').write_text('db_clients:\n  shop:\n    db_type: sqlite\n    db_path: shop.db\n')
    return name


def test_build_card_invalid_json_retries_then_empty(tmp_path):
    ds = _dataset(tmp_path / 'root')
    llm = MockLLM(responses=['not json'] * 3)
    out = tmp_path / 'cards'
    manifest = build_all(tmp_path / 'root', out, llm, [(ds, 1)], retries=2)
    card = json.loads((out / ds / 'query1.json').read_text())
    assert card['status'] == 'empty'
    assert llm.usage.calls == 3
    m = json.loads((out / 'MANIFEST.json').read_text())
    assert m['cards'][f'{ds}/1']['status'] == 'empty' and len(m['cards'][f'{ds}/1']['sha256']) == 64
    assert 'cost_usd' in m and manifest == m


def test_build_all_ok_and_uses_prompt_strings(tmp_path):
    ds = _dataset(tmp_path / 'root')
    llm = MockLLM(responses=[json.dumps(GOOD)])
    build_all(tmp_path / 'root', tmp_path / 'cards', llm, [(ds, 1)])
    card = json.loads((tmp_path / 'cards' / ds / 'query1.json').read_text())
    assert card['status'] == 'ok'
    user = llm.log[0]['user']
    assert 'How many orders shipped in March 2020?' in user and 'A toy shop.' in user and 'Dates are ISO strings.' in user
    assert 'shipped_at' in user


def test_question_strings_match_codex_prompt(tmp_path):
    from dabcheck.midrun.card import question_and_description
    ds = _dataset(tmp_path / 'root')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'codex104'))
    try:
        import run as codex_run
    finally:
        sys.path.pop(0)
    q, desc = question_and_description(tmp_path / 'root', ds, 1)
    assert codex_run.prompt(tmp_path / 'root', ds, 1) == 'QUERY:\n' + q + '\n\nDATABASE DESCRIPTION:\n' + desc


def test_prompt_lists_columns_before_choosing():
    llm = MockLLM(responses=[json.dumps(GOOD)])
    build_card('q?', 'desc', SCHEMA, llm, mongo={'events': ['_id', 'ts', 'user.name']})
    prompt = llm.log[0]['user'] + llm.log[0]['system']
    assert 'list every schema column that could fill' in prompt
    assert render_schema(SCHEMA['shop']) in prompt
    assert 'user.name' in prompt and 'JSON' in prompt


def test_mongo_fields_reads_bson(tmp_path):
    import bson
    d = tmp_path / 'query_toy'
    dump = d / 'dump' / 'toydb'; dump.mkdir(parents=True)
    with open(dump / 'events.bson', 'wb') as f:
        f.write(bson.encode({'_id': 1, 'ts': '2021-01-01', 'user': {'name': 'a', 'tags': [{'k': 1}]}}))
        f.write(bson.encode({'_id': 2, 'extra': True}))
    (d / 'db_config.yaml').write_text('db_clients:\n  m:\n    db_type: mongo\n    db_name: toydb\n    dump_folder: dump\n')
    fields = mongo_fields(tmp_path, 'toy')
    assert fields == {'events': sorted(['_id', 'ts', 'user', 'user.name', 'user.tags', 'user.tags.k', 'extra'])}


def test_build_all_merges_manifest(tmp_path):
    root = tmp_path / 'root'
    _dataset(root, 'dev', 1); _dataset(root, 'held', 1)
    out = tmp_path / 'cards'
    build_all(root, out, MockLLM(responses=[json.dumps(GOOD)]), [('dev', 1)])
    first = json.loads((out / 'MANIFEST.json').read_text())
    llm = MockLLM(responses=[json.dumps(GOOD)])
    m = build_all(root, out, llm, [('dev', 1), ('held', 1)])          # dev is kept, not rebuilt
    assert llm.usage.calls == 1 and set(m['cards']) == {'dev/1', 'held/1'}
    assert m['cards']['dev/1'] == first['cards']['dev/1']
    assert json.loads((out / 'MANIFEST.json').read_text()) == m
    llm = MockLLM(responses=['not json'] * 3)
    m = build_all(root, out, llm, [('dev', 1)], force=True)           # force rebuilds
    assert llm.usage.calls == 3 and m['cards']['dev/1']['status'] == 'empty' and 'held/1' in m['cards']
