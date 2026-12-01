"""Intent card per question (spec Sec. 5.1), built once before any agent run and frozen.

Input: the exact question, the description and hints (the same strings as the agent prompt), the SQL
schemas and MongoDB field names. No validator, ground truth, previous answers or review data.
The prompt makes the model list every column that could fill a field before it chooses, and records
the competing readings as forks. Prompt examples are synthetic.
"""
from __future__ import annotations
import hashlib, json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..sqlverify.schema import render_schema

CARD_KEYS: Tuple[str, ...] = ('population', 'filters', 'event_date_field', 'time_window', 'as_of_logic', 'aggregate',
                              'denominator', 'group_by', 'ranking', 'output', 'forks')
_LISTS = ('filters', 'group_by', 'output', 'forks')

SYSTEM = ('You extract the precise analytical intent of a data question as a structured card. Never invent details '
          'that are absent from the question, the description or the hints. Reply with JSON only.')

TEMPLATE = {
    'candidates': {'<field>': ['every schema column (table.column) that could fill this field']},
    'population': 'which entities are counted or aggregated, as a sentence (tables, joins)',
    'filters': ['each filter condition in words'],
    'event_date_field': 'table.column the time window applies to, or null',
    'time_window': {'start': 'ISO date or null', 'end': 'ISO date or null', 'end_inclusive': 'true|false'},
    'as_of_logic': 'a "latest record on or before X" / status-as-of rule, or null',
    'aggregate': 'the aggregate computed (count distinct X, sum of Y, average of Z, ...)',
    'denominator': 'for ratios and averages: what is in the denominator, or null',
    'group_by': ['grouping keys'],
    'ranking': {'metric': 'what is ranked, or null', 'direction': 'asc|desc|null', 'limit': 'integer or null'},
    'output': ['the reported value(s)'],
    'forks': [{'field': '<card field>', 'options': [{'reading': 'short name of one reading', 'columns': ['table.column']}],
               'preferred': '<one of the readings>', 'reason': 'why the question favours it, citing its words'}],
}

EXAMPLE = ('Example (invented schema): table orders(id, created_at, shipped_at, total); question "What was the total '
           'value of orders shipped in March 2020?". Both orders.created_at and orders.shipped_at could fill '
           'event_date_field, so the card has the fork {"field": "event_date_field", "options": [{"reading": "order '
           'placed", "columns": ["orders.created_at"]}, {"reading": "order shipped", "columns": ["orders.shipped_at"]}], '
           '"preferred": "order shipped", "reason": "the question says shipped"} and time_window {"start": '
           '"2020-03-01", "end": "2020-03-31", "end_inclusive": true}.')


def question_and_description(root: Path, ds: str, q: int) -> Tuple[str, str]:
    """The question and the description + hints, exactly as `codex104/run.py: prompt()` builds them."""
    d = Path(root) / ('query_' + ds)
    v = json.loads((d / f'query{q}/query.json').read_text())
    question = (v if isinstance(v, str) else v['query']).strip()
    description = (d / 'db_description.txt').read_text().strip() + '\n\n' + (d / 'db_description_withhint.txt').read_text().strip()
    return question, description


def _render_schemas(schemas: Dict[str, Any], mongo: Optional[Dict[str, List[str]]]) -> str:
    parts = []
    for alias, sc in (schemas or {}).items():
        parts.append(f'-- database {alias}\n' + (render_schema(sc) if not isinstance(sc, str) else sc))
    for coll, fields in (mongo or {}).items():
        parts.append(f'-- MongoDB collection {coll}\n  fields: ' + ', '.join(fields))
    return '\n\n'.join(parts) or '(no schema available)'


def card_prompt(question: str, description: str, schemas: Dict[str, Any], mongo: Optional[Dict[str, List[str]]] = None) -> str:
    return (f'Schema:\n{_render_schemas(schemas, mongo)}\n\nDescription and hints:\n{description}\n\nQuestion:\n{question}\n\n'
            'Fill the intent card for this question. First, under "candidates", list every schema column that could fill '
            'event_date_field, filters, population, aggregate, denominator, group_by and ranking. Then choose. Whenever more '
            'than one column or reading is plausible for a field, add a fork with every option, the preferred reading and '
            'the reason. Use null where the question says nothing.\n'
            f'{EXAMPLE}\n\nCard format:\n{json.dumps(TEMPLATE)}\nReply with the JSON card only.')


def empty_card(reason: str) -> Dict[str, Any]:
    card: Dict[str, Any] = {k: ([] if k in _LISTS else None) for k in CARD_KEYS}
    card.update(status='empty', reason=reason)
    return card


def _normalize(raw: Dict[str, Any]) -> Dict[str, Any]:
    card = dict(raw)
    for k in CARD_KEYS:
        if k not in card or card[k] is None: card[k] = [] if k in _LISTS else None
        elif k in _LISTS and not isinstance(card[k], list): card[k] = [card[k]]
    tw = card.get('time_window')
    if isinstance(tw, dict) and isinstance(tw.get('end_inclusive'), str):
        tw['end_inclusive'] = tw['end_inclusive'].strip().lower() != 'false'
    rk = card.get('ranking')
    if isinstance(rk, dict) and isinstance(rk.get('limit'), str):
        s = rk['limit'].strip()
        rk['limit'] = int(s) if s.isdigit() else None
    for f in card['forks']:
        if isinstance(f, dict):
            for o in f.get('options') or []:
                if isinstance(o, dict) and isinstance(o.get('columns'), str): o['columns'] = [o['columns']]
    card['status'] = 'ok'
    return card


def validate_card(card: Dict[str, Any]) -> List[str]:
    """Errors in a card (empty when valid)."""
    if not isinstance(card, dict): return ['card is not an object']
    errs = [f'missing key {k}' for k in CARD_KEYS if k not in card]
    for k in ('time_window', 'ranking'):
        if card.get(k) is not None and not isinstance(card.get(k), dict): errs.append(f'{k} is not an object')
    forks = card.get('forks')
    if forks is not None and not isinstance(forks, list): errs.append('forks is not a list')
    for i, f in enumerate(forks if isinstance(forks, list) else []):
        if not isinstance(f, dict): errs.append(f'fork {i} is not an object'); continue
        if f.get('field') not in CARD_KEYS: errs.append(f'fork {i}: unknown field {f.get("field")!r}')
        opts = f.get('options')
        if not isinstance(opts, list) or not opts: errs.append(f'fork {i}: no options'); continue
        readings = []
        for o in opts:
            if not isinstance(o, dict) or not isinstance(o.get('reading'), str) or not isinstance(o.get('columns'), list):
                errs.append(f'fork {i}: option must be {{reading, columns[]}}'); continue
            readings.append(o['reading'])
        if f.get('preferred') not in readings: errs.append(f'fork {i}: preferred is not one of the readings')
    return errs


def build_card(question: str, description: str, schemas: dict, llm, mongo: Optional[Dict[str, List[str]]] = None) -> Dict[str, Any]:
    """One LLM call -> a normalized card with status 'ok'. Raises ValueError when the reply is not a valid card
    (the caller retries and falls back to `empty_card`)."""
    raw = llm.json(card_prompt(question, description, schemas, mongo), SYSTEM, retries=0, max_tokens=3000, tag='midrun.card')
    if not isinstance(raw, dict): raise ValueError('card reply is not a JSON object')
    card = _normalize(raw)
    errs = validate_card(card)
    if errs: raise ValueError('invalid card: ' + '; '.join(errs[:5]))
    return card


def _write(path: Path, data: Any) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = (json.dumps(data, indent=2, ensure_ascii=False) + '\n').encode()
    tmp = path.with_suffix(path.suffix + '.tmp'); tmp.write_bytes(blob); tmp.replace(path)
    return blob


def build_all(root: Path, out: Path, llm, tasks: List[Tuple[str, int]], retries: int = 2, force: bool = False) -> Dict[str, Any]:
    """Build and write `out/<ds>/query<q>.json` for every task and merge the entries into `out/MANIFEST.json`
    (entries of earlier builds, e.g. dev before held-out, are kept). A task already in the manifest whose card file
    exists is not rebuilt unless `force`. A build that fails 1 + `retries` times becomes an empty card.
    `cost_usd` accumulates over builds."""
    from ..dabdata import DABDataset
    from .mongo_schema import mongo_fields
    root, out = Path(root), Path(out)
    cache: Dict[str, Tuple[dict, dict]] = {}
    try: old = json.loads((out / 'MANIFEST.json').read_text())
    except (OSError, ValueError): old = {}
    if not isinstance(old, dict) or not isinstance(old.get('cards'), dict): old = {'cards': {}, 'cost_usd': 0.0}
    manifest: Dict[str, Any] = {'cards': dict(old['cards']), 'cost_usd': float(old.get('cost_usd') or 0.0)}
    usage = getattr(llm, 'usage', None)
    cost0 = float(getattr(usage, 'cost_usd', 0.0) or 0.0)
    for ds, q in tasks:
        if not force and f'{ds}/{q}' in manifest['cards'] and (out / ds / f'query{q}.json').exists(): continue
        try:
            if ds not in cache:
                ds_obj = DABDataset(root, ds)
                schemas = ds_obj.sql_schemas()
                mongo = mongo_fields(root, ds) if any(c.get('db_type') == 'mongo' for c in ds_obj.clients.values()) else {}
                cache[ds] = (schemas, mongo)
            schemas, mongo = cache[ds]
            question, description = question_and_description(root, ds, q)
        except Exception as e:
            card = empty_card(f'inputs: {type(e).__name__}: {str(e)[:200]}')
        else:
            card, errors = None, []
            for _ in range(1 + retries):
                try: card = build_card(question, description, schemas, llm, mongo); break
                except Exception as e: errors.append(f'{type(e).__name__}: {str(e)[:200]}')
            if card is None: card = empty_card('build_failed: ' + ' | '.join(errors))
        blob = _write(out / ds / f'query{q}.json', card)
        manifest['cards'][f'{ds}/{q}'] = {'sha256': hashlib.sha256(blob).hexdigest(), 'status': card['status']}
    manifest['cost_usd'] = round(manifest['cost_usd'] + float(getattr(usage, 'cost_usd', 0.0) or 0.0) - cost0, 6)
    _write(out / 'MANIFEST.json', manifest)
    return manifest
