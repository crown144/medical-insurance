"""Evidence-aware execution of a compiled binding plan.

This module does not parse policy text or infer field names. It evaluates only
the physical paths and operations supplied by the compiler.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)


def _values(ctx: Any, path: str):
    """Yield physical paths and values without discarding list indices."""
    def walk(value, keys, current):
        if not keys:
            if isinstance(value, list):
                for index, item in enumerate(value):
                    yield from walk(item, [], f'{current}[{index}]')
            elif value is not None and str(value).strip():
                yield current, value
            return
        if isinstance(value, list):
            for index, item in enumerate(value):
                yield from walk(item, keys, f'{current}[{index}]')
        elif isinstance(value, dict) and keys[0] in value:
            next_path = f'{current}.{keys[0]}' if current else keys[0]
            yield from walk(value[keys[0]], keys[1:], next_path)
    return list(walk(ctx, path.split('.'), ''))


def _sources(binding):
    runtime = binding.get('runtime') or {}
    sources = binding.get('evidence_sources') or runtime.get('evidence_sources')
    if sources is not None:
        return sources
    paths = runtime.get('context_paths')
    if paths is None:
        roots = runtime.get('source_paths') or [runtime.get('source_path')]
        field = runtime.get('field_path')
        paths = [f'{root}.{field}' for root in roots if root and field]
    return [{'path': path} for path in paths]


def llm_evidence(sources, question):
    """Ask for a three-state answer and verify every quote against its source."""
    paths = [source['path'] for source in sources]
    if not sources:
        return {'value': False, 'insufficient_evidence': True, 'evidence': [],
                'reason': 'No clinical text was available.', 'searched_paths': paths}
    prompt = (
        'Assess the question using only the provided clinical passages. '
        'Do not infer lack of prior treatment from absent records. '
        'Return JSON with status satisfied, unsatisfied, or unknown; quote, '
        'source_path, and reason. A satisfied or unsatisfied answer requires a '
        'verbatim quote and its exact source_path. If unclear use unknown.\n'
        + json.dumps({'question': question, 'sources': sources}, ensure_ascii=False)
    )
    client = None
    try:
        from rules.services.agenta_service import AgentAService

        client, model = AgentAService._create_client()
        response = client.chat.completions.create(
            model=model,
            messages=[{'role': 'user', 'content': prompt}],
            temperature=0,
            max_tokens=512,
            response_format={'type': 'json_object'},
            extra_body={'enable_thinking': False},
        )
        raw = (response.choices[0].message.content or '').strip()
        raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw, flags=re.I)
        answer = json.loads(raw)
        state, quote, path = answer.get('status'), answer.get('quote'), answer.get('source_path')
        verified = bool(quote and path and any(
            source['path'] == path and str(quote) in source['text'] for source in sources
        ))
        if state not in ('satisfied', 'unsatisfied') or not verified:
            raise ValueError('The answer has no verifiable supporting quotation.')
        return {'value': state == 'satisfied', 'insufficient_evidence': False,
                'evidence': [{'source_path': path, 'text': quote, 'match_type': 'quotation'}],
                'reason': str(answer.get('reason') or ''), 'searched_paths': paths}
    except Exception as exc:
        logger.warning('Structured clinical assessment unavailable (%s)', type(exc).__name__)
        return {'value': False, 'insufficient_evidence': True, 'evidence': [],
                'reason': 'Clinical evidence could not be verified.', 'searched_paths': paths}
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                logger.warning('Could not close clinical assessment client')


def _compare(value, op, threshold):
    try:
        a, b = float(value), float(threshold)
        return {'>': a > b, '>=': a >= b, '<': a < b, '<=': a <= b, '==': a == b}[op]
    except (ValueError, TypeError, KeyError, OverflowError):
        return None


def _charge_records(ctx, source_path):
    records = ctx.get(source_path, []) if isinstance(ctx, dict) else []
    return [(index, item) for index, item in enumerate(records)
            if isinstance(item, dict)] if isinstance(records, list) else []


def _matches(value, terms):
    text = str(value or '').casefold()
    return any(str(term).casefold() in text for term in terms)


def _normalized_name(value):
    return re.sub(
        r'\s+', '', unicodedata.normalize('NFKC', str(value or '')).casefold(),
    )


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _charge_item_matches(record, runtime, *, role='item'):
    code_field = runtime.get('code_field', '收费项目代码')
    codes = runtime.get(f'{role}_item_codes', runtime.get('item_codes', [])) or []
    record_code = str(record.get(code_field) or '').strip().casefold()
    if codes and record_code:
        return any(record_code == str(code).strip().casefold() for code in codes)

    name = _normalized_name(record.get(runtime['field_path']))
    if not name:
        return False
    if runtime.get('match_strategy') == 'base_and_method':
        bases = runtime.get('base_match_values', [])
        methods = runtime.get('method_match_values', [])
        return (
            any(_normalized_name(term) in name for term in bases)
            and any(_normalized_name(term) in name for term in methods)
        )

    terms = runtime.get(f'{role}_match_values', runtime.get('match_values', [])) or []
    strategy = runtime.get('match_strategy', 'contains')
    for term in terms:
        normalized = _normalized_name(term)
        if not normalized:
            continue
        if strategy == 'normalized_exact' and name == normalized:
            return True
        if strategy == 'base_with_qualifiers' and (
            name == normalized
            or (
                name.startswith(normalized)
                and name[len(normalized):len(normalized) + 1] in {'(', '[', '{'}
            )
        ):
            return True
        if strategy == 'contains' and normalized in name:
            return True
    return False


def _effective_measure(record, runtime):
    """Return a signed measure so fully reversed charge rows net to zero."""
    quantity = _number(record.get(runtime.get('quantity_field', '项目数量')))
    amount = _number(record.get(runtime.get('amount_field', '项目费用')))
    if amount is not None and amount < 0:
        return -abs(quantity if quantity not in (None, 0) else 1.0)
    if quantity is not None:
        return quantity
    if amount is not None:
        return 1.0 if amount > 0 else (0.0 if amount == 0 else -1.0)
    return 1.0


def _net_active_records(indexed_records, runtime):
    """Keep positive records only when their same-day/name group has net charge."""
    grouped = {}
    for index, record in indexed_records:
        raw_date = record.get(runtime.get('date_field', runtime.get('time_field', '收费日期')))
        key = (
            _normalized_name(record.get(runtime['field_path'])),
            str(record.get(runtime.get('code_field', '收费项目代码')) or '').strip(),
            _date(raw_date) or str(raw_date or '').strip(),
            str(record.get(runtime.get('unit_price_field', '项目单价')) or '').strip(),
        )
        grouped.setdefault(key, []).append((index, record))
    active = []
    for rows in grouped.values():
        if sum(_effective_measure(record, runtime) for _, record in rows) > 0:
            active.extend(
                (index, record) for index, record in rows
                if _effective_measure(record, runtime) > 0
            )
    return active


def _date(value):
    text = str(value or '').strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace('/', '-')).date()
    except ValueError:
        match = re.search(r'\d{4}[-/]\d{1,2}[-/]\d{1,2}', text)
        if not match:
            return None
        try:
            return datetime.strptime(match.group().replace('/', '-'), '%Y-%m-%d').date()
        except ValueError:
            return None


def _record_evidence(source, index, record, fields, match_type):
    return [{'source_path': f'{source}[{index}].{field}', 'text': str(record.get(field, '')),
             'match_type': match_type, 'record_index': index}
            for field in fields if record.get(field) not in (None, '')]


def _charge_relation(ctx, binding, runtime, mode):
    source = runtime['source_path']
    name_field = runtime['field_path']
    if not isinstance(ctx, dict) or source not in ctx or not isinstance(ctx.get(source), list):
        return False, True, [], 'The charge record collection was unavailable.', [], {}
    records = _charge_records(ctx, source)
    if mode == 'charge_same_day_relation':
        target = [(i, r, _date(r.get(runtime['date_field']))) for i, r in records
                  if _charge_item_matches(r, runtime, role='target')]
        related = [(i, r, _date(r.get(runtime['date_field']))) for i, r in records
                   if _charge_item_matches(r, runtime, role='related')]
        if any(day is None for _, _, day in [*target, *related]):
            return False, True, [], 'A relevant charge record has no usable charge date.', [], {
                'kind': 'same_day_relation',
            }
        def effective_by_day(items):
            grouped = {}
            for index, record, day in items:
                grouped.setdefault(day, []).append((index, record))
            return {
                day: rows for day, rows in grouped.items()
                if sum(_effective_measure(record, runtime) for _, record in rows) > 0
            }
        target_days = effective_by_day(target)
        related_days = effective_by_day(related)
        same_days = sorted(set(target_days) & set(related_days))
        matched_rows = [
            row for day in same_days
            for row in [*target_days[day], *related_days[day]]
        ]
        evidence = [entry for i, r in matched_rows for entry in _record_evidence(
            source, i, r,
            [name_field, runtime.get('code_field'), runtime['date_field'],
             runtime.get('quantity_field'), runtime.get('amount_field')],
            'same_day',
        )]
        metrics = {
            'kind': 'same_day_relation',
            'overlapping_dates': [day.isoformat() for day in same_days],
            'target_items': sorted({
                str(record.get(name_field) or '')
                for day in same_days for _, record in target_days[day]
                if str(record.get(name_field) or '')
            }),
            'related_items': sorted({
                str(record.get(name_field) or '')
                for day in same_days for _, record in related_days[day]
                if str(record.get(name_field) or '')
            }),
        }
        return bool(same_days), False, evidence, (
            'Related charge items were found on the same calendar day.' if same_days
            else 'No related charge item was found on the same day.'), [], metrics
    if mode == 'charge_frequency_limit':
        matched = [(i, r, _date(r.get(runtime['date_field'])))
                   for i, r in records if _charge_item_matches(r, runtime)]
        parsed = []
        for i, record, day in matched:
            quantity = _number(record.get(runtime['quantity_field']))
            if day is None or quantity is None:
                return False, True, [], 'A matching charge has no usable date or quantity.', [], {
                    'kind': 'frequency_limit',
                    'allowed_quantity': runtime.get('max_quantity'),
                    'window_days': runtime.get('window_days'),
                }
            parsed.append((i, record, day, quantity))
        if not parsed:
            return True, False, [], 'No matching charge item required a frequency check.', [], {
                'kind': 'frequency_limit',
                'actual_quantity': 0,
                'allowed_quantity': runtime.get('max_quantity'),
                'window_days': runtime.get('window_days'),
                'record_count': 0,
            }
        window_days = int(runtime['window_days'])
        totals = [(start, sum(quantity for _, _, day, quantity in parsed
                              if start <= day < start + timedelta(days=window_days)))
                  for start in sorted({day for _, _, day, _ in parsed})]
        maximum = max(0.0, max(total for _, total in totals))
        value = maximum <= float(runtime['max_quantity'])
        evidence = [entry for i, r, _, _ in parsed for entry in
                    _record_evidence(source, i, r, [name_field, runtime['date_field'], runtime['quantity_field']], 'rolling_window')]
        return value, False, evidence, (
            f'Maximum quantity in a {window_days}-day window was {maximum:g}; '
            f'the limit is {float(runtime["max_quantity"]):g}.'), [], {
                'kind': 'frequency_limit',
                'actual_quantity': maximum,
                'allowed_quantity': float(runtime['max_quantity']),
                'window_days': window_days,
                'record_count': len(parsed),
            }
    matched = [(i, r) for i, r in records if _charge_item_matches(r, runtime)]
    if not matched:
        return True, False, [], 'No matching surcharge item was billed.', [], {
            'kind': 'surcharge_limit', 'matching_record_count': 0,
            'allowed_maximum': runtime.get('threshold'),
        }
    active = _net_active_records(matched, runtime)
    if not active:
        return True, False, [], 'All matching surcharge charges were fully reversed.', [], {
            'kind': 'surcharge_limit', 'matching_record_count': 0,
            'allowed_maximum': runtime.get('threshold'),
        }
    outcomes = []
    for index, record in active:
        unit_price = _number(record.get(runtime['unit_price_field']))
        quantity = _number(record.get(runtime['quantity_field']))
        total = _number(record.get(runtime['amount_field']))
        comparison_value = unit_price
        basis = 'unit_price'
        if comparison_value is None and total is not None and quantity not in (None, 0):
            comparison_value = abs(total / quantity)
            basis = 'derived_unit_price'
        outcome = (
            None if comparison_value is None
            else _compare(comparison_value, runtime['operator'], runtime['threshold'])
        )
        outcomes.append((index, record, outcome, comparison_value, basis))
    if any(outcome is None for _, _, outcome, _, _ in outcomes):
        evidence = [entry for i, r, _, _, _ in outcomes for entry in _record_evidence(
            source, i, r,
            [name_field, runtime.get('code_field'), runtime.get('unit_price_field'),
             runtime.get('quantity_field'), runtime.get('amount_field'), runtime.get('date_field')],
            'amount_unavailable',
        )]
        return False, True, evidence, 'A matching surcharge has no comparable unit price.', [], {
            'kind': 'surcharge_limit',
            'allowed_maximum': runtime.get('threshold'),
            'matching_record_count': len(outcomes),
        }
    value = all(outcome for _, _, outcome, _, _ in outcomes)
    evidence = [entry for i, r, _, _, _ in outcomes for entry in _record_evidence(
        source, i, r,
        [name_field, runtime.get('code_field'), runtime.get('unit_price_field'),
         runtime.get('quantity_field'), runtime.get('amount_field'), runtime.get('date_field')],
        'unit_price_comparison',
    )]
    excess = max(
        (comparison_value - float(runtime['threshold']) for _, _, outcome, comparison_value, _ in outcomes if not outcome),
        default=0,
    )
    actual = max((comparison_value for _, _, _, comparison_value, _ in outcomes if comparison_value is not None), default=None)
    return value, False, evidence, (
        'All matching surcharge unit prices satisfy the policy limit.' if value
        else f'A matching surcharge unit price exceeds the policy limit by {excess:g}.'), [], {
            'kind': 'surcharge_limit',
            'actual_surcharge': actual,
            'allowed_maximum': float(runtime['threshold']),
            'excess_charge': excess,
            'matching_record_count': len(outcomes),
        }


def _prior_medication_exposure(ctx, runtime):
    source = runtime.get('source_path', '用药信息')
    if not isinstance(ctx, dict) or source not in ctx or not isinstance(ctx.get(source), list):
        return False, True, [], 'Medication records were unavailable.', [], {
            'kind': 'prior_medication_exposure',
            'prior_match_count': 0,
            'target_match_count': 0,
        }

    name_fields = runtime.get('name_fields') or ['药品通用名', '药品名']
    date_path = runtime.get('date_path', '开药信息.药品收费时间')
    target_terms = runtime.get('target_match_values') or []
    prior_terms = runtime.get('prior_match_values') or []
    records = ctx[source]

    def matching_rows(terms):
        rows = []
        for index, record in enumerate(records):
            if not isinstance(record, dict):
                continue
            names = [
                (field, str(record.get(field) or '').strip())
                for field in name_fields
                if str(record.get(field) or '').strip()
            ]
            matched_name = next(
                ((field, name) for field, name in names if _matches(name, terms)),
                None,
            )
            if matched_name is None:
                continue
            dates = [
                {
                    'source_path': f'{source}[{index}].{path}',
                    'text': str(raw),
                    'date': _date(raw),
                }
                for path, raw in _values(record, date_path)
            ]
            rows.append({
                'index': index,
                'name_path': f'{source}[{index}].{matched_name[0]}',
                'name': matched_name[1],
                'dates': dates,
            })
        return rows

    target_rows = matching_rows(target_terms)
    prior_rows = matching_rows(prior_terms)
    checked_records = [
        {'source_path': row['name_path'], 'text': row['name']}
        for row in [*target_rows, *prior_rows]
    ] + [
        {'source_path': item['source_path'], 'text': item['text']}
        for row in [*target_rows, *prior_rows]
        for item in row['dates']
    ]
    target_dates = [
        (row, item) for row in target_rows for item in row['dates']
        if item['date'] is not None
    ]
    metrics = {
        'kind': 'prior_medication_exposure',
        'prior_match_count': len(prior_rows),
        'target_match_count': len(target_rows),
    }
    target_date_incomplete = any(
        not any(item['date'] is not None for item in row['dates'])
        for row in target_rows
    )
    if not target_rows or not target_dates or target_date_incomplete:
        return (
            False,
            True,
            [],
            'The first ilaprazole use date could not be established.',
            checked_records,
            metrics,
        )

    target_row, first_target = min(target_dates, key=lambda item: item[1]['date'])
    metrics['first_target_date'] = first_target['date'].isoformat()
    if not prior_rows:
        return (
            False,
            False,
            [],
            'No first-line PPI was recorded before the first use of ilaprazole.',
            checked_records,
            metrics,
        )

    prior_dates = [
        (row, item) for row in prior_rows for item in row['dates']
        if item['date'] is not None
    ]
    qualifying = [
        (row, item) for row, item in prior_dates
        if item['date'] < first_target['date']
    ]
    if qualifying:
        prior_row, prior_item = max(qualifying, key=lambda item: item[1]['date'])
        metrics['latest_qualifying_prior_date'] = prior_item['date'].isoformat()
        evidence = [
            {
                'source_path': prior_row['name_path'],
                'text': prior_row['name'],
                'match_type': 'prior_medication',
            },
            {
                'source_path': prior_item['source_path'],
                'text': prior_item['text'],
                'match_type': 'prior_medication_date',
            },
            {
                'source_path': target_row['name_path'],
                'text': target_row['name'],
                'match_type': 'target_medication',
            },
            {
                'source_path': first_target['source_path'],
                'text': first_target['text'],
                'match_type': 'target_medication_date',
            },
        ]
        return (
            True,
            False,
            evidence,
            'A first-line PPI was recorded before the first use of ilaprazole.',
            checked_records,
            metrics,
        )

    if any(not any(item['date'] is not None for item in row['dates']) for row in prior_rows):
        return (
            False,
            True,
            [],
            'A first-line PPI was recorded, but its use date could not be established.',
            checked_records,
            metrics,
        )
    return (
        False,
        False,
        [],
        'No first-line PPI was recorded before the first use of ilaprazole.',
        checked_records,
        metrics,
    )


def _icd_code_matches(value, expected):
    actual = re.sub(r'\s+', '', str(value or '')).upper()
    target = re.sub(r'\s+', '', str(expected or '')).upper()
    return bool(
        actual and target
        and (actual == target or actual.startswith(f'{target}.'))
    )


def _diagnosis_concept_match(ctx, runtime):
    name_entries = [
        (path, value)
        for source_path in runtime.get('name_paths', [])
        for path, value in _values(ctx, source_path)
    ]
    code_entries = _values(ctx, runtime.get('code_path', '诊断.ICD10编码'))
    checked_records = [
        {'source_path': path, 'text': str(value)}
        for path, value in [*name_entries, *code_entries]
    ]
    aliases = runtime.get('match_values') or []
    icd_codes = runtime.get('icd_codes') or []
    name_matches = [
        {
            'source_path': path,
            'text': str(value),
            'match_type': 'diagnosis_alias',
        }
        for path, value in name_entries
        if _matches(value, aliases)
    ]
    code_matches = [
        {
            'source_path': path,
            'text': str(value),
            'match_type': 'icd10_code',
        }
        for path, value in code_entries
        if any(_icd_code_matches(value, expected) for expected in icd_codes)
    ]
    metrics = {
        'kind': 'diagnosis_concept_match',
        'alias_count': len(aliases),
        'icd_codes': list(icd_codes),
        'icd_code_policy': runtime.get('icd_code_policy', 'equivalent'),
    }
    if name_matches:
        return (
            True, False, name_matches,
            'A matching diagnosis name or synonym was found.',
            checked_records, metrics,
        )
    if code_matches and runtime.get('icd_code_policy') == 'supporting_only':
        return (
            False, True, code_matches,
            'A supporting ICD-10 category was found, but the diagnosis name requires review.',
            checked_records, metrics,
        )
    if code_matches:
        return (
            True, False, code_matches,
            'A matching ICD-10 code was found.',
            checked_records, metrics,
        )
    if not name_entries and not code_entries:
        return (
            False, True, [], 'Diagnosis records were unavailable.',
            checked_records, metrics,
        )
    return (
        False, False, [], 'No matching diagnosis name, synonym, or ICD-10 code was found.',
        checked_records, metrics,
    )


def evaluate_binding(ctx, binding, llm=None):
    runtime = binding.get('runtime') or {}
    mode = runtime.get('mode', 'list_filter')
    entries = [(path, value) for source in _sources(binding)
               for path, value in _values(ctx, source['path'])]
    evidence = []
    insufficient = False
    reason = ''
    metrics = {}
    if mode in {'charge_same_day_relation', 'charge_frequency_limit', 'charge_surcharge_limit'}:
        value, insufficient, evidence, reason, checked_records, metrics = _charge_relation(ctx, binding, runtime, mode)
    elif mode == 'prior_medication_exposure':
        value, insufficient, evidence, reason, checked_records, metrics = (
            _prior_medication_exposure(ctx, runtime)
        )
    elif mode == 'diagnosis_concept_match':
        value, insufficient, evidence, reason, checked_records, metrics = (
            _diagnosis_concept_match(ctx, runtime)
        )
    elif (
        mode == 'list_filter'
        and runtime.get('source_path') == '收费报告'
        and runtime.get('match_strategy')
    ):
        source = runtime['source_path']
        if not isinstance(ctx, dict) or source not in ctx or not isinstance(ctx.get(source), list):
            value, insufficient = False, True
            reason = 'The charge record collection was unavailable.'
            checked_records = []
        else:
            records = _charge_records(ctx, source)
            matched = [(index, record) for index, record in records
                       if _charge_item_matches(record, runtime)]
            active = _net_active_records(matched, runtime)
            value, insufficient = bool(active), False
            reason = 'Matching active charge record found.' if value else 'No matching active charge record was found.'
            evidence = [entry for index, record in active for entry in _record_evidence(
                source, index, record,
                [runtime['field_path'], runtime.get('code_field'), runtime.get('time_field')],
                'charge_item_match',
            )]
            checked_records = [
                {'source_path': f"{source}[{index}].{runtime['field_path']}",
                 'text': str(record.get(runtime['field_path']) or '')}
                for index, record in records
            ]
    elif mode == 'llm_bool':
        passages = [{'path': path, 'text': str(value)} for path, value in entries]
        answer = (llm or llm_evidence)(passages, runtime['question'])
        value = bool(answer.get('value'))
        insufficient = bool(answer.get('insufficient_evidence', True))
        evidence = answer.get('evidence', [])
        reason = answer.get('reason', '')
    elif mode == 'numeric_comparison':
        comparisons = runtime.get('comparisons') or []
        outcomes = [(path, raw, [_compare(raw, op, threshold) for op, threshold in comparisons])
                    for path, raw in entries]
        valid = [item for item in outcomes if item[2] and None not in item[2]]
        insufficient = not valid
        value = any(all(item[2]) for item in valid)
        evidence = [{'source_path': path, 'text': str(raw), 'match_type': 'comparison',
                     'comparisons': comparisons} for path, raw, _ in valid]
        reason = 'Compared the recorded value.' if valid else 'No comparable value was available.'
    elif mode in ('list_filter', 'list_membership'):
        terms = runtime.get('match_values') or runtime.get('expected_values') or []
        for path, raw in entries:
            if any(str(term).casefold() in str(raw).casefold() for term in terms):
                evidence.append({'source_path': path, 'text': str(raw), 'match_type': 'keyword'})
        value = bool(evidence)
        insufficient = not entries
        reason = 'Matching record found.' if value else ('No matching record was found.' if entries else 'No records were available.')
    else:
        return {'value': False, 'insufficient_evidence': True, 'status': 'insufficient_evidence',
                'evidence': [], 'reason': f'Unsupported execution mode: {mode}'}
    if mode not in {
        'charge_same_day_relation', 'charge_frequency_limit',
        'charge_surcharge_limit', 'prior_medication_exposure',
        'diagnosis_concept_match',
    }:
        checked_records = ([{'source_path': path, 'text': str(raw)} for path, raw in entries]
                           if mode in ('list_filter', 'list_membership') else [])
    return {'value': value, 'insufficient_evidence': insufficient,
            'status': 'insufficient_evidence' if insufficient else ('satisfied' if value else 'unsatisfied'),
            'function': binding.get('audit_function'), 'evidence': evidence, 'reason': reason,
            'searched_paths': [item['path'] for item in _sources(binding)],
            'checked_records': checked_records, 'metrics': metrics}


def execute_compiled_plan(ctx, plan):
    bindings = {item['atomic_constraint_id']: item for item in plan['constraints']}
    results, trace = {}, []
    applicability = evaluate_binding(ctx, plan['applicability'])
    app_unknown = applicability['insufficient_evidence']
    applicable = applicability['value']

    def cost(node):
        if isinstance(node, str):
            return 1 if (bindings[node].get('runtime') or {}).get('mode') == 'llm_bool' else 0
        return max((cost(child) for child in next(iter(node.values()))), default=0)

    def visit(node, branch='root'):
        if isinstance(node, str):
            if node not in results:
                results[node] = evaluate_binding(ctx, bindings[node])
                results[node]['normalized_constraint'] = bindings[node].get('normalized_constraint', '')
                trace.append({'atomic_id': node, 'branch': branch, 'status': results[node]['status']})
            result = results[node]
            state = None if result['insufficient_evidence'] else result['value']
            return state, [node], branch
        operator, children = next(iter(node.items()))
        if operator == 'not':
            state, ids, selected = visit(children[0], branch)
            return (None if state is None else not state), ids, selected
        evaluated = []
        for index, child in sorted(enumerate(children), key=lambda pair: cost(pair[1])):
            child_branch = f'{branch}.{index + 1}' if operator == 'or' else branch
            item = visit(child, child_branch)
            evaluated.append(item)
            if operator == 'and' and item[0] is False:
                return False, [atom for _, ids, _ in evaluated for atom in ids], branch
            if operator == 'or' and item[0] is True:
                return item
        if operator == 'and':
            return (None if any(item[0] is None for item in evaluated) else True), [atom for _, ids, _ in evaluated for atom in ids], branch
        state = None if any(item[0] is None for item in evaluated) else False
        candidates = [item for item in evaluated if item[0] is None] if state is None else evaluated
        selected = max(candidates, key=lambda item: (
            sum(results[atom]['value'] for atom in item[1]),
            -sum(results[atom]['status'] == 'unsatisfied' for atom in item[1]),
        ))
        return state, selected[1], selected[2]

    if applicable and not app_unknown:
        state, selected_ids, selected = visit(plan['logic'])
    else:
        state, selected_ids, selected = (None if app_unknown else True), [], None
    negative_ids = set()
    def collect_negations(node, negated=False):
        if isinstance(node, str):
            if negated:
                negative_ids.add(node)
            return
        operator, children = next(iter(node.items()))
        for child in children:
            collect_negations(child, not negated if operator == 'not' else negated)
    collect_negations(plan['logic'])
    failed = [item for item in selected_ids if state is False and (
        (item in negative_ids and results[item]['status'] == 'satisfied') or
        (item not in negative_ids and results[item]['status'] == 'unsatisfied')
    )]
    insufficient_ids = [item for item in selected_ids if results[item]['insufficient_evidence']]
    status = 'needs_review' if state is None else ('not_applicable' if not applicable else ('compliant' if state else 'violation'))
    reason = ('Insufficient evidence / Pending manual review' if status == 'needs_review'
              else '; '.join(
                  f"{item}: " + ('A prohibited condition was found.' if item in negative_ids
                                  else results[item]['reason']) for item in failed))
    highlights = [{'field_path': '$.' + entry['source_path'], 'highlighted_text': entry['text']}
                  for result in [applicability, *results.values()] for entry in result.get('evidence', [])
                  if entry.get('source_path') and entry.get('text')]
    return {'is_applicable': applicable or app_unknown, 'is_compliant': status == 'compliant',
            'failure_message': reason, 'review_status': status,
            'evidence': {'applicability': applicability, 'atomic_results': results,
                         'highlights': highlights, 'evaluated_atomic_ids': list(results),
                         'skipped_atomic_ids': [item for item in bindings if item not in results],
                         'selected_branch': selected, 'evaluation_trace': trace,
                         'failed_atomic_ids': failed, 'insufficient_atomic_ids': insufficient_ids,
                         'insufficient_evidence': status == 'needs_review'}}
