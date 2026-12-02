"""Steps 2 and 3 of the method: check each step against the card field it touches, and word the warning.

`Monitor(card).observe(step)` is called after every tool call of the agent and returns the warnings to send
right then; `Monitor.finish()` is called when the agent is about to answer and returns what never happened
(no dated selection, the period never applied). A warning is sent once: the agent can state why and go on.

Two tiers:
  rules  code only, exact: the period on another date column, a window that cuts into the question's period,
         a date literal compared with timestamps, an inner join where the population keeps unmatched entities,
         a ranking in the opposite direction, mean vs median.
  llm    optional, harness-side: one call per step that filters, joins, aggregates or ranks, asking which card
         field each operation touches and whether it contradicts the question (conflict) or takes the other option of
         a fork the card lists (fork). Card details the question does not state, and the exact bounds of a period
         counted back from a reference date, are not enforced.
"""
from __future__ import annotations
import datetime as dt
import json, re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from ..llm import BaseLLM
from .card import FIELDS
from .ops import Op, bare, datey, ops_from_sql, sql_in_python, summarize, tokens
from .resolve import contrasts, reading_for

ASK = 'State why, or compare both results.'
RESOLVED = ('live fork', 'readings agree', 'one usable reading')   # resolution statuses that replace the card's own choice


@dataclass
class Finding:
    field: str            # the card field: date_field | window | population | as_of | aggregate | denominator | rank;
                          # probes also report 'extraction' (a value read out of text)
    used: str             # what the step did
    expected: str         # what the card requires (with the wording that decides, when the card has it)
    advice: str = ASK
    key: str = ''         # a warning with the same key is sent once per run
    kind: str = 'conflict'   # conflict: the step departs from the card | fork: the step commits to one reading of a fork
                             # | absent: the run is about to answer without something the card requires
                             # | defect: a rewrite that should not matter changed the step's result (a probe)
    step: int = -1
    turn: int = -1        # the model turn of that step, when the trajectory records turns
    source: str = 'rule'  # rule | llm
    evidence: str = ''    # the code fragment

    def message(self) -> str:
        return ' '.join(s.strip().rstrip('.') + '.' for s in (self.used, self.expected, self.advice) if s and s.strip())

    def as_dict(self) -> Dict[str, Any]:
        return {'step': self.step, 'turn': self.turn, 'field': self.field, 'kind': self.kind, 'source': self.source, 'key': self.key,
                'message': self.message(), 'evidence': self.evidence}


@dataclass
class State:
    """What the run has done so far, as far as the checks need it."""
    asof_seen: bool = False
    dedup_seen: bool = False
    date_filter_seen: bool = False
    card_field_windows: List[Tuple[Optional[dt.date], Optional[dt.date], str]] = field(default_factory=list)
    timed_columns: Set[str] = field(default_factory=set)     # columns seen holding a time of day other than midnight
    agg_funcs: Set[str] = field(default_factory=set)

    _TIMED = re.compile(r"""["'](\w+)["']\s*:\s*["']\d{4}-\d{2}-\d{2}[T ](\d{2}:\d{2}(?::\d{2})?)""")

    def learn_output(self, text: str):
        for m in self._TIMED.finditer((text or '')[:20000]):
            if m.group(2).strip('0:'): self.timed_columns.add(_norm(m.group(1)))


def _norm(name: str) -> str:
    return re.sub(r'[^a-z0-9]', '', bare(name).lower())


_GENERIC = {'date', 'time', 'datetime', 'the', 'of', 'on', 'a', 'an', 'field', 'column', 's'}


def same_column(used: str, card_field: str) -> bool:
    """Is the column a step used the one the card names? The card may give 'Table.Column' or describe the field in words;
    agents shorten names in the records they build ('created' for createddate)."""
    if not used or not card_field: return False
    u, c = _norm(used), _norm(card_field)
    if u == c: return True
    if len(u) >= 5 and len(c) >= 5 and (c.startswith(u) or u.startswith(c)): return True
    if '.' in card_field and ' ' not in card_field.strip(): return False            # a named column that differs
    tu, tc = tokens(bare(used)), tokens(card_field)
    if tu - _GENERIC: tu, tc = tu - _GENERIC, tc - _GENERIC      # a column named just 'Date' is matched on its own name
    return bool(tu) and tu <= tc


def _d(s: Optional[str]) -> Optional[dt.date]:
    return dt.date.fromisoformat(s) if s else None


def _span(lo, hi) -> str:
    return f"{lo.isoformat() if lo else '...'} to {hi.isoformat() if hi else '...'}"


def _overlaps(lo, hi, start, end) -> bool:
    return not ((hi and start and hi < start) or (lo and end and lo > end))


def _is_the_period(lo, hi, ws, we, relative: bool = False) -> bool:
    """Does a step's window carry the question's period (rather than a coarse prefilter or an unrelated bound)?
    Both ends are bounded and the two windows mostly coincide; for a period counted back from a reference date the
    bounds follow a convention, so any bounded window that meets it counts."""
    if not (lo and hi) or hi < lo or not (ws or we): return False
    if relative or not (ws and we): return _overlaps(lo, hi, ws, we)
    if we < ws: return False
    shared = (min(hi, we) - max(lo, ws)).days + 1
    return shared > 0 and shared / max((hi - lo).days + 1, (we - ws).days + 1) >= 0.5


def rule_findings(card: Dict[str, Any], ops: List[Op], state: State, fork_notices: bool = False) -> List[Finding]:
    """Code-only checks of one step's operations against the card. Updates `state`.

    When the card carries a resolution of its date forks against the data (`resolve.resolve_forks`), the card's own
    choice is not enforced: a step that applies the period to one reading gets a fork notice only if another reading
    selects materially different entities, and the notice states the counts. Without a resolution, the card's choice is
    the reference (a conflict when a step uses another date column), and with `fork_notices` a step on the card's own
    column is reported when the card lists alternatives."""
    out: List[Finding] = []
    df = card['date_field']; cf, alts = df['field'], df['alternatives']
    ws, we = _d(card['window']['start']), _d(card['window']['end'])
    stated = card['window'].get('basis') != 'relative'
    res = card.get('resolution'); resolved = bool(res) and res.get('status') in RESOLVED
    for o in ops:
        if o.kind == 'asof': state.asof_seen = True
        elif o.kind == 'dedup': state.dedup_seen = True
        elif o.kind == 'aggregate':
            state.agg_funcs.add(o.detail.get('func', ''))
            if o.detail.get('func') == 'count_distinct': state.dedup_seen = True
        elif o.kind == 'date_filter':
            state.date_filter_seen = True
            lo, hi = _d(o.detail.get('lo')), _d(o.detail.get('hi'))
            unknown = o.column in ('', '?')
            if resolved:
                # the card does not decide the fork: every reading resolved against the data is a candidate, and a notice
                # is sent only when the reading the step commits to selects materially different entities from another one
                r = None if unknown else reading_for(res, o.column, o.detail.get('table', ''))
                if r is None and not unknown:                          # a derived value, or a column no reading uses
                    # ... unless it is one of the card's own candidates that the resolution could not read as dates (an
                    # integer year column): the period was applied there, and the run must not be told it was not
                    if (lo or hi or o.detail.get('dynamic')) and any(same_column(o.column, c) for c in [cf] + list(df.get('columns') or alts) if c):
                        state.card_field_windows.append((lo, hi, o.column))
                    continue
                if not (ws or we): continue
                if o.detail.get('dynamic'): state.card_field_windows.append((None, None, o.column)); continue
                if not (lo or hi) or (unknown and not _overlaps(lo, hi, ws, we)): continue
                state.card_field_windows.append((lo, hi, o.column))
                other = contrasts(res, r['column']) if r else []
                if other and _is_the_period(lo, hi, ws, we, not stated):
                    base = res['base']['table']
                    alt = '; '.join(f"on {c['column']} it selects {c['entities']}, {c['shared']} of them the same" for c in other[:3])
                    out.append(Finding('date_field', f"Your filter puts the period {_span(lo, hi)} on {o.column}, which selects {r['entities']} {base} records",
                                       f'With the same period, {alt}. The readings answer different questions',
                                       'Decide from the wording of the question and its definitions which event the period belongs to, compute that reading, '
                                       'and give one answer (do not list the other readings as alternatives).', key='date_field:fork', kind='fork', evidence=o.text))
            else:
                if cf and not unknown and not same_column(o.column, cf):
                    # the same period on another date column of the database (T4); names the card does not know are derived values
                    known = any(same_column(o.column, c) for c in df.get('columns') or alts)
                    if known and _is_the_period(lo, hi, ws, we, not stated):
                        why = f' ({df["reason"]})' if df['reason'] else ''
                        out.append(Finding('date_field', f'Your filter puts the period {_span(lo, hi)} on {o.column}',
                                           f'The card puts the period on {cf}{why}', key=f'date_field:{_norm(o.column)}', evidence=o.text))
                    continue
                if not (ws or we): continue
                if o.detail.get('dynamic'): state.card_field_windows.append((None, None, o.column)); continue     # applied, bounds unknown
                if not (lo or hi) or ((unknown or not cf) and not _overlaps(lo, hi, ws, we)): continue
                state.card_field_windows.append((lo, hi, o.column))
                if fork_notices and cf and alts and not unknown and _is_the_period(lo, hi, ws, we, not stated):
                    out.append(Finding('date_field', f'Your filter puts the period {_span(lo, hi)} on {o.column}',
                                       f'The period could also apply to {" or ".join(alts)}, and the two readings select different rows',
                                       'Compare both results, or state why this reading is the right one.', key='date_field:fork', kind='fork', evidence=o.text))
            if unknown or not stated: continue                    # exact bounds are enforced only for a period the question states
            late = ws and lo and lo > ws and not (o.detail.get('lo_open') and lo - dt.timedelta(days=1) == ws)
            early = we and hi and hi < we
            if late or early:
                out.append(Finding('window', f'Your filter on {o.column} keeps {_span(lo, hi)}',
                                   f'The question\'s period is {_span(ws, we)}, both days included',
                                   'State why, or fix the bounds.', key=f'window:{_norm(o.column)}:{lo}:{hi}', evidence=o.text))
            elif we and hi == we and o.detail.get('hi_date_literal') and _norm(o.column) in state.timed_columns:
                nxt = (we + dt.timedelta(days=1)).isoformat()
                out.append(Finding('window', f'Your filter compares {o.column} with the date {we.isoformat()}, but {o.column} holds times of day',
                                   f'Rows on {we.isoformat()} after midnight fall outside "<= {we.isoformat()}", and the period includes that day',
                                   f'Use "< {nxt}", or state why.', key=f'window:boundary:{_norm(o.column)}', evidence=o.text))
        elif o.kind == 'join':
            if o.detail.get('how') == 'inner' and card['population']['unmatched'] == 'keep':
                kind = 'merge (inner by default)' if o.detail.get('default_how') else 'inner join'
                keys = ', '.join(o.detail.get('keys') or []) or 'its keys'
                out.append(Finding('population', f'Your {kind} on {keys} keeps only rows that have a match',
                                   f'The card\'s population is "{card["population"]["text"]}", which keeps entities without a match',
                                   'Compare the row count before and after, or use a left join.', key='population:inner', evidence=o.text))
        elif o.kind == 'rank':
            want, got, lim = card['rank']['direction'], o.detail.get('direction'), o.detail.get('limit')
            picks = lim is not None and lim <= max(card['rank']['limit'] or 1, 1)
            other_metric = datey(o.column) and not datey(card['rank']['by'] or '')        # "latest record" is a dated selection, not the ranking
            if want and got and got != want and picks and not other_metric:
                word = {'asc': 'smallest', 'desc': 'largest'}
                out.append(Finding('rank', f'Your ranking ({o.detail.get("via")}) takes the {word[got]} value' + (f' of {o.column}' if o.column else ''),
                                   f'The card ranks by {card["rank"]["by"] or "the metric"}, {word[want]} first',
                                   'State why, or fix the direction.', key='rank:direction', evidence=o.text))
    want = card['aggregate']['func']
    funcs = {o.detail.get('func') for o in ops if o.kind == 'aggregate'}
    for a, b in (('mean', 'median'), ('median', 'mean')):
        if want == a and b in funcs and a not in funcs:
            out.append(Finding('aggregate', f'Your step computes a {b}', f'The card\'s aggregate is the {a} of {card["aggregate"]["of"] or "the metric"}',
                               key=f'aggregate:{b}', evidence=next(o.text for o in ops if o.kind == 'aggregate' and o.detail.get('func') == b)))
    return out


def finish_findings(card: Dict[str, Any], state: State, sent_keys: Set[str] = frozenset()) -> List[Finding]:
    """What the card requires and no step did, checked when the agent is about to answer."""
    out: List[Finding] = []
    cf = card['date_field']['field']
    ws, we = _d(card['window']['start']), _d(card['window']['end'])
    if card['as_of'] and not state.asof_seen:
        out.append(Finding('as_of', 'No step selects the record in force at each date', f'The card requires: {card["as_of"]}',
                           'Add the dated selection (the latest record on or before each date), or state why a static value is right.',
                           key='as_of:absent', kind='absent'))
    if ws or we:
        on = f' on {cf}' if cf else ''
        if not state.card_field_windows:
            if not any(k.startswith('date_field:') for k in sent_keys):
                what = 'No step filters on a date' if not state.date_filter_seen else f'No step applies the period{on}'
                out.append(Finding('window', what, f'The card bounds the period {_span(ws, we)}{on}',
                                   'Apply the period, or state why it is not needed.', key='window:absent', kind='absent'))
        elif card['window'].get('basis') != 'relative' and not any(k.startswith('window:') for k in sent_keys):
            def wide(lo, hi): return (ws and (lo is None or lo < ws)) or (we and (hi is None or hi > we))
            known = [w for w in state.card_field_windows if w[0] or w[1]]
            if known and len(known) == len(state.card_field_windows) and all(wide(lo, hi) for lo, hi, _ in known):
                lo, hi, col = min(known, key=lambda w: ((w[1] or dt.date.max) - (w[0] or dt.date.min)).days)
                out.append(Finding('window', f'Your tightest filter on {col} keeps {_span(lo, hi)}',
                                   f'The question\'s period is {_span(ws, we)}, both days included',
                                   'Narrow the filter to the period, or state why.', key='window:wide', kind='absent'))
    if card['aggregate']['func'] == 'count_distinct' and not state.dedup_seen:
        out.append(Finding('aggregate', 'No step removes duplicates before counting', f'The card counts distinct {card["aggregate"]["of"] or "entities"}',
                           'Count distinct values, or state why rows are already unique.', key='aggregate:distinct', kind='absent'))
    return out


# ------------------------------------------------------------------ LLM tier

JUDGE_SYSTEM = ('You monitor a data agent while it works on a question. Before it started, the question was reduced to an intent card. '
                'After each step you check the step against the card, one card field per operation. You are precise and you do not nag: '
                'most steps are fine, and exploration is never a conflict.')

JUDGE_RULES = '''For each operation of this step, decide which ONE card field it touches (population, date_field, window, as_of, aggregate, denominator, rank) and whether it departs from that field.
Report a finding only when the step, carried into the final answer, would answer a different question than the one asked:
- "conflict": the step contradicts something the question itself states and the card records: the period on another date column, a different stated period, rows dropped that the question's population includes or rows kept that it excludes, a different ranking basis or direction, a different aggregate or denominator, a static value where the question needs a dated selection.
- "fork": the step takes a reading the card lists as the other option of a fork (forks, date_field.alternatives). Both readings are defensible, so the agent should compare them.
Report nothing for:
- previews, schema inspection, counts for orientation, sanity checks, cleaning or normalising keys, work on a sample or a hand-picked subset;
- a step that is merely incomplete, because a later step can still apply the missing condition;
- a detail the card adds that the question does not state (which column holds a category, an exclusion the question never mentions): that is the card's assumption, not a requirement;
- the exact bounds of a window whose basis is "relative": a period counted back from a reference date has several reasonable conventions (rolling days, calendar months or quarters).
When unsure, report nothing.
Reply with JSON: {"findings": [{"field": "<card field>", "kind": "conflict or fork", "used": "what the step does, at most 20 words", "expected": "what the question requires, at most 20 words"}]}  (an empty list when nothing is to report)'''


def llm_findings(llm: BaseLLM, card: Dict[str, Any], code: str, ops: List[Op], output: str = '', already: List[str] = (),
                 model: Optional[str] = None) -> List[Finding]:
    slim = {k: v for k, v in card.items() if k != 'question'}
    user = ('Question:\n' + str(card.get('question', '')).strip()[:2000] + '\n\nIntent card:\n' + json.dumps(slim, ensure_ascii=False) +
            '\n\nThe step the agent just ran:\n' + code.strip()[:3000] + '\n\nOperations found in it:\n- ' + '\n- '.join(summarize(ops)) +
            ('\n\nStart of its output:\n' + output.strip()[:600] if output and output.strip() else '') +
            ('\n\nWarnings already sent in this run (do not repeat them):\n- ' + '\n- '.join(already) if already else '') + '\n\n' + JUDGE_RULES)
    reply = llm.json(user, JUDGE_SYSTEM, model=model, max_tokens=700, tag='stepcheck.judge')
    out = []
    for f in (reply.get('findings') if isinstance(reply, dict) else None) or []:
        if not isinstance(f, dict) or f.get('field') not in FIELDS or not f.get('used') or not f.get('expected'): continue
        fork = str(f.get('kind', '')).strip().lower() == 'fork'
        out.append(Finding(f['field'], 'Your step: ' + str(f['used'])[:240], ('The other reading: ' if fork else 'The question: ') + str(f['expected'])[:240],
                           'Compare both results, or state why this reading is the right one.' if fork else ASK,
                           key=f'{f["field"]}:llm', kind='fork' if fork else 'conflict', source='llm'))
    return out[:2]


# ------------------------------------------------------------------ probe results as warnings

def _cap(s: str) -> str:
    """First letter in upper case; the rest as written (str.capitalize would lower-case the quoted values)."""
    return s[:1].upper() + s[1:]


def _impact_text(r: Dict[str, Any], how: str) -> str:
    """What repairing the defect does to the statement's result, when that was measured."""
    im = r.get('impact')
    if not im: return ''
    if im.get('ranked'): return f" {how} the top row is {im['top_repaired'] or 'empty'}, not {im['top'] or 'empty'}."
    if im.get('now') is not None: return f" {how} your query returns {im['now']}, not {im['was']}."
    return f" {how} your query returns {im['rows_repaired']} rows, not {im['rows']}."


def probe_finding(r: Dict[str, Any]) -> Optional[Finding]:
    """A material probe result, worded for the agent. The limit probe is worded where its result is consumed."""
    p = r['probe']
    if p == 'date_parse':
        lo, hi = r['window']
        parts = []
        if r['missed']: parts.append(f"misses {r['missed']} of them" + (f" (for example '{r['missed_examples'][0]}')" if r['missed_examples'] else ''))
        if r['extra']: parts.append(f"keeps {r['extra']} outside the period" + (f" (for example '{r['extra_examples'][0]}')" if r['extra_examples'] else ''))
        cause = r.get('cause')
        mix = f" {r['column']} holds times of day, and a comparison with a date stops at midnight." if cause == 'boundary' else \
            f" {r['column']} mixes {r['formats']} date formats." if r['formats'] > 1 else f" {r['column']} holds times of day." if r['missed'] else ''
        found = r.get('formats_found') or []
        fmt_text = (f" The values parse with these formats: {', '.join(repr(f) for f in found)}" + (f" ({r['unread']} values parse with none of them)" if r.get('unread') else '') + '.') if found and cause != 'boundary' else ''
        advice = 'Compare with the start of the next day, or state why those rows do not count.' if cause == 'boundary' else \
            ('Parse with all of them before filtering, or state why those rows do not count.' if found else 'Add the missing formats to the parser, or state why those rows do not count.') if cause == 'formats' else \
            ('Parse with these formats before filtering, or state why the filter is right.' if found else 'Parse the dates before filtering, or state why the filter is right.')
        where = f" ({r['how']} in Python)" if r.get('lang') == 'python' else ''
        return Finding('window', f"Your filter on {r['table']}.{r['column']}{where} keeps {r['kept']} rows",
                       f"{r['in_window']} rows have a date from {lo or '...'} to {hi or '...'} once the values are parsed: the filter " + ' and '.join(parts) + '.' + mix
                       + fmt_text + _impact_text(r, 'On parsed dates'),
                       advice,
                       key=f"date_parse:{r.get('lang', 'sql')}:{r['table']}.{r['column']}".lower(), kind='defect')
    if p == 'join_keys':
        ex = f" (for example '{r['examples'][0][0]}' and '{r['examples'][0][1]}')" if r['examples'] else ''
        some = f" of a sample of {r['left_keys']}" if r.get('sampled') else ''
        from .probe import KEY_CODE
        code = KEY_CODE.get(r['rule'])
        return Finding('population', f"Your {'lookup' if r.get('lang') == 'python' else 'join'} {r['left']} = {r['right']} matches {r['agent']} keys{some}",
                       f"With keys {r['rule']}, {r['canonical']} match: {r['canonical'] - r['agent']} keys are lost to formatting{ex}." + _impact_text(r, 'With canonical keys'),
                       (f'Apply the same rule to both sides before joining (in Python: {code}), or state why the unmatched rows should be dropped.' if code
                        else 'Canonicalise the keys before joining, or state why the unmatched rows should be dropped.'),
                       key=f"join_keys:{r['left']}:{r['right']}".lower(), kind='defect')
    if p == 'join_match':
        what = 'lookup' if r.get('lang') == 'python' else 'join'
        pct = round(100 * r['matched'] / max(r['smaller_side'], 1))
        ex = f" (for example '{r['examples'][0]}' and '{r['examples'][1]}' have no partner)" if all(r['examples']) else ''
        some = ' in a sample' if r.get('sampled') else ''
        used = f"Your {what} {r['left']} = {r['right']} finds a partner for {r['matched']} of {r['smaller_side']} keys{some} ({pct}%)"
        key = f"join_match:{r['left']}:{r['right']}".lower()
        fix = r.get('fix')
        if fix:
            # a rewrite of the keys that the data verified (dabcheck.propose): matched keys it was not derived from,
            # kept every pair that matched before, kept distinct ids distinct. Sent whatever the cause looked like.
            ex = f" For example '{fix['examples'][0][0]}' now pairs with '{fix['examples'][0][1]}'." if fix.get('examples') else ''
            return Finding('population', used,
                           f"A rewrite of the keys matches {fix['matched_after']} of {fix['smaller_side']}: {fix['why'].rstrip('.')}. It was checked on the data: "
                           f"it pairs {fix['unseen_gained']} of {fix['unseen_unmatched']} unmatched keys that were held back when it was written, keeps the pairs that "
                           f"matched before, and keeps distinct ids distinct.{ex}\n{fix['left_src'].strip()}\n{fix['right_src'].strip()}",
                           f"Apply left() to {r['left']} and right() to {r['right']} before joining, or state why the unmatched rows should be dropped.",
                           key=key, kind='defect')
        if r.get('cause') == 'coverage':
            # Keys written the same way on both sides: the tables hold different entities (one is a sample of the other,
            # or neither covers the other). That is a property of the data and not a defect of the step, and telling the
            # agent to decode keys sends it away from a join that is right, so nothing is sent; the probe log keeps it.
            return None
        return Finding('population', used,
                       f"Trimming, case and embedded integer ids match no more{ex}. If the two columns name the same entities, they encode them differently",
                       'Decode the keys before joining, or state why the rest should be dropped.', key=key, kind='defect')
    if p == 'extract':
        target = f"{r['table']}.{r['column']}"
        base = r['matched'] + r['missed']
        used = f"Your pattern {r['pattern']} matches {r['matched']} of the {base} values of {target} that mention '{r['anchor']}'" if r['anchor'] and r['missed'] \
            else f"Your pattern {r['pattern']} matches {r['matched']} values of {target}"
        parts = []
        if r['missed']: parts.append(f"{r['missed']} mention '{r['anchor']}' and do not match" + (f" (for example '{r['missed_examples'][0]}')" if r['missed_examples'] else ''))
        if r['truncated']:
            ex = r['truncated_examples'][0] if r['truncated_examples'] else None
            parts.append(f"in {r['truncated']} the digits it captures are part of a longer number" + (f" ('{ex[0]}' is read as {ex[1]})" if ex else ''))
        fix = r.get('fix')
        advice = (f"A wider pattern, r'{fix['pattern']}' (take the first group that is not empty, remove the commas), reads "
                  f"{fix['matched'] - fix['truncated']} of the {fix['of']} values in full. Use it, or state why those values do not count.") if fix \
            else 'Widen the pattern, or state why those values do not count.'
        return Finding('extraction', used + (' (sample)' if r.get('sampled') else ''), _cap('; '.join(parts)),
                       advice,
                       key=f"extract:{target}:{r['anchor'] or r['pattern'][:24]}".lower(), kind='defect')
    if p == 'filter_values':
        target = f"{r['table']}.{r['column']}"
        kept, said, todo, moved = [], [], [], {}
        for g in r['tests']:
            test = f"{'=' if g['op'] in ('eq', '==') else 'LIKE' if g['op'] == 'like' else g['op']} '{g['literal']}'"
            kept.append(f"{test} keeps {g['rows']} rows")
            if g.get('near_rows'):
                n = g['near_rows']; how = 'only in case' if g.get('case_only') else 'only in spacing, punctuation or case'
                said.append(f"{n} more row{'s' if n != 1 else ''} hold{'' if n != 1 else 's'} a value that differs from '{g['literal'].strip('%')}' {how} "
                            f"(for example '{g['near_examples'][0]}')")
                todo.append('whether they count is for the question and the database description to say: if the description says such values are noisy '
                            'or duplicated, compare on a normalised form (lower case, letters and digits only); if nothing says so, keep the exact value and your filter')
            if g.get('inside_rows'):
                said.append(f"{g['inside_rows']} rows hold '{g['literal']}' as one item of a longer value (for example '{g['inside_examples'][0]}')")
                todo.append('match it as an item of the value (split the list, or LIKE)')
            for e in (g.get('elsewhere') or [])[:1]:
                moved.setdefault(f"{e['table']}.{e['column']}", []).append((g['literal'].strip('%'), e))
        for col, hits in moved.items():
            names = ', '.join(f"'{l}'" for l, _ in hits)
            counts = ', '.join(f"{e['rows']}" for _, e in hits)
            scope = '' if hits[0][1].get('whole_table') else f" in a sample of {hits[0][1]['scanned']} rows"
            said.append(f"no value of {target} contains {names}; {col} does ({counts} rows{scope})")
            todo.append(f'check whether the condition belongs on {col}')
        if not said: return None
        how = 'In Python, your test' if r.get('lang') == 'python' else 'Your filter'
        return Finding('population', f"{how} on {target} {'; '.join(kept)}", _cap('; '.join(said)) + '.' + _impact_text(r, 'With those rows included'),
                       _cap('; '.join(dict.fromkeys(todo)) + '.'),
                       key=f"filter_values:{target}:{_norm(r['tests'][0]['literal'])}".lower(),      # one notice per text, whatever its spelling
                       kind='defect' if any(not g['rows'] for g in r['tests']) else 'fork')      # rows kept and other spellings exist: two readings
    if p == 'exclusion':
        ex = f" (for example '{r['examples'][0]}')" if r.get('examples') else ''
        return Finding('population', f"Your condition {r['condition']} drops {r['dropped']} of {r['rows']} rows",
                       f"Those rows hold {r['table']}.{r['column']} values matching '{r['core']}'{ex}. The question does not state this exclusion",
                       'Keep these rows unless the question or the database description excludes them; if you drop them, name the wording that does.',
                       key=f"exclusion:{r['table']}.{r['column']}:{r['core']}".lower(), kind='fork')
    if p == 'keyword_scope':
        ex = f" (for example {', '.join(repr(x) for x in r['examples'][:2])})" if r.get('examples') else ''
        return Finding('population', f"Your test for '{r['keyword']}' on {r['table']}.{'/'.join(r['tested'])} keeps {r['kept']} entities",
                       f"{r['extra']} other {r['table']} entities mention '{r['keyword']}' in {r['linked']} (linked by {r['key']}) but not in "
                       f"{'/'.join(r['tested'])}{ex}",
                       f"Decide whether the category the question asks about can be stated in {r['linked'].split('.')[0]}, and include those entities if so; otherwise say why the test on {'/'.join(r['tested'])} is enough.",
                       key=f"keyword_scope:{r['table']}".lower(), kind='fork')
    if p == 'date_column':
        alt ='; '.join(f"with the period on {a['other']} returns {a['rows']} rows, {a['shared']} of them the same" for a in r['alternatives'])
        return Finding('date_field', f"Your query puts the period on {r['column']} and returns {r['rows']} rows",
                       f'The same query {alt}. The readings answer different questions',
                       'Decide from the wording of the question and its definitions which event the period belongs to, compute that reading, '
                       'and give one answer (do not list the other readings as alternatives).', key='date_field:fork', kind='fork')
    return None


# ------------------------------------------------------------------ forks checked against the final answer
# A fork probe re-ran a statement under another reading. Sent while the agent works, such a notice fires also where
# the other reading does not matter (replay: most date-field and keyword notices landed on passing runs). Checked at the
# end instead, it is sent only when the answer rests on that statement (values of its result appear in the answer) and
# the other reading changes them, and it names the rows that change (a why-not: what the answer leaves out).

DEFERRED = ('date_column', 'exclusion', 'keyword_scope')
_NUM = re.compile(r'-?\d[\d,]*(?:\.\d+)?')
_STOP = {'the', 'and', 'for', 'with', 'from', 'that', 'this', 'are', 'was', 'were', 'not', 'none', 'null', 'true', 'false', 'yes'}


def answer_tokens(text: str) -> Set[str]:
    """Numbers (as written, without separators, rounded) and words of three or more characters, lower case."""
    out: Set[str] = set()
    for m in _NUM.finditer(text or ''):
        v = m.group().replace(',', '')
        if len(v.lstrip('-').replace('.', '')) < 2: continue                  # single digits match anything
        out.add(v)
        try:
            f = float(v); out.update({f'{f:.2f}', f'{f:.1f}', str(int(round(f)))})
        except ValueError: pass
    out |= {w.lower() for w in re.findall(r'[A-Za-z][\w.@/>-]{2,}', text or '')} - _STOP
    return out


def _rows_tokens(rows) -> Set[str]:
    return answer_tokens(' | '.join(' '.join(map(str, r)) for r in rows or []))


def _first_names(rows, k: int = 2) -> List[str]:
    out = []
    for r in rows or []:
        cell = next((c for c in r if re.search(r'[A-Za-z]{2}', str(c))), r[0] if r else '')
        if cell and cell not in out: out.append(str(cell)[:60])
        if len(out) >= k: break
    return out


def _as_written(token: str, answer: str) -> str:
    """The word of the answer a token was read from ('005Wt000003NJgAIAW' for 'wt000003njgaiaw')."""
    m = re.search(r'[\w.@/>-]*' + re.escape(token) + r'[\w.@/>-]*', answer or '', re.I)
    return m.group(0) if m else token


def _shown(tokens: Set[str], answer: str, k: int = 3) -> List[str]:
    """Up to k values of the answer, as written there, names and ids before numbers, each once."""
    out: List[str] = []
    for t in sorted(tokens, key=lambda t: (bool(re.match(r'-?\d', t)), t)):
        m = re.search(r'[\w.@/>-]*' + re.escape(t) + r'[\w.@/>-]*', answer or '', re.I)
        if m and m.group(0).strip('.') not in out: out.append(m.group(0).strip('.'))
        if len(out) >= k: break
    return out


def answer_fork(r: Dict[str, Any], answer: str, step: int) -> Optional[Finding]:
    """The fork of probe result `r`, worded for the moment the agent is about to answer, or None when the answer does
    not rest on the statement or the other reading would not change it."""
    A = answer_tokens(answer)
    if not A: return None
    tail = 'Check that reading with one query, decide from the wording of the question which reading it asks for, and answer with that one; say in one line why.'
    if r['probe'] == 'date_column':
        used = A & _rows_tokens(r.get('base_sample'))
        if not used: return None
        for alt in r['alternatives']:
            gone = used - _rows_tokens(alt.get('sample'))
            if not gone: continue
            ex = _first_names(alt.get('sample'))
            ex_t = f" (for example {', '.join(repr(x) for x in ex)})" if ex else ''
            return Finding('date_field', f"Your answer rests on step {step}, which puts the period on {r['column']}",
                           f"With the period on {alt['other']}, the same query returns {alt['rows']} rows{ex_t}, and values your answer gives "
                           f"({', '.join(_shown(gone, answer))}) are not among them", tail, key=f"answer:date_column:{r['column']}".lower(), kind='fork')
        return None
    if r['probe'] == 'exclusion':
        if not (A & _rows_tokens(r.get('base_sample'))): return None
        left_out = [x for x in _first_names(r.get('alt_sample'), 3) if not (answer_tokens(x) & A)]
        if not left_out: return None
        return Finding('population', f"Your answer rests on step {step}, whose condition {r['condition']} drops {r['dropped']} of {r['rows']} rows",
                       f"Among them {', '.join(repr(x) for x in left_out[:2])}, which your answer leaves out. The question does not state this exclusion",
                       'Check with one query whether keeping these rows changes your answer; keep them unless the question or the database description '
                       'excludes them, and say in one line why.', key=f"answer:exclusion:{r['table']}.{r['column']}".lower(), kind='fork')
    if r['probe'] == 'keyword_scope':
        missing = [x for x in r.get('examples') or [] if x.lower() not in (answer or '').lower()]
        if not missing: return None
        return Finding('population', f"Your answer lists {r['table']} entities whose {'/'.join(r['tested'])} mention '{r['keyword']}'",
                       f"{r['extra']} other entities mention '{r['keyword']}' only in {r['linked']} (for example {', '.join(repr(x) for x in missing[:2])}); "
                       'your answer does not include them',
                       'Check them with one query; include those that are what the question asks for, and say in one line why.',
                       key=f"answer:keyword_scope:{r['table']}".lower(), kind='fork')
    return None


def limit_finding(r: Dict[str, Any], from_step: int, consumed: bool) -> Finding:
    used = f"This step computes on the result of step {from_step}, which LIMIT {r['limit']} cut to {r['limit']} of {r['full']} rows" if consumed else \
        f"Your query returned {r['limit']} rows because of LIMIT {r['limit']}"
    return Finding('population', used, f"Without the limit the same query has {r['full']} rows" if not consumed else
                   f"The other {r['full'] - r['limit']} rows never reach the computation",
                   'Re-run the query without the limit, or state why a sample is enough.', key=f'limit:{from_step}', kind='defect')


# ------------------------------------------------------------------ the monitor

class Monitor:
    """Card + run state. `observe(step)` after each tool call, `finish()` before the answer; both return the new warnings."""

    def __init__(self, card: Dict[str, Any], llm: Optional[BaseLLM] = None, *, rules: bool = True, fork_notices: bool = False,
                 probes=None, max_llm_calls: int = 6, model: Optional[str] = None, mute: Tuple[str, ...] = (), defer_forks: bool = False):
        self.card = card; self.llm = llm; self.rules = rules; self.fork_notices = fork_notices
        self.mute = set(mute)            # kinds of warning (the key's first part: window, as_of, ...) that are never sent
        self.defer_forks = defer_forks   # fork probes (DEFERRED) are kept and checked against the final answer in finish()
        self.deferred: List[Tuple[int, Dict[str, Any]]] = []
        if probes is not None:          # what the question itself states, so that an exclusion it names is not reported
            probes.question = ' '.join([str(card.get('question') or '')] + [str(f) for f in card.get('filters') or []])
        self.probes = probes;self.truncated: Dict[str, Tuple[int, Dict[str, Any]]] = {}; self.probe_log: List[Dict[str, Any]] = []
        self.open: Dict[str, Tuple[int, Dict[str, Any]]] = {}      # date-filter defects no later step has redone, by column
        self.key_tables: Dict[str, List[str]] = {}                 # stored result name -> the tables its query read
        self.tables_seen: List[str] = []; self._py_defects: Set[str] = set()
        self.resolved: List[str] = []
        self.max_llm_calls = max_llm_calls; self.model = model
        self.state = State(); self.sent: List[Finding] = []; self.keys: Set[str] = set(); self.judged: Set[tuple] = set()
        self.llm_calls = 0; self.steps = 0; self.steps_with_ops = 0; self.errors: List[str] = []

    def _new(self, found: List[Finding], index: int, turn: int = -1) -> List[Finding]:
        new = []
        for f in found:
            if f.key in self.keys or f.key in self.mute or f.key.split(':')[0] in self.mute: continue     # a kind, or one exact key
            if f.source == 'llm' and any(s.field == f.field for s in self.sent + new): continue     # one voice per field
            f.step = index; f.turn = turn if turn > 0 else index; self.keys.add(f.key); new.append(f)
        self.sent += new
        return new

    def observe(self, step) -> List[Finding]:
        ops = step.ops(); self.steps += 1
        self.state.learn_output(step.output)
        found = rule_findings(self.card, ops, self.state, self.fork_notices)     # always run: it also tracks what the run has done
        if not self.rules: found = []
        decisive = [o for o in ops if o.kind in ('date_filter', 'filter', 'join', 'aggregate', 'rank')]
        if decisive: self.steps_with_ops += 1
        turn = getattr(step, 'turn', 0) or step.index
        probed = self._probe(step)
        for o in ops:        # the agent redoes the date handling in code: the defect is closed, unless the new filter is defective too
            col = _norm(o.column)
            if o.kind != 'date_filter' or o.lang != 'python' or col not in self.open or col in self._py_defects: continue
            strings = any(p['via'] == 'string' for p in o.detail.get('preds') or [])
            if not strings or (self.probes is not None and col in {c.lower() for c in self.probes.clean}):
                del self.open[col]; self.resolved.append(o.column)
        new = self._new(probed + found, step.index, turn)                # probe evidence first: it is the more specific wording
        sig = tuple(sorted(summarize(decisive)))
        if self.llm is not None and decisive and sig not in self.judged and self.llm_calls < self.max_llm_calls:
            self.judged.add(sig); self.llm_calls += 1
            try: more = llm_findings(self.llm, self.card, step.code(), ops, step.output, [f.message() for f in self.sent], self.model)
            except Exception as e: more = []; self.errors.append(f'{type(e).__name__}: {e}'[:200])     # a judge error is not a warning
            new += self._new(more, step.index, turn)
        return new

    def _tables_for(self, sources) -> List[str]:
        """Tables behind the sources the extractor traced: 'table:x' from SQL in the same code, or a stored result's query."""
        out: List[str] = []
        for s in sources or []:
            out += [s[6:]] if s.startswith('table:') else self.key_tables.get(s, [])
        return list(dict.fromkeys(out))

    def _probe(self, step) -> List[Finding]:
        """Counterfactual probes on this step. SQL statements are re-run under a rewrite; Python date filters and joins are
        evaluated from the code without running it. A LIMIT that cut rows is reported where its result is consumed."""
        self._py_defects = set()
        if self.probes is None: return []
        from ..methods import tables_in
        out: List[Finding] = []
        code = step.code()
        for key, (idx, r) in list(self.truncated.items()):
            if key and key in code: out.append(limit_finding(r, idx, True)); del self.truncated[key]
        embedded = [q for lang, c in step.blocks if lang == 'python' for q in sql_in_python(c)]
        statements = [c for lang, c in step.blocks if lang == 'sql'] + embedded
        key = getattr(step, 'result_key', '')
        for sql in statements[:4]:
            tables = tables_in(sql)
            self.tables_seen += [t for t in tables if t not in self.tables_seen]
            if key and sql not in embedded: self.key_tables.setdefault(key, []).extend(tables)
            found = self.probes.run(sql, ops_from_sql(sql), db=getattr(step, 'db', ''), resolution=self.card.get('resolution'))
            for col in self.probes.sound:              # the agent redid the filter soundly in SQL: the earlier defect is closed
                if _norm(col) in self.open: del self.open[_norm(col)]; self.resolved.append(col)
            for r in found:
                self.probe_log.append(dict(r, step=step.index))
                if r['probe'] == 'limit':
                    if key: self.truncated[key] = (step.index, r)                       # wait and see whether a later step uses it
                    elif sql in embedded and r['limit'] >= 50 and any(o.lang == 'python' and o.kind in ('aggregate', 'join', 'rank', 'date_filter', 'dedup')
                                                                      for o in step.ops()):
                        out.append(limit_finding(r, step.index, False))                 # the same script goes on to compute on the cut rows
                elif self.defer_forks and r['probe'] in DEFERRED:
                    self.deferred.append((step.index, r))
                else:
                    f = probe_finding(r)
                    if f is not None: f.evidence = sql[:200]; out.append(f)
                    if r['probe'] == 'date_parse': self.open.setdefault(_norm(r['column']), (step.index, r))
        for lang, c in step.blocks:
            if lang == 'mongo':
                try: coll = json.loads(c).get('collection')
                except (ValueError, AttributeError): coll = None
                if coll:
                    if coll not in self.tables_seen: self.tables_seen.append(coll)
                    if key: self.key_tables.setdefault(key, []).append(coll)
            if lang != 'python': continue
            # the tables whose rows this code reads: the stored results it names, else the SQL it runs itself, else all seen so far
            named = [t for k, ts in self.key_tables.items() if k in c for t in ts]
            hint = named or [t for q in sql_in_python(c) for t in tables_in(q)] or (list(self.tables_seen) if not self.key_tables else [])
            for r in self.probes.run_python(c, [o for o in step.ops() if o.lang == 'python'], hint, self._tables_for):
                self.probe_log.append(dict(r, step=step.index))
                f = probe_finding(r)
                if f is not None: f.evidence = c[:200]; out.append(f)
                if r['probe'] == 'date_parse':
                    col = _norm(r['column']); self._py_defects.add(col)
                    self.open[col] = (step.index, r)                                    # the latest defective filter is the one the answer rests on
        return out

    def finish(self, index: int = -1, turn: int = -1, answer: str = '') -> List[Finding]:
        still = []
        if self.defer_forks and answer:            # forks that the answer rests on and that would change it
            for idx, r in reversed(self.deferred):            # the latest statement of a kind is the one the answer rests on
                f = answer_fork(r, answer, idx)
                if f is not None and f.key not in {x.key for x in still}: still.append(f)
        for col, (idx, r) in self.open.items():          # the answer still rests on a filter that drops or adds rows
            what = ' and '.join(x for x in (f"misses {r['missed']} rows" if r['missed'] else '', f"keeps {r['extra']} outside the period" if r['extra'] else '') if x)
            still.append(Finding('window', f"Your answer rests on the filter of step {idx} on {r['table']}.{r['column']}, which {what}",
                                 'No later step parsed the dates', 'Redo the filter on parsed dates before answering, or state why the answer does not depend on it.',
                                 key=f"open:{r['table']}.{r['column']}".lower(), kind='defect'))
        if self.probes is not None and answer and (self.fork_notices or self.defer_forks):
            try: groups = self.probes.group_columns(answer, self.tables_seen)
            except Exception as e: groups = []; self.errors.append(f'group_columns: {type(e).__name__}: {e}'[:160])
            for r in groups:
                self.probe_log.append(dict(r, step=index))
                ex = '; '.join(f"{v} -> {', '.join(bs[:3])}" for v, bs in list(r['split'].items())[:3])
                still.append(Finding('population', f"Your answer's groups ({', '.join(r['labels'][:4])}) are values of {r['column']}",
                                     f"{r['other']} names the same thing more finely and splits those rows differently ({ex})",
                                     'Decide from the wording of the question which column it groups by, and answer with that one; say in one line why.',
                                     key=f"answer:group_column:{r['column']}:{r['other']}".lower(), kind='fork'))
        return self._new(still + (finish_findings(self.card, self.state, self.keys) if self.rules else []), index, turn)


def replay(steps: list, card: Dict[str, Any], llm: Optional[BaseLLM] = None, **kw) -> Dict[str, Any]:
    """Run a finished trajectory through the monitor: which warnings would have been sent, and at which step."""
    mon = Monitor(card, llm, **kw)
    last = -1
    for s in steps:
        if s.final: mon.finish(s.index, getattr(s, 'turn', 0))       # the answer step: absence checks fire before the answer is accepted
        else: mon.observe(s)
        last = s.index
    if not any(s.final for s in steps): mon.finish(last + 1)
    return {'steps': len(steps), 'steps_with_ops': mon.steps_with_ops, 'llm_calls': mon.llm_calls, 'errors': mon.errors,
            'warnings': [f.as_dict() for f in mon.sent], 'first_warning_step': min((f.step for f in mon.sent), default=None),
            'fields': sorted({f.field for f in mon.sent}), 'kinds': sorted({f.kind for f in mon.sent}), 'probes': mon.probe_log,
            'open_defects': sorted(mon.open), 'resolved_defects': sorted(set(mon.resolved))}
