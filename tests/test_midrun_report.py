import csv, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'experiments'))

from dabcheck.midrun.split import make_split, halves, TARGET_CATEGORIES
import midrun_report as mr


def synthetic_split_inputs():
    datasets = [f'ds{i:02d}' for i in range(10)]
    history, categories = {}, {}
    for i, d in enumerate(datasets):
        for q in range(1, 4):
            history[(d, q)] = (i + q) % 6
    # cohort/temporal questions with history < 5 in six datasets; one with history 5 never counts as a target
    for d, q in [('ds00', 1), ('ds01', 1), ('ds02', 1), ('ds03', 2), ('ds04', 1), ('ds05', 1), ('ds06', 1)]:
        categories[(d, q)] = TARGET_CATEGORIES[(d < 'ds04')]
        history[(d, q)] = 2
    categories[('ds07', 1)] = TARGET_CATEGORIES[0]; history[('ds07', 1)] = 5
    categories[('ds08', 1)] = 'Semantic classification'; history[('ds08', 1)] = 0
    return history, categories, datasets


def test_split_deterministic_and_stratified():
    history, categories, datasets = synthetic_split_inputs()
    a = make_split(history, categories, datasets)
    b = make_split(dict(reversed(list(history.items()))), categories, list(reversed(datasets)))
    assert a == b                                     # independent of input order
    assert sorted(a['dev'] + a['heldout']) == sorted(datasets) and not set(a['dev']) & set(a['heldout'])
    assert len(a['heldout']) >= len(a['dev'])
    targets = {k for k, c in categories.items() if c in TARGET_CATEGORIES and history[k] < 5}
    for half in ('dev', 'heldout'):
        assert sum(1 for k in targets if k[0] in a[half]) >= 3
    # the seed is the first one that satisfies the rule: every earlier seed fails it
    for s in range(a['seed']):
        dev, held = halves(datasets, s)
        assert min(sum(1 for k in targets if k[0] in dev), sum(1 for k in targets if k[0] in held)) < 3
    # a looser rule never needs a later seed
    assert make_split(history, categories, datasets, min_targets=1)['seed'] <= a['seed']


def test_split_impossible_raises():
    history, categories, datasets = synthetic_split_inputs()
    try:
        make_split(history, categories, datasets, min_targets=10, max_seed=50)
    except ValueError:
        return
    raise AssertionError('expected ValueError')


def test_report_dry_run_writes_files(tmp_path):
    out = tmp_path / 'report'
    mr.main(['--trial', '1', '--dry-run', '--out', str(out)])
    for name in ('summary.md', 'first_warns.csv', 'first_warns_key.csv', 'strict_regrade.csv', 'multi_candidate.csv', 'summary.json'):
        assert (out / name).exists(), name
    md = (out / 'summary.md').read_text()
    for c in 'BMGPS':
        assert f'| {c} |' in md
    assert 'Same-day contrast' in md and 'Harm' in md and 'Chance reference' in md
    for old in ('fdj', 'docetl', 'sqlverify'):
        assert f'| {old} |' in md
    s = json.loads((out / 'summary.json').read_text())
    assert set(s['conditions']) == set('BMGPS')
    assert s['chance_reference']['all'] > 0
    rows = list(csv.DictReader((out / 'strict_regrade.csv').open()))
    assert rows and {'condition', 'dataset', 'query', 'official_passed', 'strict_passed', 'last_line'} <= set(rows[0])
    # a hedged answer passes the official grade but fails the strict single-value re-grade and is flagged
    flags = list(csv.DictReader((out / 'multi_candidate.csv').open()))
    assert any(f['flag'] for f in flags)


def test_labelling_sheet_hides_condition(tmp_path):
    out = tmp_path / 'report'
    mr.main(['--trial', '1', '--dry-run', '--out', str(out)])
    sheet = (out / 'first_warns.csv').read_text()
    rows = list(csv.DictReader((out / 'first_warns.csv').open()))
    key = list(csv.DictReader((out / 'first_warns_key.csv').open()))
    assert rows and len(rows) == len(key)
    assert 'condition' not in rows[0]
    assert {r['id'] for r in rows} == {k['id'] for k in key}
    assert {k['condition'] for k in key} >= {'B', 'M', 'G'}
    # no trace of the condition: no directory names, no delivered warning text, nothing after the warned step
    for bad in ('midrun-M-', 'midrun-G-', 'midrun-B-', 'CHECK (step', 'AFTER_THE_STEP'):
        assert bad not in sheet, bad
    for r in rows:
        assert r['field'] and r['used'] and r['preferred'] and r['step_snippet']
        assert r['trajectory'].rstrip().endswith(r['cut_marker'])
    # ids are stable across runs of the report
    out2 = tmp_path / 'report2'
    mr.main(['--trial', '1', '--dry-run', '--out', str(out2)])
    assert (out2 / 'first_warns_key.csv').read_text() == (out / 'first_warns_key.csv').read_text()


def test_first_would_warn_is_round1_and_earliest(tmp_path):
    checks = [{'step': 5, 'round': 1, 'would_warn': True, 'field': 'b'},
              {'step': 2, 'round': 1, 'would_warn': False, 'field': 'x'},
              {'step': 3, 'round': 1, 'would_warn': True, 'field': 'a'},
              {'step': 1, 'round': 2, 'would_warn': True, 'field': 'r2'}]
    assert mr.first_would_warn(checks)['field'] == 'a'
    assert mr.first_would_warn([c for c in checks if c['field'] == 'r2']) is None


def test_exact_permutation_within_question():
    # one question with M right and G wrong: half the label permutations give the observed statistic
    units = [(('d', 1), 'M', True), (('d', 1), 'G', False)]
    assert abs(mr.permutation_p(units, 'M', 'G') - 0.5) < 1e-9
    # two such questions -> 1/4
    units += [(('d', 2), 'M', True), (('d', 2), 'G', False)]
    assert abs(mr.permutation_p(units, 'M', 'G') - 0.25) < 1e-9


def test_chance_reference():
    rates = {('a', 1): 0.5, ('a', 2): 0.0, ('a', 3): 1.0}
    assert abs(mr.chance_reference(rates) - 0.125) < 1e-9


def test_condition_map_opaque_dirs_and_scrub(tmp_path):
    cmap = {'B': '1a2b3c4d', 'M': '5e6f7a8b', 'G': '9c0d1e2f', 'P': '3a4b5c6d', 'S': '7e8f9a0b'}
    (tmp_path / 'map.json').write_text(json.dumps(cmap))
    art = tmp_path / 'art'
    mr.synthetic_trial(art, 1, mr.load_old(), cmap)
    assert (art / 'haiku-claude-midrun-5e6f7a8b-104x3' / 'trial1' / 'runs').is_dir()
    assert mr.load_condition_map(tmp_path / 'missing.json') == {}
    assert mr.load_trial(art, 1)['M'] == {}            # without the map the opaque dirs are not found
    out = tmp_path / 'report'
    mr.main(['--trial', '1', '--artifacts', str(art), '--condition-map', str(tmp_path / 'map.json'),
             '--dab-root', str(tmp_path / 'nodab'), '--out', str(out)])
    s = json.loads((out / 'summary.json').read_text())
    assert all(s['conditions'][c]['runs'] == 6 for c in 'BMGPS')
    assert s['concurrency_per_block'] == 6 and s['parallel_blocks'] == 4
    sheet = (out / 'first_warns.csv').read_text()
    assert sheet.count('\n') > 1
    for code in cmap.values():
        assert code not in sheet, code
    key = list(csv.DictReader((out / 'first_warns_key.csv').open()))
    assert {k['condition'] for k in key} >= {'B', 'M', 'G'}
