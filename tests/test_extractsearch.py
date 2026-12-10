"""Extraction-program search on synthetic text (phrasings written here, not DataAgentBench's)."""
import random

from dabcheck import extractsearch as es


def _fmt(n, rng):
    return f'{n:,}' if n >= 1000 and rng.random() < 0.5 else str(n)


def _repo_rows(seed=3, n=120):
    rng = random.Random(seed)
    rows, truth = [], []
    for i in range(n):
        likes, clones, bugs = rng.randint(0, 90000), rng.randint(0, 9000), rng.randint(0, 400)
        L, C = _fmt(likes, rng), _fmt(clones, rng)
        form = i % 5
        if form == 0: t = f'Repository r{i} lists {bugs} open bugs, {L} likes, and {C} clones.'
        elif form == 1: t = f'Repository r{i} has a likes tally of {L} and a clones tally of {C}, with {bugs} open bugs.'
        elif form == 2: t = f'Repository r{i} is liked by {L} people; it was cloned {C} times and shows {bugs} open bugs.'
        elif form == 3: t = f'With {L} likes, repository r{i} has been cloned {C} times so far ({bugs} open bugs).'
        else: t = f'Repository r{i}: {bugs} open bugs, a likes tally of {L}, {C} clones.'
        rows.append(t); truth.append((likes, clones))
    return rows, truth


def test_numeric_search_learns_every_phrasing_and_reads_full_numbers():
    rows, truth = _repo_rows()
    res = es.search_numeric_fields(rows, ['likes', 'clones', 'bugs'])
    likes, clones = res['likes']['program'], res['clones']['program']
    assert likes.grammar != 'digits' and clones.grammar != 'digits'
    assert [likes.extract(t) for t in rows] == [a for a, _ in truth]
    assert [clones.extract(t) for t in rows] == [b for _, b in truth]
    m = res['likes']['metrics']
    assert m['coverage'] == 1.0 and m['truncated_rows'] == 0 and m['multi_value_rows'] == 0 and m['claimed_by_other_anchor_rows'] == 0
    shown = likes.readable()
    assert 'N like(s)' in shown and 'like(s) tally of N' in shown and 'liked by N' in shown


def test_naive_program_is_flagged_by_the_data_objectives():
    rows, _ = _repo_rows()
    naive = es.fixed_program('likes', 'digits', [('L', 'like', ())])        # what an agent writes: (\d+) likes
    ev = es.evaluate(naive, rows)
    assert ev['truncated_rows'] > 0 and ev['coverage'] < 0.7
    assert naive.extract('it has 30,522 likes') == 522                    # the failure the search avoids
    assert es.fixed_program('likes', 'comma', [('L', 'like', ())]).extract('it has 30,522 likes') == 30522


def test_truncation_and_space_grouped_numbers():
    text = 'rates of 2 793 and 903 per 100K, 30,522 forks'
    wide = es.wide_numbers(text)
    assert es.truncated((11, 14), wide)                                    # '793' of '2 793'
    assert not es.truncated((9, 14), wide)
    vals = [v for _, v in es.numbers_in(text, 'comma_space_dec')]
    assert vals == [2793, 903, 100000, 30522]
    assert [v for _, v in es.numbers_in(text, 'comma_dec')][:3] == [2, 793, 903]


def test_ratio_records_choose_the_grammar_and_keep_both_pairings():
    rng = random.Random(5)
    texts = []
    for i in range(60):
        pop = rng.randint(200_000, 9_000_000)
        ra, rb = rng.randint(300, 3000), rng.randint(50, 900)
        ca, cb = round(ra * pop / 1e5), round(rb * pop / 1e5)
        sp = lambda n: f'{n:,}'.replace(',', ' ') if n >= 1000 else str(n)
        texts.append(f'Area {chr(65 + i % 26)}{chr(65 + i // 26)} logged {sp(ca)} scams and {sp(cb)} thefts, i.e. {sp(ra)} and {sp(rb)} per 100K.')
    res = es.search_ratio_records(texts)
    assert res['grammar'] == 'comma_space_dec' and 100000 in res['constants']
    assert res['per_grammar']['comma_space_dec']['rows_paired'] == 60 > res['per_grammar']['comma_dec']['rows_paired']
    r = es.ratio_pairs([1500, 300, 4500, 900])
    assert {tuple(map(tuple, a['index'])) for a in r['alternatives']} == {((0, 1), (2, 3)), ((2, 0), (3, 1))}
    assert es.ratio_pairs([1000, 30, 700, 50]) is None


def test_date_shapes_resolved_by_the_unambiguous_values():
    rng = random.Random(7)
    toks = []
    for _ in range(400):
        y, m, d = rng.randint(2003, 2023), rng.randint(5, 9), rng.randint(1, 28)
        toks.append(rng.choice([f'{y}-{m:02d}-{d:02d} 00:00:00', f'{["May", "June", "July", "August", "September"][m - 5]} {d}, {y}',
                                f'{y % 100:02d}{m:02d}{d:02d}000000', f'{y}{m:02d}{d:02d}T000000', f'{y % 100:02d}-{m:02d}-{d:02d} 00-00-00']))
    dp = es.search_date_formats(toks)
    assert dp.orders['999999999999'] == ['ymd'] and dp.orders['99-99-99 99-99-99'] == ['ymd']
    assert dp.parse('080729000000') == (2008, 7, 29) and dp.parse('20080729T000000') == (2008, 7, 29)
    found = dp.find('Sampled on 120614000000 at the pond; earlier June 3, 2010.')
    assert [d for _, _, d in found] == [(2012, 6, 14), (2010, 6, 3)]


def test_date_shape_mixing_two_orders_is_covered():
    toks = ['0708/2024', '2902/2020', '1231/2019', '3112/2018', '0501/2021', '2405/2022']
    dp = es.search_date_formats(toks)
    assert set(dp.orders['9999/9999']) == {'mdY', 'dmY'}
    assert all(dp.parse(t)[0] == int(t[-4:]) for t in toks)
    assert dp.report['9999/9999']['year_ambiguous'] == 0


def test_label_search_prefers_recurring_title_case_lists():
    rng = random.Random(11)
    cats = ['Bike Repair', 'Coffee & Tea', 'Bakeries', 'Book Stores', 'Yoga', 'Pet Services', 'Vegan', 'Hardware Stores']
    texts, truth = [], []
    for i in range(80):
        cs = rng.sample(cats, rng.randint(2, 4))
        lst = ', '.join(cs[:-1]) + ', and ' + cs[-1]
        texts.append(f'Found at {100 + i} Elm Rd in Springfield, OR, this friendly shop offers {lst}, perfect for a lazy afternoon.')
        truth.append(cs)
    texts.append('Found in Salem, OR, this spot is great for yoga and vegan treats.')
    res = es.search_labels(texts)
    p = res['program']
    assert p.segment == 'runs2-noloc'
    assert all(set(p.extract(t)) == set(c) for t, c in zip(texts, truth))
    tail = es.LabelProgram('tail', 'none')
    assert any(set(tail.extract(t)) != set(c) for t, c in zip(texts, truth))
    if p.complete == 'ci': assert set(p.extract(texts[-1])) == {'Yoga', 'Vegan'}


def test_vocab_lookup_counts_rows_and_agreement():
    texts = ['The project acme/rocket on GitHub has 5 stars.', 'Hosted under the name acme/rocket.js, it has 2 forks.', 'No name here.']
    res = es.vocab_lookup(texts, ['acme/rocket', 'acme/rocket.js'])
    assert res['names'] == ['acme/rocket', 'acme/rocket.js', None]
    assert res['exactly_one'] == 2 and res['no_pattern_match'] == 1


# ---------------------------------------------------------------- dataset-agnostic steps

def test_anchor_discovery_finds_the_words_next_to_numbers():
    rows, _ = _repo_rows()
    found = [a['anchor'] for a in es.discover_anchors(rows)]
    assert {'like', 'clone'} <= set(found)
    assert not set(found) & es.STOPWORDS
    res = es.search_numeric_fields(rows, found)
    assert res['like']['metrics']['coverage'] == 1.0 and res['clone']['metrics']['coverage'] == 1.0


def test_word_stem_and_hyphen_templates():
    assert [es.word_stem(w) for w in ['stars', 'starred', 'forked', 'bytes', 'times', 'open']] == ['star', 'star', 'fork', 'byte', 'time', 'open']
    texts = [f'A {100 + i}-byte text file seen {i % 7 + 2} times.' if i % 2 else f'Text file ({100 + i} bytes) seen {i % 7 + 2} times.' for i in range(40)]
    res = es.search_numeric_fields(texts, ['byte', 'time'])
    assert [res['byte']['program'].extract(t) for t in texts] == [100 + i for i in range(40)]
    assert 'N-byte(s)' in res['byte']['program'].readable()


def test_keyed_field_reads_name_value_lists():
    rng = random.Random(2)
    langs = ['Go', 'Shell', 'Emacs Lisp', 'C++', 'Vim script', 'Makefile']
    texts, truth = [], []
    for i in range(60):
        ls = rng.sample(langs, 3); vals = [rng.randint(10, 90000) for _ in ls]
        body = ', '.join(f'{l} ({v:,} bytes)' for l, v in zip(ls[1:], vals[1:]))
        texts.append(rng.choice([f'Mostly {ls[0]} ({vals[0]:,} bytes), plus {body}.', f'Languages: {ls[0]} ({vals[0]:,} bytes), {body}.']))
        truth.append(dict(zip(ls, vals)))
    assert es.repeated_share(texts, 'byte') > 0.9
    r = es.search_keyed(texts, 'byte')
    assert [r['program'].extract(t) for t in texts] == truth
    assert r['metrics']['name_recurrence'] == 1.0


def test_polar_flags_and_units():
    texts = [f"{'A non-binary' if i % 3 else 'A binary'} file of {i} bytes" for i in range(90)]
    flags = es.polar_flags(texts)
    assert flags[0]['flag'] == 'binary' and flags[0]['true_rows'] == 30 and flags[0]['false_rows'] == 60
    assert es.FlagProgram('binary').extract('a non-binary file') is False
    rng = random.Random(4)
    vals = []
    for _ in range(300):
        c = rng.gauss(20, 4)
        vals.append(rng.choice([f'{c:.1f} C', f'{c * 9 / 5 + 32:.1f} deg F', f'{c + 273.15:.2f} K']))
    q = es.search_units(vals)
    assert q['program'].units[q['program'].reference] == 'x'
    for v in vals[:30]:
        want = float(v.split()[0]) if v.endswith(' C') else None
        if want is not None: assert abs(q['program'].extract(v) - want) < 1e-9
    assert set(q['program'].units) == {'C', 'deg F', 'K'}


def test_level_labels_learn_a_threshold_per_group():
    rng = random.Random(9)
    lv, ctx = [], []
    for i in range(1500):
        kind = rng.choice(['alpha', 'beta']); limit = 100 if kind == 'alpha' else 40
        x = rng.choice([rng.uniform(0, limit), rng.uniform(limit + 1, 5 * limit)]); x = round(x, 1)
        high = x > limit
        w = rng.choice(['reading {} is over the limit', 'a {} reading failed'] if high else ['reading {} is fine', 'a {} reading passed', 'value {} within bounds'])
        t = w.format(x)
        lv.append(t); ctx.append(f'site {kind} ' + t)
    r = es.search_level_labels(lv, ctx)
    assert r['grouping'] == ['alpha|beta'] or r['grouping'] == ['beta|alpha']
    assert r['labels']['reading N is over the limit'] == 'high' and r['labels']['reading N is fine'] == 'low'
    assert r['wrong_side'] == 0


def test_name_links_drop_boilerplate_words():
    a = ['Springfield, OR Metro Region', 'Salem-Keizer, OR Metro Region', 'Eugene, OR Metro Region']
    b = ['Springfield, OR area', 'Salem–Keizer, OR area', 'Eugene, OR area', 'Bend, OR area']
    rate, na, nb = es.link_rate(a, b)
    assert rate == 1.0 and na(a[1]) == nb(b[1])


def test_profile_helpers_on_synthetic_documents():
    from dabcheck import extractprofile as xp
    head = 'Site\tReading'
    docs = [(f'd{k}', '\n'.join([f'Doc {k}', head] + [f'S{k}-{i}\tLevel was {i} units on 2021-06-{1 + i % 28:02d}' for i in range(30)])) for k in range(3)]
    docs.append(('h', '<table><tr><th>Name</th><th>A</th><th>B</th></tr>' + ''.join(f'<tr><td>n{i}</td><td>{i}</td><td>{2 * i}</td></tr>' for i in range(25)) + '</table>'))
    tabs = xp.embedded_tables(docs)
    kinds = sorted(t.source for t in tabs)
    assert kinds == ['embedded', 'html']
    emb = next(t for t in tabs if t.source == 'embedded')
    assert emb.columns == ['Site', 'Reading'] and len(emb.rows) == 90
    assert xp.column_kind(['23 Jan 2011, 00:58', '2011-02-25 23:50:28', 'November 08, 2014 at 08:42 PM'] * 10) == 'date'
    assert xp.column_kind(['USA-20230119-45-029'] * 30) != 'date'
    assert xp.column_kind([f'{20 + i % 9}.5 {u}' for i, u in zip(range(30), ['C', 'F', 'K'] * 10)]) == 'quantity'
