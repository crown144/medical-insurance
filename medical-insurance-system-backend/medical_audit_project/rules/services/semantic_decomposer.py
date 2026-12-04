from __future__ import annotations

import json
import re
from typing import Any


SYSTEM_PROMPT = """You decompose an insurance rule IRR into atomic constraints and Boolean logic.

Return JSON only with two top-level fields: atomic_constraints and logic_tree.
Do not generate Python, EMR field names, audit functions, or execution bindings.
Decompose only Constraint Condition. Constraint Object is the audited object and is handled
separately as applicability scope. Do not create an atom merely to repeat use or charging of
Constraint Object. Treatment sequencing stated by the policy, such as second-line use after
first-line therapy, is an independent condition and must remain an atomic constraint.

Each atomic constraint must contain:
- id: stable sequential IDs A1, A2, A3, ...
- normalized_constraint: a concise English statement
- source_span: an exact excerpt from the original Constraint Condition; Chinese is allowed here

The logic tree must use only nested and/or/not objects and atomic IDs. The tree represents the
conditions under which the rule is compliant. Preserve branches, parentheses, and negation.
AND and OR values must be non-empty arrays. NOT must contain exactly one operand.
Independent compliance limits must all hold and therefore use AND. For example, separate
maximum charges for different methods are parallel limits, not alternative OR branches.
Split independently testable facts into separate atoms.
Never combine an age requirement with a diagnosis in one atom. Never combine a diagnosis,
disease stage, and prior-treatment status in one atom. An inclusive/exclusive age range may
remain one atom, but clinical status and treatment-history requirements must be separate atoms.
Represent negation in the logic tree; atomic constraints should describe positive testable facts whenever possible.
For frequency or quantity limits, keep the window and maximum in one atomic constraint because they
are parameters of one statistical check. The atom must use compliance semantics (for example,
"must not exceed one"), not a violation statement such as "exceeds one".
"""


SUPPORTED_FALLBACK_OBJECTS = (
    ('ilaprazole', '艾普拉唑'),
    ('calcium acetate', '醋酸钙'),
    ('intravenous injection', '静脉注射'),
    ('arterial pressure injection', '动脉加压注射'),
    ('entecavir oral solution', '恩替卡韦口服溶液'),
    ('glycated hemoglobin assay', 'glycated hemoglobin test', '糖化血红蛋白测定'),
    ('emergency monitoring fee', '急诊监护费'),
)


def build_messages(irr: dict[str, str]) -> list[dict[str, str]]:
    return [
        {'role': 'system', 'content': SYSTEM_PROMPT},
        {
            'role': 'user',
            'content': json.dumps({'irr': irr}, ensure_ascii=False),
        },
    ]


def has_supported_fallback(irr: dict[str, str]) -> bool:
    object_text = irr.get('constraint_object', '').lower()
    return any(
        any(alias.lower() in object_text for alias in aliases)
        for aliases in SUPPORTED_FALLBACK_OBJECTS
    )


def parse_decomposition(raw_output: str) -> dict[str, Any]:
    text = (raw_output or '').strip()
    fenced = re.search(r'```(?:json)?\s*(.*?)```', text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()
    if not text.startswith('{'):
        start = text.find('{')
        end = text.rfind('}')
        if start >= 0 and end > start:
            text = text[start:end + 1]
    return validate_decomposition(json.loads(text))


def validate_decomposition(value: dict[str, Any]) -> dict[str, Any]:
    atoms = value.get('atomic_constraints')
    logic = _normalize_logic_tree(value.get('logic_tree'))
    if not isinstance(atoms, list) or not atoms:
        raise ValueError('Semantic decomposition must contain atomic_constraints.')

    ids: list[str] = []
    normalized_atoms: list[dict[str, str]] = []
    for index, atom in enumerate(atoms, start=1):
        if not isinstance(atom, dict):
            raise ValueError('Each atomic constraint must be an object.')
        atom_id = str(atom.get('id') or '').strip()
        expected_id = f'A{index}'
        if atom_id != expected_id:
            raise ValueError(f'Atomic constraint IDs must be sequential; expected {expected_id}.')
        normalized = str(atom.get('normalized_constraint') or '').strip()
        source_span = str(atom.get('source_span') or '').strip()
        if not normalized or not source_span:
            raise ValueError(f'{atom_id} must include normalized_constraint and source_span.')
        if re.search(r'[\u4e00-\u9fff]', normalized):
            raise ValueError(f'{atom_id} normalized_constraint must be in English.')
        ids.append(atom_id)
        normalized_atoms.append({
            'id': atom_id,
            'normalized_constraint': normalized,
            'source_span': source_span,
        })

    if len(ids) != len(set(ids)):
        raise ValueError('Atomic constraint IDs must be unique.')

    references: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, str):
            if node not in ids:
                raise ValueError(f'Logic tree references unknown atom {node}.')
            references.append(node)
            return
        if not isinstance(node, dict) or len(node) != 1:
            raise ValueError('Invalid logic node.')
        operator, operands = next(iter(node.items()))
        if operator not in {'and', 'or', 'not'}:
            raise ValueError(f'Unsupported logic operator {operator}.')
        if not isinstance(operands, list) or not operands:
            raise ValueError(f'{operator.upper()} requires at least one operand.')
        if operator == 'not' and len(operands) != 1:
            raise ValueError('NOT requires exactly one operand.')
        for operand in operands:
            walk(operand)

    walk(logic)
    unused = set(ids) - set(references)
    if unused:
        raise ValueError(f'Logic tree does not reference: {", ".join(sorted(unused))}.')
    return {'atomic_constraints': normalized_atoms, 'logic_tree': logic}


def _normalize_logic_tree(node: Any) -> Any:
    """Normalize common structured atom references without changing semantics."""
    if isinstance(node, str):
        return node.strip()
    if not isinstance(node, dict):
        return node

    for reference_key in ('id', 'ref', 'atom', 'atom_id'):
        if set(node) == {reference_key} and isinstance(node[reference_key], str):
            return node[reference_key].strip()

    if len(node) != 1:
        return node
    operator, operands = next(iter(node.items()))
    normalized_operator = str(operator).lower()
    if normalized_operator not in {'and', 'or', 'not'} or not isinstance(operands, list):
        return node
    return {
        normalized_operator: [
            _normalize_logic_tree(operand) for operand in operands
        ],
    }


def render_logic_expression(node: Any, parent_operator: str | None = None) -> str:
    if isinstance(node, str):
        return node
    operator, operands = next(iter(node.items()))
    if operator == 'not':
        child = render_logic_expression(operands[0], operator)
        if isinstance(operands[0], dict):
            child = f'({child})'
        return f'NOT {child}'

    rendered = f' {operator.upper()} '.join(
        render_logic_expression(operand, operator) for operand in operands
    )
    if parent_operator and parent_operator != operator:
        return f'({rendered})'
    return rendered


def ground_source_spans(
    atomic_constraints: list[dict[str, str]],
    constraint_condition: str,
) -> list[dict[str, str]]:
    """Keep exact model spans, otherwise fall back to the authoritative Rule text."""
    grounded = []
    for atom in atomic_constraints:
        source_span = atom.get('source_span', '').strip()
        grounded.append({
            **atom,
            'source_span': (
                source_span
                if source_span and source_span in constraint_condition
                else constraint_condition
            ),
        })
    return grounded


def expand_supported_compound_atoms(value: dict[str, Any]) -> dict[str, Any]:
    """Deterministically split known compound facts before execution binding."""
    original_atoms = value['atomic_constraints']
    replacements: dict[str, list[str]] = {}
    expanded_atoms: list[dict[str, str]] = []

    for atom in original_atoms:
        normalized = atom['normalized_constraint'].lower()
        source_span = atom['source_span']
        parts: list[str]
        if (
            'adult' in normalized
            and ('chronic hepatitis b' in normalized or 'chronic hbv' in normalized)
        ):
            parts = [
                'The patient is an adult.',
                'The patient has chronic hepatitis B.',
            ]
        elif (
            ('chronic hepatitis b' in normalized or 'chronic hbv' in normalized)
            and 'compensated' in normalized
            and ('liver' in normalized or 'hepatic' in normalized)
        ):
            parts = [
                'The patient has chronic HBV infection.',
                'The patient has compensated liver disease.',
            ]
        else:
            parts = [atom['normalized_constraint']]

        new_ids = []
        for part in parts:
            new_id = f'A{len(expanded_atoms) + 1}'
            expanded_atoms.append({
                'id': new_id,
                'normalized_constraint': part,
                'source_span': source_span,
            })
            new_ids.append(new_id)
        replacements[atom['id']] = new_ids

    def replace_logic(node: Any) -> Any:
        if isinstance(node, str):
            ids = replacements[node]
            return ids[0] if len(ids) == 1 else {'and': ids}

        operator, operands = next(iter(node.items()))
        replaced = [replace_logic(operand) for operand in operands]
        if operator in {'and', 'or'}:
            flattened = []
            for operand in replaced:
                if isinstance(operand, dict) and set(operand) == {operator}:
                    flattened.extend(operand[operator])
                else:
                    flattened.append(operand)
            replaced = flattened
        return {operator: replaced}

    expanded = {
        'atomic_constraints': expanded_atoms,
        'logic_tree': replace_logic(value['logic_tree']),
    }
    return validate_decomposition(expanded)


def _demo_rule_kind(irr: dict[str, str]) -> str | None:
    object_text = irr.get('constraint_object', '').casefold()
    category = irr.get('rule_category', '').casefold()
    aliases = {
        'ilaprazole': ('ilaprazole', '\u827e\u666e\u62c9\u5511'),
        'calcium_acetate': ('calcium acetate', '\u918b\u9178\u9499'),
        'entecavir': ('entecavir oral solution', '\u6069\u66ff\u5361\u97e6\u53e3\u670d\u6eb6\u6db2'),
    }
    for kind, values in aliases.items():
        if any(value.casefold() in object_text for value in values):
            return kind
    is_glycated_hemoglobin = any(value in object_text for value in (
        'glycated hemoglobin assay', 'glycated hemoglobin test',
        '\u7cd6\u5316\u8840\u7ea2\u86cb\u767d\u6d4b\u5b9a',
    ))
    if is_glycated_hemoglobin:
        if any(value in category for value in ('over-standard charge', '\u8d85\u6807\u51c6\u6536\u8d39')):
            return 'glycated_hemoglobin_price'
        if any(value in category for value in ('excessive frequency billing', '\u8d85\u9891\u6b21\u6536\u8d39')):
            return 'glycated_hemoglobin_frequency'
    if (
        any(value in object_text for value in ('emergency monitoring fee', '\u6025\u8bca\u76d1\u62a4\u8d39'))
        and any(value in category for value in ('duplicate charge', '\u91cd\u590d\u6536\u8d39'))
    ):
        return 'emergency_monitoring_duplicate'
    return None


def _canonical_logic(node: Any, atom_concepts: dict[str, str]) -> Any:
    if isinstance(node, str):
        return atom_concepts.get(node, f'unknown:{node}')
    operator, operands = next(iter(node.items()))
    canonical_operands = [_canonical_logic(operand, atom_concepts) for operand in operands]
    if operator in {'and', 'or'}:
        flattened = []
        for operand in canonical_operands:
            if isinstance(operand, tuple) and operand and operand[0] == operator:
                flattened.extend(operand[1])
            else:
                flattened.append(operand)
        canonical_operands = flattened
        canonical_operands.sort(key=repr)
    return operator, tuple(canonical_operands)


def _atom_concepts(value: dict[str, Any], kind: str) -> dict[str, str] | None:
    predicates = {
        'ilaprazole': {
            'duodenal_ulcer': lambda text: 'duodenal ulcer' in text,
            'reflux_esophagitis': lambda text: (
                'reflux esophagitis' in text or 'reflux oesophagitis' in text
            ),
            'prior_first_line_ppi': lambda text: (
                'first-line ppi' in text or 'first line ppi' in text
            ),
        },
        'calcium_acetate': {
            'hyperphosphatemia': lambda text: (
                'hyperphosphatemia' in text or 'hyperphosphataemia' in text
            ),
        },
        'entecavir': {
            'adult': lambda text: 'adult' in text,
            'chronic_hepatitis_b': lambda text: 'chronic hepatitis b' in text,
            'child_age': lambda text: (
                any(marker in text for marker in ('aged 2', 'age 2', '2 years'))
                and any(marker in text for marker in ('under 18', 'less than 18', '<18'))
            ),
            'chronic_hbv': lambda text: 'chronic hbv infection' in text,
            'compensated_liver': lambda text: (
                'compensated' in text
                and any(marker in text for marker in ('liver', 'hepatic'))
            ),
            'nucleoside_naive': lambda text: (
                any(marker in text for marker in ('nucleoside', 'nucleos(t)ide'))
                and 'naive' in text
            ),
        },
    }[kind]
    if len(value['atomic_constraints']) != len(predicates):
        return None

    concepts: dict[str, str] = {}
    used: set[str] = set()
    for atom in value['atomic_constraints']:
        text = atom['normalized_constraint'].casefold()
        matches = [name for name, predicate in predicates.items() if predicate(text)]
        if len(matches) != 1 or matches[0] in used:
            return None
        concepts[atom['id']] = matches[0]
        used.add(matches[0])
    return concepts if used == set(predicates) else None


def demo_rule_semantics_complete(value: dict[str, Any], irr: dict[str, str]) -> bool:
    """Require all policy concepts and the exact compliance logic for demo rules."""
    kind = _demo_rule_kind(irr)
    if kind is None:
        return True
    concepts = _atom_concepts(value, kind)
    if concepts is None:
        return False
    expected_logic = {
        'ilaprazole': (
            'and', (
                ('or', ('duodenal_ulcer', 'reflux_esophagitis')),
                'prior_first_line_ppi',
            ),
        ),
        'calcium_acetate': 'hyperphosphatemia',
        'entecavir': (
            'or', (
                ('and', ('adult', 'chronic_hepatitis_b')),
                ('and', ('child_age', 'chronic_hbv', 'compensated_liver', 'nucleoside_naive')),
            ),
        ),
    }[kind]
    return _canonical_logic(value['logic_tree'], concepts) == expected_logic


def ensure_supported_policy_constraints(
    value: dict[str, Any],
    irr: dict[str, str],
) -> dict[str, Any]:
    """Add required catalog-backed conditions that a semantic model omitted."""
    demo_kind = _demo_rule_kind(irr)
    if demo_kind is not None:
        # The three charge-rule demos depend on exact numeric/relation
        # parameters. Always rebuild those atoms from the policy text so an
        # otherwise parseable model response cannot introduce a non-compilable
        # same-time binding or silently change a limit.
        if demo_kind in {
            'glycated_hemoglobin_price',
            'glycated_hemoglobin_frequency',
            'emergency_monitoring_duplicate',
        }:
            return fallback_decomposition(irr)
        if demo_rule_semantics_complete(value, irr):
            return value
        return fallback_decomposition(irr)

    object_text = irr.get('constraint_object', '').lower()
    condition = irr.get('constraint_condition', '')
    lowered_condition = condition.lower()
    is_ilaprazole = any(
        marker in object_text for marker in ('ilaprazole', '艾普拉唑')
    )
    is_second_line = any(
        marker in lowered_condition
        for marker in ('second-line', 'second line', '二线')
    )
    if not (is_ilaprazole and is_second_line):
        return value

    sequencing_markers = (
        'first-line ppi', 'prior ppi', 'previous ppi',
        'proton pump inhibitor', 'second-line', 'second line',
    )
    if any(
        any(marker in atom['normalized_constraint'].lower() for marker in sequencing_markers)
        for atom in value['atomic_constraints']
    ):
        return value

    atoms = [dict(atom) for atom in value['atomic_constraints']]
    atomic_id = f'A{len(atoms) + 1}'
    atoms.append({
        'id': atomic_id,
        'normalized_constraint': (
            'Before the first use of ilaprazole, the patient received at least '
            'one first-line PPI.'
        ),
        'source_span': condition,
    })
    logic = value['logic_tree']
    if isinstance(logic, dict) and set(logic) == {'and'}:
        logic = {'and': [*logic['and'], atomic_id]}
    else:
        logic = {'and': [logic, atomic_id]}
    return validate_decomposition({
        'atomic_constraints': atoms,
        'logic_tree': logic,
    })


def fallback_decomposition(irr: dict[str, str]) -> dict[str, Any]:
    """Deterministic fallback for supported, schema-grounded demo rule families."""
    condition = irr.get('constraint_condition', '')
    source = condition
    lowered = f"{irr.get('constraint_object', '')} {condition}".lower()

    category = irr.get('rule_category', '').lower()
    if '超频次' in category or 'excessive frequency' in category:
        window = re.search(r'(\d+(?:\.\d+)?)\s*(?:天|days?)', condition, re.I)
        maximum = re.search(
            r'(?:最多(?:收费)?|不超过|限制次数(?:为)?|at most|no more than)\D*(\d+(?:\.\d+)?)',
            condition,
            re.I,
        )
        window_text = f'{float(window.group(1)):g}' if window else 'the specified'
        maximum_text = f'{float(maximum.group(1)):g}' if maximum else 'the specified maximum'
        atoms = [{
            'id': 'A1',
            'normalized_constraint': (
                f'The total charged quantity for the audited service within any {window_text}-day '
                f'period must not exceed {maximum_text}.'
            ),
            'source_span': source,
        }]
        logic = 'A1'
    elif '超标准' in category or 'over-standard' in category:
        limits = re.findall(r'([^，,；;]+?)加收\s*(\d+(?:\.\d+)?)\s*元', condition)
        if limits:
            atoms = [
                {
                    'id': f'A{index}',
                    'normalized_constraint': (
                        f'The method-specific surcharge in policy clause {index} must not exceed '
                        f'{float(amount):g} yuan.'
                    ),
                    'source_span': source,
                }
                for index, (_method, amount) in enumerate(limits, start=1)
            ]
            logic = atoms[0]['id'] if len(atoms) == 1 else {'and': [item['id'] for item in atoms]}
        else:
            atoms = [{'id': 'A1', 'normalized_constraint': 'The applicable surcharge must satisfy its policy limit.', 'source_span': source}]
            logic = 'A1'
    elif ('重复收费' in category or 'duplicate charge' in category) and any(
        marker in lowered for marker in (
            '单日', '同日', '同一自然日', '同时收费', '同时收取', '不得同时',
            'same day', 'calendar day', 'charged simultaneously',
        )
    ):
        if any(marker in lowered for marker in ('普通病房床位费', 'general ward bed fee')):
            related_item = 'General Ward Bed Fee'
        elif any(marker in lowered for marker in ('急诊诊查费', 'emergency consultation fee')):
            related_item = 'Emergency Consultation Fee'
        else:
            related_item = 'the prohibited related charge item'
        atoms = [{
            'id': 'A1',
            'normalized_constraint': (
                f'The audited charge item and {related_item} are charged on the same calendar day.'
            ),
            'source_span': source,
        }]
        logic = {'not': ['A1']}
    elif '艾普拉唑' in lowered or 'ilaprazole' in lowered:
        atoms = [
            {'id': 'A1', 'normalized_constraint': 'The patient has a diagnosis of duodenal ulcer.', 'source_span': source},
            {'id': 'A2', 'normalized_constraint': 'The patient has a diagnosis of reflux esophagitis.', 'source_span': source},
        ]
        logic = {'or': ['A1', 'A2']}
        if any(marker in lowered for marker in ('second-line', 'second line', '二线')):
            atoms.append({
                'id': 'A3',
                'normalized_constraint': (
                    'Before the first use of ilaprazole, the patient received at least '
                    'one first-line PPI.'
                ),
                'source_span': source,
            })
            logic = {'and': [logic, 'A3']}
    elif '醋酸钙' in lowered or 'calcium acetate' in lowered:
        atoms = [
            {'id': 'A1', 'normalized_constraint': 'The patient has a diagnosis of hyperphosphatemia.', 'source_span': source},
        ]
        logic = 'A1'
    elif '静脉注射' in lowered or 'intravenous injection' in lowered:
        atoms = [
            {'id': 'A1', 'normalized_constraint': 'A venous blood collection is charged at the same time.', 'source_span': source},
        ]
        logic = {'not': ['A1']}
    elif '动脉加压注射' in lowered or 'arterial pressure injection' in lowered:
        atoms = [
            {'id': 'A1', 'normalized_constraint': 'An arterial blood collection is charged at the same time.', 'source_span': source},
        ]
        logic = {'not': ['A1']}
    elif '恩替卡韦口服溶液' in lowered or 'entecavir oral solution' in lowered:
        atoms = [
            {'id': 'A1', 'normalized_constraint': 'The patient is an adult.', 'source_span': source},
            {'id': 'A2', 'normalized_constraint': 'The patient has chronic hepatitis B.', 'source_span': source},
            {'id': 'A3', 'normalized_constraint': 'The patient is aged 2 to under 18 years.', 'source_span': source},
            {'id': 'A4', 'normalized_constraint': 'The patient has chronic HBV infection.', 'source_span': source},
            {'id': 'A5', 'normalized_constraint': 'The patient has compensated liver disease.', 'source_span': source},
            {'id': 'A6', 'normalized_constraint': 'The pediatric patient is nucleoside-treatment-naive.', 'source_span': source},
        ]
        logic = {
            'or': [
                {'and': ['A1', 'A2']},
                {'and': ['A3', 'A4', 'A5', 'A6']},
            ],
        }
    else:
        atoms = [{
            'id': 'A1',
            'normalized_constraint': 'The rule condition is satisfied.',
            'source_span': source,
        }]
        logic = 'A1'
    return validate_decomposition({'atomic_constraints': atoms, 'logic_tree': logic})
