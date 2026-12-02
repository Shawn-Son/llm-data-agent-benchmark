"""Decoder search on synthetic keys: encodings defined here (not DataAgentBench's), wrapped and with one inserted fragment."""
import random

from dabcheck import keysearch as ks


import re

CVE = re.compile(r'^CVE-(\d{4})-(\d{4,7})$')


def _encode(family: str, Y: str, N: str) -> str:
    if family == 'rev': return f'rv{Y[::-1]}-{N[::-1]}'
    if family == 'aff': return f'tx{3 * int(Y) + 7}.{4 * int(N) + 11}'
    if family == 'b36': return f'q{ks.to36(int(Y) - 1990)}_{ks.to36(int(N))}'
    if family == 'pieces': return f'pc{N[:2]}_{Y[2:]}_{N[2:]}_{Y[:2]}'
    if family == 'il': return f'il{ks.interleave(Y[::-1], N.zfill(7)[::-1])}'
    return f'{Y}-{N}'


def _key(rng, family, cve):
    Y, N = CVE.match(cve).groups()
    core = _encode(family, Y, N)
    noise = ''.join(rng.choice('ABCDEFGHJKMN') for _ in range(2)) + rng.choice('#$%&?@~') + ''.join(rng.choice('0123456789') for _ in range(3))
    at = rng.randrange(2, len(core) - 1)
    wrapped = core[:at] + noise + core[at:]
    left = rng.choice(['nvd', 'row', 'feed']) + '-' + ''.join(rng.choice('abcdefgh') for _ in range(5)) + rng.choice(['::id=', '#doc:', '~raw:']) + 'kab:'
    return left + wrapped + ':ctx' + ''.join(rng.choice('abcdefgh') for _ in range(3)) + '--tail-' + ''.join(rng.choice('abcdefgh') for _ in range(4))


def _cves(rng, n):
    out = set()
    while len(out) < n: out.add(f'CVE-{rng.randint(2005, 2025)}-{rng.choice([rng.randint(1000, 9999), rng.randint(10000, 99999)])}')
    return sorted(out)


FAMILIES = ['plain', 'rev', 'aff', 'b36', 'pieces', 'il']


def test_search_learns_each_encoding_from_examples_and_decodes_new_keys():
    rng = random.Random(7)
    train = [(_key(rng, f, c), c) for f in FAMILIES for c in _cves(rng, 25)]
    dec = ks.learn(train, min_support=3)
    names = [str(t) for t in dec.templates]
    assert any("'tx' [3*P0+7] '.' [4*P1+11]" in n for n in names)                 # the affine parameters are solved, not enumerated
    assert any('interleave(rev(P0), rev(P1p7))' in n for n in names)
    # equivalent spellings are fine ('rev(yy) rev(Yh)' is 'rev(Y)'): what counts is decoding keys it has not seen,
    # with a new fragment inserted at a new place, often between digits of the identifier
    for f in FAMILIES:
        test = [(_key(rng, f, c), c) for c in _cves(rng, 15)]
        right = sum(1 for k, c in test if dec.decode(k) == {c})
        assert right >= 13, (f, right)


def _space():
    return ks.Space.learn(['CVE-2021-1234', 'CVE-2023-12345', 'CVE-2019-0042', 'CVE-2022-4321', 'CVE-2020-55555'])


def test_the_identifier_format_is_learned_from_the_examples():
    sp = _space()
    assert str(sp.fmt) == 'CVE-#-#' and sp.lens == [(4, 4), (4, 5)] and sp.pad == [4, 4]
    assert sp.canon(1, '0000042') == ['0042'] and sp.canon(0, '2101') == []          # out of the range the examples show
    assert sp.heads[0][2] == {'20'}                                                   # '23' alone completes to '2023'
    other = ks.Space.learn(['kw10012', 'kw2905', 'kw77812', 'kw100550'])
    assert str(other.fmt) == 'kw#' and other.fmt.n == 1


def test_readings_must_explain_every_digit_of_the_key():
    sp = _space()
    t = ks.Template('rv', (('slot', ('v', 'P0', 'rev')), ('lit', '-'), ('slot', ('v', 'P1', 'rev'))))
    assert ks.match_template(sp, t, 'abc:rv3202-1234:ctx', spans=True) == {('CVE-2023-4321', 0)}
    # a digit outside the match (here one left of a fragment that was not removed) is counted against the reading
    assert ks.match_template(sp, t, 'abc:rv3202-1234:ctx9', spans=True) == {('CVE-2023-4321', 1)}


def test_decodability_needs_every_part():
    sp = _space()
    assert ks.decodable(sp, [('v', 'P0', 'id'), ('v', 'P1', 'id')])
    assert ks.decodable(sp, [('v', 'P0[-2:]', 'id'), ('v', 'P1[:2]', 'id'), ('v', 'P1[2:]', 'id')])   # '23' completes to 2023
    assert not ks.decodable(sp, [('v', 'P0', 'id'), ('v', 'P1[:2]', 'id')])                         # half of the number
    assert not ks.decodable(sp, [('v', 'P0[:2]', 'id'), ('v', 'P1', 'id')])                          # '20' does not say which year


def test_examples_are_mined_from_the_text_of_the_same_row():
    rows = [(f'row-ab#k{2000 + i % 20}{1000 + i:05d}:x',[f'see https://nvd.nist.gov/vuln/detail/CVE-{2000 + i % 20}-{1000 + i}; added 2024-0{1 + i % 9}-1{i % 9}'])
            for i in range(60)]
    pairs, rep = ks.mine_examples(rows)
    assert rep['chosen'] == 'CVE-#-#' and len(pairs) == 60                 # not the date: dates repeat across rows


def test_search_join_picks_canonical_forms_and_learns_the_rest_from_what_matched():
    rng = random.Random(3)
    ids = rng.sample(range(1000, 99999), 300)
    a = [f'#{i}' if i % 3 else f'KW{str(i)[::-1]}X' for i in ids]          # a third of side A spells its ids reversed
    b = [str(i) for i in ids]
    r = ks.search_join(a, b, min_examples=30)
    plain = sum(1 for i in ids if i % 3)
    assert r['raw_matches'] == 0 and r['matches'] == plain and r['form_a'] != 'as written'
    # the matched pairs are all written plainly, so they cannot teach the reversal: decoding must add nothing wrong
    assert r['matches_after'] == plain + r['decoded_unmatched']
    assert all(b == a[2:-1][::-1].lstrip('0') or b == a[2:-1][::-1] for a, b in r['decoded_examples'])


def test_a_foreign_key_may_spell_one_id_several_ways_a_primary_key_may_not():
    ids = list(range(1000, 1400))
    fk = [f'Kw{i:08d}' for i in ids] + [f'kw_{i}' for i in ids[::2]]               # one id, two spellings
    pk = [f'kwd..{i}' for i in ids]
    assert ks.search_join(fk, pk, learn_decoders=False)['matches'] == len(ids) // 2  # side unknown: merging forms refused, only kw_N matches
    r = ks.search_join(fk, pk, learn_decoders=False, a_unique=False, b_unique=True)
    assert r['matches'] == len(ids) and r['form_a'] == 'the digits as an integer'
    # a primary key that merges is refused however well it matches
    assert ks.search_join(pk, fk, learn_decoders=False, a_unique=True, b_unique=False)['form_b'] == 'the digits as an integer'
    assert ks.search_join(fk, pk, learn_decoders=False, a_unique=True, b_unique=True)['matches'] == len(ids) // 2
