"""Step 1 of the method: write the intent card before the agent starts.

The card states what the question requires, one field per decision the agent will have to make: population,
date field, window, as-of rule, aggregate, denominator, rank. A field where the question can be read two ways is
a fork: the card records the options, the reading it chose and the wording that decides.

The card is written from the question and the database description only (what the agent itself is given), with
one LLM call. `normalize_card` turns the model's reply into the canonical form the step checker reads; cards can
also be written by hand in the same form (reference cards).
"""
from __future__ import annotations
import datetime as dt
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..llm import BaseLLM

AGG_FUNCS = ('mean', 'median', 'sum', 'count', 'count_distinct', 'min', 'max', 'ratio', 'none')
FIELDS = ('population', 'date_field', 'window', 'as_of', 'aggregate', 'denominator', 'rank')

TEMPLATE = {
    'population': 'one sentence: the entities the answer is computed over',
    'population_unmatched': 'keep | drop | unknown',
    'filters': ['each further condition the question states, in words'],
    'date_field': 'Table.Column the period applies to, or null',
    'date_field_alternatives': ['other date columns that could carry the period'],
    'date_field_reason': 'the wording that decides, or null',
    'date_columns': ['every date or time column of the tables this question uses, as Table.Column'],
    'window': {'start': 'YYYY-MM-DD or null', 'end': 'YYYY-MM-DD or null (last day included)', 'basis': 'stated | relative | null'},
    'as_of': 'the dated-selection rule, or null',
    'aggregate': {'func': ' | '.join(AGG_FUNCS), 'of': 'what is aggregated', 'per': ['grouping keys']},
    'denominator': 'for a rate or an average: what is in the denominator, or null',
    'rank': {'by': 'what is ranked, or null', 'direction': 'asc | desc | null', 'limit': 'integer or null'},
    'output': 'what the answer should contain',
    'forks': [{'field': 'card field', 'options': ['reading A', 'reading B'], 'chosen': 'the reading taken', 'reason': 'the wording that decides'}],
}

SYSTEM = ('You write intent cards for data-analysis questions before an agent starts working. A card states what the question '
          'requires, field by field, so that each later step of the agent can be checked against one field. Use only the question '
          'and the database description. Never add a constraint the question does not state: use null when it says nothing about a field.')

RULES = '''Rules:
- Name columns exactly as the database description does, as Table.Column.
- date_field: the column the question's time period applies to. When more than one date column could carry the period (for example a creation date and a signing date), choose the one the wording fits, list the others in date_field_alternatives and quote the deciding wording in date_field_reason.
- date_columns: every date or time column of the tables the question uses, whether or not the period applies to it.
- window: the first and the last calendar day of the period, both included. "In April 2023" is 2023-04-01 to 2023-04-30. Null when the question bounds no period. window.basis is "stated" when the question names the calendar period itself (a month, a year, two dates) and "relative" when the period is counted back from a reference date ("the past five months", "the last 4 quarters"), because the exact bounds of a relative period depend on a convention.
- as_of: only when each entity must be given the value of a changing status or record as it stood at a date of its own, such as "the latest status report on or before each grant date". Asking for the most recent or the latest items is a ranking, not an as-of rule. Otherwise null.
- population_unmatched: "keep" when entities with no matching record in a joined table still count (a rate over all patients), "drop" when the question restricts to entities that have the match (opportunities with a signed contract), "unknown" otherwise.
- aggregate.func: mean, median, sum, count, count_distinct, min, max, ratio or none.
- rank.direction: "asc" when the smallest value wins (shortest, lowest, earliest), "desc" when the largest wins; rank.limit is how many items the question asks for.
- forks: every place where the question can reasonably be read two ways and the readings would give different answers.'''


def card_prompt(question: str, context: str = '', max_context: int = 24000) -> str:
    ctx = (context or '').strip()
    if len(ctx) > max_context: ctx = ctx[:max_context] + '\n[description truncated]'
    return (('Database description:\n' + ctx + '\n\n') if ctx else '') + 'Question:\n' + question.strip() + '\n\n' + RULES + \
        '\n\nReply with only the JSON card, in this shape:\n' + json.dumps(TEMPLATE, indent=1)


def _none(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip().lower() in ('', 'null', 'none', 'n/a', 'unknown', 'not specified'))


def _text(v: Any) -> Optional[str]:
    if _none(v): return None
    return v.strip() if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def _list(v: Any) -> List[str]:
    if _none(v): return []
    if isinstance(v, str): return [v.strip()]
    return [x for x in (_text(i) for i in v) if x] if isinstance(v, (list, tuple)) else []


def _iso(v: Any) -> Optional[str]:
    """'2023-04-01', '2023-04' or '2023' -> ISO day (the first day for a month or a year); None when unparseable."""
    if _none(v): return None
    s = str(v).strip()[:10]
    for fmt, n in (('%Y-%m-%d', 10), ('%Y-%m', 7), ('%Y', 4)):
        try: return dt.datetime.strptime(s[:n], fmt).date().isoformat()
        except ValueError: continue
    return None


def normalize_card(raw: Dict[str, Any], question: str = '') -> Dict[str, Any]:
    """Canonical card. Accepts the LLM reply shape (flat date_field_* keys, window.end_inclusive) and the canonical shape."""
    raw = raw if isinstance(raw, dict) else {}
    pop = raw.get('population')
    pop = dict(pop) if isinstance(pop, dict) else {'text': _text(pop) or ''}
    unmatched = str(pop.get('unmatched') or raw.get('population_unmatched') or 'unknown').strip().lower()
    population = {'text': _text(pop.get('text')) or '', 'unmatched': unmatched if unmatched in ('keep', 'drop') else 'unknown'}

    df = raw.get('date_field')
    if isinstance(df, dict): field, alts, reason = df.get('field'), df.get('alternatives'), df.get('reason')
    else: field, alts, reason = df, raw.get('date_field_alternatives'), raw.get('date_field_reason')
    date_field = {'field': _text(field), 'alternatives': [a for a in _list(alts) if a != _text(field)], 'reason': _text(reason) or ''}
    known = _list(df.get('columns') if isinstance(df, dict) else raw.get('date_columns'))
    date_field['columns'] = list(dict.fromkeys(([date_field['field']] if date_field['field'] else []) + date_field['alternatives'] + known))

    w = raw.get('window') if isinstance(raw.get('window'), dict) else {}
    start, end = _iso(w.get('start')), _iso(w.get('end'))
    if end and str(w.get('end_inclusive', 'true')).strip().lower() == 'false':      # half-open end -> last day included
        end = (dt.date.fromisoformat(end) - dt.timedelta(days=1)).isoformat()
    elif end and not _none(w.get('end')):                                             # '2023-04' or '2023' as an end means its last day
        s = str(w.get('end')).strip()
        if len(s) == 7: nxt = dt.date.fromisoformat(end).replace(day=28) + dt.timedelta(days=4); end = (nxt.replace(day=1) - dt.timedelta(days=1)).isoformat()
        elif len(s) == 4: end = f'{s}-12-31'
    basis = str(w.get('basis') or '').strip().lower()
    window = {'start': start, 'end': end, 'basis': (basis if basis in ('stated', 'relative') else 'stated') if (start or end) else None}

    a = raw.get('aggregate')
    a = dict(a) if isinstance(a, dict) else {'of': _text(a) or ''}
    func = str(a.get('func') or 'none').strip().lower().replace(' ', '_')
    func = {'avg': 'mean', 'average': 'mean', 'distinct_count': 'count_distinct', 'nunique': 'count_distinct'}.get(func, func)
    aggregate = {'func': func if func in AGG_FUNCS else 'none', 'of': _text(a.get('of')) or '', 'per': _list(a.get('per'))}

    r = raw.get('rank') if isinstance(raw.get('rank'), dict) else (raw.get('ranking') if isinstance(raw.get('ranking'), dict) else {})
    direction = str(r.get('direction') or '').strip().lower()
    try: limit = int(r.get('limit')) if not _none(r.get('limit')) else None
    except (TypeError, ValueError): limit = None
    rank = {'by': _text(r.get('by') or r.get('metric')), 'direction': direction if direction in ('asc', 'desc') else None, 'limit': limit}

    forks = []
    for f in raw.get('forks') or []:
        if isinstance(f, dict) and not _none(f.get('field')):
            forks.append({'field': str(f['field']).strip(), 'options': _list(f.get('options')), 'chosen': _text(f.get('chosen')) or '',
                          'reason': _text(f.get('reason')) or ''})
    if date_field['alternatives'] and not any(f['field'] == 'date_field' for f in forks):
        forks.append({'field': 'date_field', 'options': [date_field['field'] or ''] + date_field['alternatives'],
                      'chosen': date_field['field'] or '', 'reason': date_field['reason']})
    card = {'population': population, 'filters': _list(raw.get('filters')), 'date_field': date_field, 'window': window,
            'as_of': _text(raw.get('as_of') if 'as_of' in raw else raw.get('as_of_logic')), 'aggregate': aggregate,
            'denominator': _text(raw.get('denominator')), 'rank': rank, 'output': _text(raw.get('output')) or '', 'forks': forks}
    q = question or raw.get('question') or ''
    if q: card['question'] = q
    if isinstance(raw.get('resolution'), dict): card['resolution'] = raw['resolution']      # the date forks resolved against the data (resolve.py)
    return card


def make_card(llm: BaseLLM, question: str, context: str = '', *, model: Optional[str] = None) -> Dict[str, Any]:
    """One LLM call: question + database description -> canonical intent card."""
    out = llm.json(card_prompt(question, context), SYSTEM, model=model, max_tokens=2000, tag='stepcheck.card')
    return normalize_card(out if isinstance(out, dict) else {}, question)


def render_card(card: Dict[str, Any]) -> str:
    """The card as the two-column table shown to people (and, in a card-only condition, to the agent)."""
    w, df, a, r = card['window'], card['date_field'], card['aggregate'], card['rank']
    rows = [('Population', card['population']['text'] or '-')]
    if df['field']:
        fork = f" (fork: {', '.join(df['alternatives'])} also possible; {df['reason']})" if df['alternatives'] else ''
        rows.append(('Date field', df['field'] + fork))
    if w['start'] or w['end']:
        rows.append(('Window', f"{w['start'] or '...'} to {w['end'] or '...'} (inclusive)" + (', counted back from a reference date' if w.get('basis') == 'relative' else '')))
    if card['as_of']: rows.append(('As of', card['as_of']))
    if a['func'] != 'none' or a['of']:
        rows.append(('Aggregate', f"{a['func']} of {a['of']}".strip() + (f" per {', '.join(a['per'])}" if a['per'] else '')))
    if card['denominator']: rows.append(('Denominator', card['denominator']))
    if r['by'] or r['direction']:
        rows.append(('Rank', f"{r['by'] or '-'}, {'smallest' if r['direction'] == 'asc' else 'largest' if r['direction'] == 'desc' else '?'} first"
                     + (f", top {r['limit']}" if r['limit'] else '')))
    for f in card['forks']:
        if f['field'] != 'date_field': rows.append((f"Fork: {f['field']}", f"{' / '.join(f['options'])} -> {f['chosen']} ({f['reason']})"))
    return '\n'.join(['| Intent card | What the question requires |', '|---|---|'] + [f'| {k} | {v} |' for k, v in rows])


def save_card(card: Dict[str, Any], path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(card, indent=2, ensure_ascii=False) + '\n')


def load_card(path) -> Dict[str, Any]:
    return normalize_card(json.loads(Path(path).read_text()))
