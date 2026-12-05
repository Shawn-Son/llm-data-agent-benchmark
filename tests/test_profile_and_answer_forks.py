from dabcheck.profile import column_facts, name_variants, stale_documents, variant_fact
from dabcheck.stepcheck.check import answer_fork, answer_tokens


def test_profile_states_placeholders_small_columns_and_prose_amounts():
    f = column_facts('status', ['open'] * 30 + ['closed'] * 15 + ['[Not Available]'] * 5, 50)
    assert any("'[Not Available]' (10%)" in x for x in f) and any("values 'open', 'closed'" in x for x in f)
    rare = column_facts('code', [f'C{i}' for i in range(40)], 40, every=['C1', '[Discrepancy]'])
    assert any("'[Discrepancy]'" in x for x in rare)                       # found in the distinct values, not the sample
    amounts = column_facts('amount_text', ['a mid-six-figure investment for routine work'] * 45 + ['1200.50'] * 5, 50)
    assert any('only 10% of values are numbers' in x for x in amounts)
    assert column_facts('id', [str(i) for i in range(50)], 50) == []         # nothing notable: nothing said


def test_answer_forks_fire_only_when_the_answer_rests_on_the_statement_and_would_change():
    r = {'probe': 'date_column', 'column': 'Opportunity.CreatedDate', 'base_sample': [['005Wt000003NJgAIAW', '49']],
         'alternatives': [{'other': 'Contract.CompanySignedDate', 'rows': 1, 'shared': 0, 'sample': [['005Wt000003NDEBIA4', '304']]}]}
    f = answer_fork(r, 'The agent is 005Wt000003NJgAIAW (49 days).', 5)
    assert f is not None and '005Wt000003NDEBIA4' in f.message() and '005Wt000003NJgAIAW' in f.message()
    assert answer_fork(r, 'Total revenue was 12,345.', 5) is None              # the answer does not rest on that query
    same = dict(r, alternatives=[dict(r['alternatives'][0], sample=[['005Wt000003NJgAIAW', '49']])])
    assert answer_fork(same, 'The agent is 005Wt000003NJgAIAW (49 days).', 5) is None   # the other reading gives the same answer
    k = {'probe': 'keyword_scope', 'table': 'business', 'keyword': 'massage', 'tested': ['description'], 'linked': 'review.text', 'extra': 2,
         'examples': ['J B Oriental Inc']}
    assert answer_fork(k, 'Aurora Massage (4.5) and Good Massage (4.3)', 9) is not None
    assert answer_fork(k, 'J B Oriental Inc (4.17)', 9) is None                # already in the answer
    assert '12345' in answer_tokens('12,345 rows') and '7' not in answer_tokens('7 rows')


def test_name_variants_find_qualifiers_years_typos_and_word_order():
    names = [f'park_{w}_repairs' for w in 'abcdefghijklmnopqrst'] + [
        'corral_canyon_culvert_repairs', 'corral_canyon_culvert_repairs_fema_project', 'latigo_road_culvert_repairs',
        'latigo_road_culvert_repairs_fema_project', 'clover_heights_storm_drain', 'clover_heights_storm_drain_fema_project',
        'director_of_research', 'director_of_research_operations', '2021_annual_street_maintenance',
        'annual_street_maintenance', 'outdoor_warning_sirens_design', 'outdoor_warningn_sirens_design',
        'citywide_guardrail_replacement', 'guardrail_replacement_citywide']
    v = name_variants(names)
    assert ('corral_canyon_culvert_repairs', 'corral_canyon_culvert_repairs_fema_project') in v['qualifier']
    assert any({a, b} == {'2021_annual_street_maintenance', 'annual_street_maintenance'} for a, b in v['qualifier'])
    assert v['typo'] == [('outdoor_warning_sirens_design', 'outdoor_warningn_sirens_design')]
    assert v['order'] == [('citywide_guardrail_replacement', 'guardrail_replacement_citywide')]
    assert not any('park_a_repairs' in p for p in v['qualifier'] + v['typo'])      # distinct names one word apart: nothing
    assert not any('director_of_research' in p for p in v['qualifier'])            # a tail added to one name only: not a qualifier
    doc = [('rid_7', 'completed citywide guardrail replacement design guardrail replacement citywide fema project')]
    assert 'listed as two items in one document' in variant_fact(v, doc) and '(rid_7)' in variant_fact(v, doc)
    assert name_variants(names[:10]) == {'qualifier': [], 'typo': [], 'order': []}       # too few values to say anything


def test_stale_documents_flag_past_events_after_the_stated_date_only():
    head = 'Date prepared: October 21, 2021\nMeeting date: October 27, 2021\n'
    stale = head + 'Updates. A joint commission meeting was held on January 20, 2022. More text.'
    plan = head + 'The project is scheduled to be accepted at the January 24, 2022 meeting. The deadline was extended to June 30, 2022.'
    fine = head + 'Council approved the contract on October 12, 2021. Construction will begin in March 2022.'
    log = 'Sample date: August 07, 2019. Level 41 was within the limit. Sampled on August 30, 2022, it was fine.'
    out = stale_documents([('rid_10', stale), ('rid_2', plan), ('rid_3', fine), ('log', log)])
    assert len(out) == 1 and out[0].startswith('rid_10: dated 2021-10-27') and 'January 20, 2022' in out[0]
