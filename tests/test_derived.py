"""DER, derived tables (final30 Task 8): profiling, reader search with checks on the data, the sandboxed reader run,
the derived.sqlite / README / MANIFEST build and the read-only staging. No API key, no network, no DAB data."""
import builtins, io, json, re, sqlite3, stat, time
from pathlib import Path

import pytest
import yaml

from dabcheck.dabdata import DABDataset
from dabcheck.llm import MockLLM
from dabcheck.derived import candidates, search_reader, run_reader, build_dataset, stage_derived
from dabcheck import methods

HINT = 'SECRET HINT: forks are the answer'


def _make_toy(root: Path) -> DABDataset:
    d = root / 'query_toy'; qd = d / 'query_dataset'; qd.mkdir(parents=True)
    con = sqlite3.connect(qd / 'a.db')
    con.execute('CREATE TABLE project_info (id INTEGER, Project_Information TEXT)')
    rows = [(1, 'project x has 30,522 forks and 1,204 stars')]
    rows += [(i, f'project p{i} has {1000 + 37 * i:,} forks and {2000 + 11 * i:,} stars') for i in range(2, 41)]
    con.executemany('INSERT INTO project_info VALUES (?, ?)', rows)
    con.execute('CREATE TABLE cve_entries (cve_id TEXT, severity TEXT)')
    con.executemany('INSERT INTO cve_entries VALUES (?, ?)', [(f'CVE-2021-{i:04d}', 'high') for i in range(1, 31)])
    con.commit(); con.close()
    con = sqlite3.connect(qd / 'b.db')
    con.execute('CREATE TABLE advisories (ref TEXT, note TEXT)')
    con.executemany('INSERT INTO advisories VALUES (?, ?)', [(f'cve_2021_{i:04d}', 'x') for i in range(1, 31)])
    con.commit(); con.close()
    cfg = {'db_clients': {'a_db': {'db_type': 'sqlite', 'db_path': 'query_dataset/a.db'},
                          'b_db': {'db_type': 'sqlite', 'db_path': 'query_dataset/b.db'}}}
    (d / 'db_config.yaml').write_text(yaml.safe_dump(cfg))
    (d / 'db_description.txt').write_text('Two databases about software projects and vulnerabilities.')
    (d / 'db_description_withhint.txt').write_text(HINT)
    (d / 'query1').mkdir(); (d / 'query1' / 'query.json').write_text('"How many forks?"')
    (d / 'query1' / 'ground_truth.csv').write_text('30522')
    return DABDataset(root, 'toy')


@pytest.fixture
def toy(tmp_path):
    return _make_toy(tmp_path / 'dab')


FORKS_OK = '''```python
import re
FIELDS = {"forks": "int", "stars": "int"}
def read(value: str) -> dict:
    f = re.search(r"([\\d,]+) forks", value); s = re.search(r"([\\d,]+) stars", value)
    return {"forks": int(f.group(1).replace(",", "")) if f else None,
            "stars": int(s.group(1).replace(",", "")) if s else None}
```'''

FORKS_TRUNC = '''```python
import re
FIELDS = {"forks": "int"}
def read(value: str) -> dict:
    f = re.search(r"(\\d+) forks", value)
    return {"forks": int(f.group(1)) if f else None}
```'''

KEY_OK = '''```python
FIELDS = {"canonical": "str"}
def read(value: str) -> dict:
    return {"canonical": value.lower().replace("-", "_")}
```'''


def _handler(forks_code):
    def h(user, system, tag):
        if tag == 'der.write':
            return forks_code if 'Project_Information' in user else KEY_OK
        if tag == 'der.judge':
            return json.dumps({'correct': True, 'reason': 'matches the text'})
        raise AssertionError(tag)
    return h


def test_profile_flags_number_in_text(toy):  # 'project x has 30,522 forks and 1,204 stars'
    assert ('project_info', 'Project_Information', 'number_in_text') in {(c.table, c.column, c.kind) for c in candidates(toy)}


def test_profile_flags_join_key(toy):        # 'CVE-2021-0001' vs 'cve_2021_0001' across two tables
    keys = [c for c in candidates(toy) if c.kind == 'join_key']
    pairs = {frozenset([(c.alias, c.table, c.column), tuple(c.partner)]) for c in keys}
    assert frozenset([('a_db', 'cve_entries', 'cve_id'), ('b_db', 'advisories', 'ref')]) in pairs
    assert len(keys) == len(pairs)          # one candidate per column pair, not one per direction
    # a numeric/short column is not a number-in-text candidate; severity is not a key
    assert not any(c.column in ('id', 'severity') for c in candidates(toy))


def test_reader_accepted_and_written(toy, tmp_path):   # mock reader returns forks=30522 -> table + README with coverage, precision
    llm = MockLLM(_handler(FORKS_OK))
    out = tmp_path / 'out' / 'derived' / 'toy'
    info = build_dataset(toy, out, llm, budget_usd=5.0)
    con = sqlite3.connect(out / 'derived.sqlite')
    t = 'derived__a_db__project_info__Project_Information'
    assert con.execute(f'SELECT forks, stars FROM "{t}" WHERE source_value LIKE \'project x %\'').fetchone() == (30522, 1204)
    assert con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] == 40
    assert con.execute(f'SELECT COUNT(*) FROM "{t}" WHERE source_row_id IS NULL').fetchone()[0] == 0
    km = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE name LIKE 'keymap__%'")]
    assert len(km) == 1
    assert con.execute(f'SELECT COUNT(*) FROM "{km[0]}" WHERE canonical LIKE \'cve_2021_%\'').fetchone()[0] == 30
    readme = (out / 'README.md').read_text()
    assert t in readme and 'coverage' in readme.lower() and 'precision' in readme.lower()
    man = json.loads((out / 'MANIFEST.json').read_text())
    acc = [c for c in man['candidates'] if c['status'] == 'accepted']
    assert len(acc) == 2 and all(c['coverage'] >= 0.5 and c['precision'] >= 0.95 for c in acc)
    assert info['accepted'] == 2 and info['candidates'] == 2


def test_digit_check_rejects_truncation(toy, tmp_path):  # mock reader returns 522 for '30,522 forks' -> rejected after 3 rounds
    llm = MockLLM(_handler(FORKS_TRUNC))
    out = tmp_path / 'out' / 'derived' / 'toy'
    build_dataset(toy, out, llm, budget_usd=5.0)
    writes = [e for e in llm.log if e['tag'] == 'der.write' and 'Project_Information' in e['user']]
    assert len(writes) == 3
    assert '30,522' in writes[-1]['user'] and 'digit' in writes[-1]['user'].lower()   # failing rows went back with the reason
    con = sqlite3.connect(out / 'derived.sqlite')
    assert not con.execute("SELECT name FROM sqlite_master WHERE name LIKE 'derived__%Project_Information'").fetchall()
    man = json.loads((out / 'MANIFEST.json').read_text())
    rej = [c for c in man['candidates'] if c['column'] == 'Project_Information']
    assert rej[0]['status'] == 'rejected' and rej[0]['rounds'] == 3
    readme = (out / 'README.md').read_text()
    assert 'Project_Information' in readme and 'not accepted' in readme.lower()


def test_search_reader_direct(toy):
    c = [c for c in candidates(toy) if c.kind == 'number_in_text'][0]
    vals = [v for v in toy.column('a_db', 'project_info', 'Project_Information', distinct=False)]
    r = search_reader(c, vals, 'desc', MockLLM(_handler(FORKS_OK)))
    assert r is not None and r.fields == {'forks': 'int', 'stars': 'int'} and r.coverage == 1.0 and r.precision == 1.0 and r.rounds == 1
    assert search_reader(c, vals, 'desc', MockLLM(_handler(FORKS_TRUNC))) is None


def test_reader_timeout(toy):                          # `while True: pass` -> all None, killed at the time limit
    t0 = time.time()
    out = run_reader('def read(value):\n    while True: pass\n', ['a', 'b'], timeout_s=1)
    assert out == [None, None] and time.time() - t0 < 30


def test_reader_sandbox():
    src = ('FIELDS = {"x": "str"}\n'
           'def read(value):\n'
           '    if value == "file": return {"x": open("/etc/hosts").read()}\n'
           '    if value == "net":\n'
           '        import socket; socket.create_connection(("example.com", 80)); return {"x": "net"}\n'
           '    if value == "env":\n'
           '        import os; return {"x": ",".join(sorted(os.environ))}\n'
           '    if value == "sub":\n'
           '        import subprocess; return {"x": subprocess.check_output(["id"]).decode()}\n'
           '    return {"x": value.upper()}\n')
    out = run_reader(src, ['ok', 'file', 'net', 'sub', 'env'])
    assert out[0] == {'x': 'OK'} and out[1] is None and out[2] is None and out[3] is None
    leaked = (out[4] or {}).get('x', '')
    assert 'KEY' not in leaked and 'TOOLKIT' not in leaked and 'PROXY' not in leaked.upper()
    assert run_reader('this is not python', ['a']) == [None]


def test_no_hints_or_questions_read(toy, tmp_path, monkeypatch):  # opening the hints file or any query<N>/ path raises
    bad = re.compile(r'(db_description_withhint|[/\\]query\d+([/\\]|$))')
    real_open = builtins.open

    def guarded(file, *a, **kw):
        if isinstance(file, (str, Path)) and bad.search(str(file)): raise AssertionError(f'read {file}')
        return real_open(file, *a, **kw)
    monkeypatch.setattr(builtins, 'open', guarded)
    monkeypatch.setattr(io, 'open', guarded)
    llm = MockLLM(_handler(FORKS_OK))
    build_dataset(toy, tmp_path / 'out' / 'derived' / 'toy', llm, budget_usd=5.0)
    assert llm.log and not any(HINT in e['user'] or 'How many forks' in e['user'] for e in llm.log)


def test_stage_derived_read_only(tmp_path):
    root = tmp_path / 'prep'; d = root / 'derived' / 'toy'; d.mkdir(parents=True)
    con = sqlite3.connect(d / 'derived.sqlite'); con.execute('CREATE TABLE derived__a__t__c (source_value TEXT)'); con.commit(); con.close()
    (d / 'README.md').write_text('readme')
    (d / 'MANIFEST.json').write_text(json.dumps({'dataset': 'toy', 'candidates': [{'status': 'accepted', 'table_out': 'derived__a__t__c'}]}))
    work = tmp_path / 'work'; work.mkdir()
    staged = stage_derived(root, 'toy', work)
    assert staged == work / 'derived'
    assert sorted(p.name for p in staged.iterdir()) == ['README.md', 'derived.sqlite']
    for p in staged.iterdir(): assert not p.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
    assert sqlite3.connect(f'file:{staged / "derived.sqlite"}?mode=ro', uri=True).execute('SELECT 1 FROM derived__a__t__c').fetchall() == []
    assert stage_derived(root, 'toy', work) == staged        # re-staging over a read-only copy works
    assert stage_derived(root, 'other', work) is None
    (d / 'MANIFEST.json').write_text(json.dumps({'dataset': 'toy', 'candidates': [{'status': 'rejected'}]}))
    w2 = tmp_path / 'w2'; w2.mkdir()
    assert stage_derived(root, 'toy', w2) is None             # nothing accepted: nothing staged, baseline prompt
    add = methods.prompt_addendum('der')
    assert './derived/README.md' in add and 'derived.sqlite' in add


def test_bool_fields_and_judge_scope(toy):
    from dabcheck.derived.search import parse_reader, typed, JUDGE
    src, fields, err = parse_reader('```python\nFIELDS = {"is_release": "bool", "n": "int"}\ndef read(value):\n    return {}\n```')
    assert fields == {'is_release': 'bool', 'n': 'int'} and not err
    assert typed({'is_release': False, 'n': 3}, fields) == ({'is_release': False, 'n': 3}, '')
    assert typed({'is_release': 'false', 'n': 3}, fields)[0]['is_release'] is None
    assert 'only the fields' in JUDGE   # the judge does not fail a row for fields the program chose not to return


def test_write_prompt_every_kind():
    from dabcheck.derived.profile import Candidate
    from dabcheck.derived.search import write_prompt, JUDGE_TASK
    for kind, partner in (('number_in_text', None), ('date_text', None), ('join_key', ('b', 't', 'c'))):
        p = write_prompt(Candidate('a', 't', 'col', kind, partner), ['v1', 'v2'], 'desc', 'sqlite', ['p1'])
        assert '"col"' in p and 'v1' in p
        JUDGE_TASK[kind].format(partner='b.t.c', psample='[]')
    assert '{"date": "YYYY-MM-DD"}' in write_prompt(Candidate('a', 't', 'col', 'date_text'), ['v'], '')


def test_one_key_candidate_per_column(toy):
    # a second table whose ids match cve_entries.cve_id after normalization: cve_id still gets one keymap candidate
    con = sqlite3.connect(toy.dir / 'query_dataset' / 'b.db')
    con.execute('CREATE TABLE fixes (cve TEXT)')
    con.executemany('INSERT INTO fixes VALUES (?)', [(f'Cve 2021 {i:04d}',) for i in range(1, 31)])
    con.commit(); con.close()
    keys = [c for c in candidates(toy) if c.kind == 'join_key']
    cols = [(c.alias, c.table, c.column) for c in keys]
    assert len(cols) == len(set(cols)) and ('a_db', 'cve_entries', 'cve_id') in cols


def test_parse_reader_annotated_fields():
    from dabcheck.derived.search import parse_reader
    src, fields, err = parse_reader('```python\nFIELDS: dict[str, str] = {"n": "int"}\ndef read(value):\n    return {"n": 1}\n```')
    assert fields == {'n': 'int'} and not err


def test_key_rules_skip_number_formatting_and_list_partners(toy):
    con = sqlite3.connect(toy.dir / 'query_dataset' / 'b.db')
    con.execute('CREATE TABLE ratings (rating TEXT)')       # '7.5' -> '75' after normalization: not an identifier
    con.executemany('INSERT INTO ratings VALUES (?)', [(f'{i // 10}.{i % 10}',) for i in range(11, 99)])
    con.execute('CREATE TABLE ids (id INTEGER)')
    con.executemany('INSERT INTO ids VALUES (?)', [(i,) for i in range(1, 200)])
    con.execute('CREATE TABLE padded (code TEXT)')          # '00042' -> 42: leading zeros are a real key format
    con.executemany('INSERT INTO padded VALUES (?)', [(f'{i:05d}',) for i in range(1, 60)])
    con.execute('CREATE TABLE mails (to_ids TEXT)')         # a JSON list column is not a key partner
    con.executemany('INSERT INTO mails VALUES (?)', [(f'["CVE-2021-{i:04d}"]',) for i in range(1, 31)])
    con.commit(); con.close()
    keys = {(c.table, c.column): c.partner for c in candidates(toy) if c.kind == 'join_key'}
    assert ('ratings', 'rating') not in keys
    assert keys.get(('padded', 'code')) == ('b_db', 'ids', 'id')
    assert all(p is None or p[1] != 'mails' for p in keys.values()) and ('mails', 'to_ids') not in keys


def test_constant_canonicalizer_rejected(toy):
    c = [c for c in candidates(toy) if c.kind == 'join_key'][0]
    const = '```python\nFIELDS = {"canonical": "str"}\ndef read(value):\n    return {"canonical": "cve_2021_0001"}\n```'
    llm = MockLLM(lambda u, s, t: const if t == 'der.write' else json.dumps({'correct': True, 'reason': 'ok'}))
    partner = toy.column(*c.partner)
    vals = toy.column(c.alias, c.table, c.column, distinct=False)
    log = []
    assert search_reader(c, vals, '', llm, partner_values=partner, log=log) is None
    assert 'distinct' in log[-1]['reason']


def test_identity_canonicalizer_rejected(toy):
    # every key candidate already gains >= 10 points under normalization, so the gate must use EXACT overlap:
    # an unchanged-value reader gives no exact join and is rejected
    c = [c for c in candidates(toy) if c.kind == 'join_key'][0]
    ident = '```python\nFIELDS = {"canonical": "str"}\ndef read(value):\n    return {"canonical": value}\n```'
    llm = MockLLM(lambda u, s, t: ident if t == 'der.write' else json.dumps({'correct': True, 'reason': 'ok'}))
    log = []
    assert search_reader(c, toy.column(c.alias, c.table, c.column, distinct=False), '', llm,
                         partner_values=toy.column(*c.partner), log=log) is None
    assert 'exact' in log[-1]['reason']


def test_parse_reader_rejects_case_duplicate_fields():
    from dabcheck.derived.search import parse_reader
    src, fields, err = parse_reader('```python\nFIELDS = {"forks": "int", "Forks": "int"}\ndef read(value):\n    return {}\n```')
    assert src is None and 'case' in err


def test_readme_says_distinct_values_judged(toy, tmp_path):
    out = tmp_path / 'out' / 'derived' / 'toy'
    build_dataset(toy, out, MockLLM(_handler(FORKS_OK)), budget_usd=5.0)
    assert 'distinct values' in (out / 'README.md').read_text()
