from __future__ import annotations

import re
from copy import deepcopy
from typing import Any, Callable

from .capability_catalog import CAPABILITY_CATALOG, get_capability


CATEGORY_STRATEGIES = {
    'Restricted Medication Use': {
        'name': 'restricted_medication_use',
        'object_kind': 'medication',
        'capability_ids': ['medication_name_matching'],
    },
    '超限定用药': {
        'name': 'restricted_medication_use',
        'object_kind': 'medication',
        'capability_ids': ['medication_name_matching'],
    },
    'Duplicate Charge': {
        'name': 'duplicate_charge',
        'object_kind': 'charge',
        'capability_ids': ['charge_record_filtering'],
    },
    '重复收费': {
        'name': 'duplicate_charge',
        'object_kind': 'charge',
        'capability_ids': ['charge_record_filtering'],
    },
    'Over-standard Charge': {
        'name': 'over_standard_charge',
        'object_kind': 'charge',
        'capability_ids': ['charge_record_filtering'],
    },
    '超标准收费': {
        'name': 'over_standard_charge',
        'object_kind': 'charge',
        'capability_ids': ['charge_record_filtering'],
    },
    'Excessive Frequency Billing': {
        'name': 'excessive_frequency_billing',
        'object_kind': 'charge',
        'capability_ids': ['charge_record_filtering'],
    },
    '超频次收费': {
        'name': 'excessive_frequency_billing',
        'object_kind': 'charge',
        'capability_ids': ['charge_record_filtering'],
    },
}


# Demo terminology and safe deterministic parameters. Executable metadata is
# defined only once, in CAPABILITY_CATALOG.
OBJECT_PROFILES = [
    {
        'kind': 'medication',
        'keywords': ('ilaprazole', '艾普拉唑'),
        'match_values': ['艾普拉唑', 'Ilaprazole'],
    },
    {
        'kind': 'medication',
        'keywords': ('calcium acetate', '醋酸钙'),
        'match_values': ['醋酸钙', 'Calcium acetate'],
    },
    {
        'kind': 'medication',
        'keywords': (
            'entecavir oral solution', 'entecavir',
            '恩替卡韦口服溶液', '恩替卡韦',
        ),
        'match_values': [
            '恩替卡韦口服溶液', 'Entecavir Oral Solution',
        ],
    },
    {
        'kind': 'charge',
        'keywords': ('intravenous injection', '静脉注射'),
        'match_values': ['静脉注射', 'Intravenous injection'],
    },
    {
        'kind': 'charge',
        'keywords': ('arterial pressure injection', '动脉加压注射'),
        'match_values': ['动脉加压注射', 'Arterial pressure injection'],
    },
    {
        'kind': 'charge',
        'keywords': ('glycated hemoglobin assay', 'glycated hemoglobin test', '糖化血红蛋白测定'),
        'match_values': ['糖化血红蛋白测定', 'Glycated Hemoglobin Assay'],
    },
    {
        'kind': 'charge',
        'keywords': ('emergency monitoring fee', '急诊监护费'),
        'match_values': ['急诊监护费', 'Emergency Monitoring Fee'],
    },
]


CONSTRAINT_PROFILES = [
    {
        'capability_id': 'age_range',
        'keywords': (
            'aged 2 years to under 18 years',
            'aged 2 years to less than 18 years',
            'aged 2 to under 18',
            'aged 2 to less than 18',
            'between 2 and 18',
            '2 to under 18',
            '2 to less than 18',
            '2岁至<18岁',
            '2岁至小于18岁',
        ),
        'parameters': {
            'lower_operator': '>=', 'lower': 2,
            'upper_operator': '<', 'upper': 18,
        },
    },
    {
        'capability_id': 'age_comparison',
        'keywords': ('adult patient', 'is an adult', 'adult'),
        'parameters': {'operator': '>=', 'threshold': 18},
    },
    {
        'capability_id': 'diagnosis_name_matching',
        'keywords': (
            'chronic hepatitis b', '慢性乙型肝炎', '慢性乙肝',
        ),
        'parameters': {
            'operator': 'contains',
            'match_values': [
                '慢性乙型肝炎', '慢性乙型病毒性肝炎', '慢性乙肝', '慢性HBV感染',
                'Chronic hepatitis B', 'Chronic HBV infection', 'CHB',
            ],
        },
    },
    {
        'capability_id': 'diagnosis_name_matching',
        'keywords': ('chronic hbv infection', '慢性hbv感染'),
        'parameters': {
            'operator': 'contains',
            'match_values': [
                '慢性HBV感染', '慢性乙型肝炎', '慢性乙型病毒性肝炎',
                'Chronic HBV infection', 'Chronic hepatitis B', 'CHB',
            ],
        },
    },
    {
        'capability_id': 'clinical_text_semantic_assessment',
        'keywords': ('compensated liver disease', 'compensated hepatic disease', '代偿性肝病'),
        'parameters': {
            'evidence_scope': 'clinical_narrative',
            'question': (
                'Is compensated liver disease established? Satisfied requires explicit '
                'documentation of compensated liver disease or compensated cirrhosis. '
                'Child-Pugh A is supporting evidence but is not sufficient alone. Unsatisfied '
                'requires clinically confirmed cirrhosis-related ascites, variceal bleeding, '
                'overt hepatic encephalopathy, or another clinically confirmed manifestation '
                'of decompensated cirrhosis. K74.6 alone does not establish compensated status. '
                'Return unknown when the evidence is insufficient or conflicting.'
            ),
        },
    },
    {
        'capability_id': 'clinical_text_semantic_assessment',
        'keywords': (
            'nucleoside-naive', 'nucleoside naive',
            'nucleoside treatment-naive', 'nucleoside-treatment-naive', '核苷初治',
        ),
        'parameters': {
            'evidence_scope': 'treatment_history',
            'question': (
                'Is the pediatric patient explicitly documented as nucleos(t)ide-treatment-naive? '
                'Relevant analogues are entecavir, lamivudine, adefovir dipivoxil, telbivudine, '
                'tenofovir disoproxil fumarate (TDF), and tenofovir alafenamide fumarate (TAF). '
                'Current entecavir use alone does not establish prior exposure. Do not infer '
                'treatment-naive status merely because prior medication records are absent. '
                'Return unknown unless the record explicitly establishes treatment-naive status '
                'or prior analogue treatment.'
            ),
        },
    },
    {
        'capability_id': 'diagnosis_name_matching',
        'keywords': ('duodenal ulcer', '十二指肠溃疡'),
        'parameters': {
            'operator': 'contains',
            'match_values': [
                '十二指肠溃疡', '十二指肠球部溃疡', '十二指肠消化性溃疡',
                'Duodenal ulcer', 'Duodenal peptic ulcer',
            ],
        },
    },
    {
        'capability_id': 'diagnosis_name_matching',
        'keywords': (
            'reflux esophagitis', 'gastroesophageal reflux',
            '反流性食管炎', '胃食管反流',
        ),
        'parameters': {
            'operator': 'contains',
            'match_values': [
                '反流性食管炎', '反流性食道炎', '胃食管反流病伴食管炎',
                'Reflux esophagitis', 'Reflux oesophagitis', 'GERD with esophagitis',
            ],
        },
    },
    {
        'capability_id': 'diagnosis_name_matching',
        'keywords': ('hyperphosphatemia', '高磷血症'),
        'parameters': {
            'operator': 'contains',
            'match_values': [
                '高磷血症', '高血磷', '血磷升高',
                'Hyperphosphatemia', 'Hyperphosphataemia', 'Elevated serum phosphate',
            ],
        },
    },
    {
        'capability_id': 'prior_first_line_ppi_exposure',
        'keywords': (
            'first-line ppi', 'prior ppi', 'previous ppi',
            'proton pump inhibitor',
            'second-line treatment', 'second line treatment', '二线用药',
        ),
        'parameters': {},
    },
    {
        'capability_id': 'charge_record_filtering',
        'keywords': ('venous blood collection', '静脉采血'),
        'parameters': {
            'operator': 'contains',
            'match_values': ['静脉采血', 'Venous blood collection'],
            'relation': 'same_time_with_applicability',
        },
    },
    {
        'capability_id': 'charge_same_day_relation',
        'keywords': ('emergency consultation fee', '急诊诊查费'),
        'parameters': {
            'target_match_values': ['急诊监护费', 'Emergency Monitoring Fee'],
            'related_match_values': ['急诊诊查费', 'Emergency Consultation Fee'],
        },
    },
    {
        'capability_id': 'charge_frequency_limit',
        'keywords': ('7-day period', '7 day period', '7 days', '7天', '限制次数为1'),
        'parameters': {
            'match_values': ['糖化血红蛋白测定', 'Glycated Hemoglobin Assay'],
            'window_days': 7, 'max_quantity': 1,
        },
    },
    {
        'capability_id': 'charge_surcharge_limit',
        'keywords': ('immunological method', 'immunological-method', 'immunoassay', '免疫学方法', '免疫法'),
        'parameters': {
            'match_values': ['免疫学方法加收', '免疫化学法加收', '免疫法加收', 'Immunological Method Surcharge'],
            'operator': '<=', 'threshold': 10,
        },
    },
    {
        'capability_id': 'charge_surcharge_limit',
        'keywords': ('chromatography method', 'chromatography-method', 'chromatography', '色谱法'),
        'parameters': {
            'match_values': ['色谱法加收', 'Chromatography Method Surcharge'],
            'operator': '<=', 'threshold': 15,
        },
    },
    {
        'capability_id': 'charge_record_filtering',
        'keywords': ('arterial blood collection', '动脉采血'),
        'parameters': {
            'operator': 'contains',
            'match_values': ['动脉采血', 'Arterial blood collection'],
            'relation': 'same_time_with_applicability',
        },
    },
]


TRACEABLE_ALIAS_GROUPS = [
    ('艾普拉唑', 'Ilaprazole'),
    ('醋酸钙', 'Calcium acetate', 'Calcium acetate tablets'),
    ('恩替卡韦口服溶液', 'Entecavir Oral Solution'),
    (
        '慢性乙型肝炎', '慢性乙型病毒性肝炎', '慢性乙肝', '慢性HBV感染',
        'chronic hepatitis b', 'chronic hbv infection', 'CHB',
    ),
    (
        '十二指肠溃疡', '十二指肠球部溃疡', '十二指肠消化性溃疡',
        'Duodenal ulcer', 'Duodenal peptic ulcer',
    ),
    (
        '反流性食管炎', '反流性食道炎', '胃食管反流病伴食管炎',
        'Reflux esophagitis', 'Reflux oesophagitis', 'GERD with esophagitis',
    ),
    (
        '高磷血症', '高血磷', '血磷升高',
        'Hyperphosphatemia', 'Hyperphosphataemia', 'Elevated serum phosphate',
    ),
    ('静脉注射', 'Intravenous injection'),
    ('静脉采血', 'Venous blood collection'),
    ('动脉加压注射', 'Arterial pressure injection'),
    ('动脉采血', 'Arterial blood collection'),
    ('糖化血红蛋白测定', 'Glycated Hemoglobin Assay', 'Glycated Hemoglobin Test'),
    ('急诊监护费', 'Emergency Monitoring Fee'),
    ('急诊诊查费', 'Emergency Consultation Fee'),
    ('普通病房床位费', 'General Ward Bed Fee'),
    ('免疫学方法加收', '免疫化学法加收', '免疫法加收', 'Immunological Method Surcharge'),
    ('色谱法加收', 'Chromatography Method Surcharge'),
]


DIAGNOSIS_CONCEPTS = [
    {
        'aliases': TRACEABLE_ALIAS_GROUPS[3],
        'icd_codes': ['B18.1'],
        'icd_code_policy': 'equivalent',
    },
    {
        'aliases': TRACEABLE_ALIAS_GROUPS[4],
        'icd_codes': ['K26'],
        'icd_code_policy': 'equivalent',
    },
    {
        'aliases': TRACEABLE_ALIAS_GROUPS[5],
        'icd_codes': ['K21.0'],
        'icd_code_policy': 'equivalent',
    },
    {
        'aliases': TRACEABLE_ALIAS_GROUPS[6],
        'icd_codes': ['E83.3'],
        'icd_code_policy': 'supporting_only',
    },
]


def resolve_bindings(
    irr: dict[str, str],
    atomic_constraints: list[dict[str, str]],
    logic_tree: dict[str, Any] | str,
    *,
    mode: str,
    fallback_enabled: bool,
    llm_request: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    normalized_mode = (mode or 'hybrid').strip().lower()
    if normalized_mode not in {'llm', 'deterministic', 'hybrid'}:
        raise ValueError(f'Unsupported RULE_BINDING_MODE: {mode}')

    if normalized_mode == 'deterministic':
        return _deterministic_resolution(
            irr, atomic_constraints, source='deterministic',
        )

    try:
        if llm_request is None:
            raise RuntimeError('LLM binding request is unavailable.')
        raw_plan = llm_request()
        resolved = validate_and_materialize_binding_plan(
            raw_plan,
            irr,
            atomic_constraints,
            logic_tree,
        )
        if resolved['binding_validation']['valid']:
            resolved['binding_source'] = 'llm'
            _annotate_bindings(resolved, 'llm')
            return resolved
        failure_reason = '; '.join(resolved['binding_validation']['errors'])
    except Exception as exc:
        failure_reason = str(exc) or exc.__class__.__name__

    if normalized_mode == 'hybrid' or fallback_enabled:
        fallback = _deterministic_resolution(
            irr, atomic_constraints, source='deterministic_fallback',
        )
        fallback['binding_validation']['fallback_reason'] = failure_reason
        return fallback

    unbound = _unbound_resolution(irr, atomic_constraints, failure_reason)
    unbound['binding_source'] = 'llm'
    _annotate_bindings(unbound, 'llm')
    return unbound


def resolve_applicability_binding(irr: dict[str, str]) -> dict[str, Any]:
    category = irr.get('rule_category', '').strip()
    object_text = irr.get('constraint_object', '').strip()
    strategy = CATEGORY_STRATEGIES.get(category)
    profile = None
    if strategy:
        lowered = object_text.lower()
        profile = next(
            (
                item for item in OBJECT_PROFILES
                if item['kind'] == strategy['object_kind']
                and any(keyword.lower() in lowered for keyword in item['keywords'])
            ),
            None,
        )
    if strategy and strategy['object_kind'] == 'charge' and object_text and not profile:
        profile = {'match_values': [object_text]}
    if not strategy or not profile:
        return _unbound_applicability(
            object_text,
            'No approved applicability capability matches the Constraint Object.',
            strategy['name'] if strategy else 'unsupported_rule_category',
        )

    capability_id = strategy['capability_ids'][0]
    parameters = {
        'operator': 'contains',
        'match_values': deepcopy(profile['match_values']),
    }
    if capability_id == 'charge_record_filtering':
        parameters['relation'] = 'exists'
        parameters['match_strategy'] = (
            'base_with_qualifiers'
            if strategy['name'] == 'duplicate_charge'
            else 'normalized_exact'
        )
        parameters['item_codes'] = []
    return materialize_binding(
        capability_id,
        parameters,
        role='applicability',
        object_text=object_text,
        compilation_strategy=strategy['name'],
    )


def resolve_constraint_bindings(
    atomic_constraints: list[dict[str, str]],
    irr: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    bindings = []
    for atom in atomic_constraints:
        searchable = atom['normalized_constraint'].lower()
        trace_text = ' '.join((searchable, atom['source_span'].lower(),
                               (irr or {}).get('constraint_object', '').lower(),
                               (irr or {}).get('constraint_condition', '').lower()))
        profile = _derive_charge_profile(atom, irr or {})
        object_text = (irr or {}).get('constraint_object', '').lower()
        is_ilaprazole_second_line = (
            any(marker in object_text for marker in ('ilaprazole', '\u827e\u666e\u62c9\u5511'))
            and any(marker in searchable for marker in ('second-line', 'second line', '\u4e8c\u7ebf'))
        )
        if profile is None and is_ilaprazole_second_line:
            profile = next(
                item for item in CONSTRAINT_PROFILES
                if item['capability_id'] == 'prior_first_line_ppi_exposure'
            )
        profile = profile or next(
            (
                item for item in CONSTRAINT_PROFILES
                if any(keyword.lower() in searchable for keyword in item['keywords'])
            ),
            None,
        )
        if profile is None:
            source_matches = [
                item for item in CONSTRAINT_PROFILES
                if any(keyword.lower() in trace_text for keyword in item['keywords'])
            ]
            if len(source_matches) == 1:
                profile = source_matches[0]
        if profile is None:
            bindings.append(_unbound_constraint(
                atom,
                'No approved EMR capability matches this constraint.',
            ))
            continue
        parameters = deepcopy(profile['parameters'])
        if profile['capability_id'] == 'charge_surcharge_limit' and 'base_match_values' not in parameters:
            parameters['base_match_values'] = [(irr or {}).get('constraint_object', '')]
            parameters['method_match_values'] = parameters.pop('match_values', [])
            parameters['item_codes'] = []
        bindings.append(materialize_binding(
            profile['capability_id'],
            parameters,
            role='constraint',
            atom=atom,
        ))
    return bindings


def _derive_charge_profile(
    atom: dict[str, str], irr: dict[str, str],
) -> dict[str, Any] | None:
    category = irr.get('rule_category', '').strip().lower()
    object_text = irr.get('constraint_object', '').strip()
    condition = irr.get('constraint_condition', '').strip()
    normalized_atom = str(atom.get('normalized_constraint') or '').lower()
    full_text = f'{object_text} {condition}'.lower()
    if not object_text or not condition:
        return None
    if category in {'excessive frequency billing', '超频次收费'}:
        window_match = re.search(r'(?:周期(?:为)?\s*)?(\d+(?:\.\d+)?)\s*天', condition)
        if not window_match:
            window_match = re.search(r'(\d+(?:\.\d+)?)\s*[- ]?day', full_text)
        maximum_match = re.search(r'(?:限制次数(?:为)?|最多(?:收费)?|不超过|上限(?:数量)?)\s*(\d+(?:\.\d+)?)', condition)
        if not maximum_match:
            maximum_match = re.search(
                r'(?:max(?:imum)?|at most|no more than|must not exceed)\D*(\d+(?:\.\d+)?)',
                f'{full_text} {normalized_atom}',
            )
        if window_match and maximum_match:
            return {
                'capability_id': 'charge_frequency_limit',
                'parameters': {
                    'match_values': [object_text],
                    'window_days': float(window_match.group(1)),
                    'max_quantity': float(maximum_match.group(1)),
                    'item_codes': [],
                },
            }
    if category in {'duplicate charge', '重复收费'} and any(
        marker in full_text for marker in (
            '同日', '单日', '同一自然日', '同时收费', '同时收取', '不得同时',
            'same day', 'calendar day', 'charged simultaneously',
        )
    ):
        related_match = re.search(r'不得与[“"\']?(.+?)[”"\']?同时收费', condition)
        related = related_match.group(1).strip() if related_match else ''
        if not related:
            related_match = re.search(
                r'不得同时(?:收费|收取)[“"\']?(.+?)[”"\']?(?:[。；;]|$)',
                condition,
            )
            related = related_match.group(1).strip() if related_match else ''
        if not related:
            pair_match = re.search(r'([^，,。；;]+?)与([^，,。；;]+?)不得同时收费', condition)
            if pair_match:
                pair = [item.strip(' “”"') for item in pair_match.groups()]
                related = next(
                    (item for item in pair if object_text not in item and item not in object_text),
                    pair[-1],
                )
        if not related:
            english_match = re.search(r'(?:with|and)\s+(.+?)\s+(?:on|during)\s+the\s+same\s+day', condition, re.I)
            related = english_match.group(1).strip() if english_match else ''
        if not related:
            english_match = re.search(
                r'on\s+(?:the\s+)?same\s+(?:calendar\s+)?day\s+as\s+(?:the\s+)?(.+?)(?:[.;]|$)',
                condition,
                re.I,
            )
            related = english_match.group(1).strip() if english_match else ''
        if not related:
            english_match = re.search(
                r'(?:together|simultaneously)\s+with\s+(?:the\s+)?(.+?)(?:\s+on\s+(?:the\s+)?same\s+(?:calendar\s+)?day)?(?:[.;]|$)',
                condition,
                re.I,
            )
            related = english_match.group(1).strip() if english_match else ''
        if related:
            return {
                'capability_id': 'charge_same_day_relation',
                'parameters': {
                    'target_match_values': [object_text],
                    'related_match_values': [related],
                    'target_item_codes': [], 'related_item_codes': [],
                },
            }
    if category in {'over-standard charge', '超标准收费'}:
        candidates = []
        for fragment in re.split(r'[，,；;]', condition):
            match = re.search(r'(.+?)加收\s*(\d+(?:\.\d+)?)\s*元', fragment.strip())
            if match:
                method = match.group(1).strip(' ：:、')
                candidates.append((method, float(match.group(2))))
        # The source span may contain every method/amount in the policy.  Select
        # among multiple surcharge clauses from the atom's own normalized
        # meaning, otherwise both atoms can accidentally bind to clause one.
        for method, threshold in candidates:
            method_key = method.lower().replace('方法', '').replace('法', '')
            number_marker = f'{threshold:g}'
            comparable_atom = normalized_atom.replace('method', '').replace('-', ' ')
            if (
                method.lower() in normalized_atom
                or (method_key and method_key in comparable_atom)
                or number_marker in normalized_atom
            ):
                return {
                    'capability_id': 'charge_surcharge_limit',
                    'parameters': {
                        'base_match_values': [object_text],
                        'method_match_values': [f'{method}加收'],
                        'item_codes': [],
                        'operator': '<=', 'threshold': threshold,
                    },
                }
        if len(candidates) == 1:
            method, threshold = candidates[0]
            return {
                'capability_id': 'charge_surcharge_limit',
                'parameters': {
                    'base_match_values': [object_text],
                    'method_match_values': [f'{method}加收'],
                    'item_codes': [],
                    'operator': '<=', 'threshold': threshold,
                },
            }
    return None


def validate_and_materialize_binding_plan(
    plan: dict[str, Any],
    irr: dict[str, str],
    atomic_constraints: list[dict[str, str]],
    logic_tree: dict[str, Any] | str,
) -> dict[str, Any]:
    errors: list[str] = []
    if not isinstance(plan, dict):
        raise ValueError('Binding LLM output must be a JSON object.')
    unknown_top_level = sorted(
        set(plan) - {'applicability_binding', 'constraint_bindings'}
    )
    if unknown_top_level:
        errors.append(
            f"Binding output contains unsupported fields: {', '.join(unknown_top_level)}."
        )

    app_plan = plan.get('applicability_binding')
    constraint_plans = plan.get('constraint_bindings')
    if not isinstance(app_plan, dict):
        app_plan = {}
        errors.append('Applicability: missing applicability_binding object.')
    if not isinstance(constraint_plans, list):
        constraint_plans = []
        errors.append('Constraint bindings must be an array.')

    allowed_app_fields = {
        'status', 'capability_id', 'parameters', 'source_reference', 'reason',
    }
    forbidden = sorted(set(app_plan) - allowed_app_fields)
    if forbidden:
        errors.append(
            f"Applicability: LLM output contains unsupported fields: {', '.join(forbidden)}."
        )

    app_binding = _validate_and_materialize_applicability(app_plan, irr, errors)
    atom_map = {atom['id']: atom for atom in atomic_constraints}
    plans_by_id: dict[str, list[dict[str, Any]]] = {}
    for index, item in enumerate(constraint_plans):
        if not isinstance(item, dict):
            errors.append(f'Constraint binding at index {index} must be an object.')
            continue
        atomic_id = str(item.get('atomic_id') or '').strip()
        plans_by_id.setdefault(atomic_id, []).append(item)

    bindings = []
    for atom in atomic_constraints:
        items = plans_by_id.get(atom['id'], [])
        if len(items) != 1:
            errors.append(
                f"{atom['id']}: expected exactly one binding, received {len(items)}."
            )
            bindings.append(_unbound_constraint(atom, 'Missing or duplicate LLM binding.'))
            continue
        bindings.append(_validate_and_materialize_constraint(items[0], atom, irr, errors))

    unknown_ids = sorted(set(plans_by_id) - set(atom_map))
    for atomic_id in unknown_ids:
        errors.append(f'{atomic_id or "<empty>"}: atomic_id is not defined by semantic decomposition.')

    referenced_ids = _logic_references(logic_tree)
    for atomic_id in referenced_ids:
        binding = next(
            (item for item in bindings if item['atomic_constraint_id'] == atomic_id),
            None,
        )
        if not binding or binding['status'] != 'bound':
            errors.append(f'{atomic_id}: logic tree atom is not successfully bound.')

    if app_binding['status'] != 'bound':
        errors.append('Applicability: binding is not successfully bound.')

    errors = list(dict.fromkeys(errors))
    return {
        'applicability_binding': app_binding,
        'constraint_bindings': bindings,
        'binding_source': 'llm',
        'binding_validation': {'valid': not errors, 'errors': errors},
    }


def materialize_binding(
    capability_id: str,
    parameters: dict[str, Any],
    *,
    role: str,
    atom: dict[str, str] | None = None,
    object_text: str = '',
    compilation_strategy: str = '',
) -> dict[str, Any]:
    capability = get_capability(capability_id)
    if capability is None:
        raise ValueError(f'Unknown capability_id {capability_id}.')

    parameters = deepcopy(parameters)
    for key in (
        'match_values', 'target_match_values', 'related_match_values',
        'base_match_values', 'method_match_values',
    ):
        if key in parameters:
            parameters[key] = _expand_approved_aliases(parameters[key])
    runtime = deepcopy(capability['runtime'])
    function_parameters = deepcopy(parameters)
    if capability_id in {'medication_name_matching', 'diagnosis_name_matching'}:
        runtime['match_values'] = deepcopy(parameters['match_values'])
        if capability_id == 'diagnosis_name_matching':
            lowered_values = {
                str(value).strip().lower() for value in runtime['match_values']
            }
            concept = next((
                item for item in DIAGNOSIS_CONCEPTS
                if lowered_values.intersection(
                    str(alias).strip().lower() for alias in item['aliases']
                )
            ), None)
            runtime['icd_codes'] = deepcopy(
                concept['icd_codes'] if concept else []
            )
            runtime['icd_code_policy'] = (
                concept['icd_code_policy'] if concept else 'equivalent'
            )
            function_parameters['match_values'] = deepcopy(runtime['match_values'])
            function_parameters['icd_codes'] = deepcopy(runtime['icd_codes'])
            function_parameters['icd_code_policy'] = runtime['icd_code_policy']
    elif capability_id == 'charge_record_filtering':
        runtime['match_values'] = deepcopy(parameters['match_values'])
        runtime['match_strategy'] = parameters.get('match_strategy', 'contains')
        runtime['item_codes'] = deepcopy(parameters.get('item_codes', []))
        relation = parameters.get('relation', 'exists')
        runtime['relation'] = (
            'same_time_with_applicability'
            if relation == 'same_time_with_applicability'
            else None
        )
        if runtime['relation'] is None:
            runtime.pop('time_field', None)
    elif capability_id in {'age_comparison', 'numeric_comparison'}:
        runtime['comparisons'] = [
            (parameters['operator'], parameters['threshold']),
        ]
    elif capability_id == 'age_range':
        runtime['comparisons'] = [
            (parameters['lower_operator'], parameters['lower']),
            (parameters['upper_operator'], parameters['upper']),
        ]
    elif capability_id in {
        'statistical_calculation', 'temporal_interval_calculation',
    }:
        runtime.update({
            'method': parameters['method'],
            'operator': parameters['operator'],
            'threshold': parameters['threshold'],
        })
    elif capability_id == 'list_membership':
        runtime['expected_values'] = deepcopy(parameters['expected_values'])
    elif capability_id == 'charge_same_day_relation':
        runtime.update({
            'target_match_values': deepcopy(parameters['target_match_values']),
            'related_match_values': deepcopy(parameters['related_match_values']),
            'target_item_codes': deepcopy(parameters.get('target_item_codes', [])),
            'related_item_codes': deepcopy(parameters.get('related_item_codes', [])),
        })
    elif capability_id == 'charge_frequency_limit':
        runtime.update({
            'match_values': deepcopy(parameters['match_values']),
            'window_days': parameters['window_days'],
            'max_quantity': parameters['max_quantity'],
            'item_codes': deepcopy(parameters.get('item_codes', [])),
        })
    elif capability_id == 'charge_surcharge_limit':
        runtime.update({
            'base_match_values': deepcopy(parameters['base_match_values']),
            'method_match_values': deepcopy(parameters['method_match_values']),
            'item_codes': deepcopy(parameters.get('item_codes', [])),
            'operator': parameters['operator'],
            'threshold': parameters['threshold'],
        })
    elif capability_id == 'clinical_text_semantic_assessment':
        runtime['question'] = parameters['question']
        normalized = str((atom or {}).get('normalized_constraint') or '').lower()
        if 'compensated' in normalized:
            profile = next(
                item for item in CONSTRAINT_PROFILES
                if item['capability_id'] == capability_id
                and 'compensated liver disease' in item['keywords']
            )
            runtime['question'] = profile['parameters']['question']
            runtime['supporting_evidence'] = [
                'Explicit documentation of compensated liver disease or compensated cirrhosis',
                'Child-Pugh A as supporting evidence only',
            ]
            runtime['contrary_evidence'] = [
                'Clinically confirmed cirrhosis-related ascites',
                'Variceal bleeding',
                'Overt hepatic encephalopathy',
                'Other clinically confirmed manifestations of decompensated cirrhosis',
            ]
            runtime['interpretation_notes'] = [
                'Child-Pugh A alone does not establish compensated status',
                'K74.6 alone indicates cirrhosis but not compensated status',
            ]
            function_parameters['question'] = runtime['question']
        elif any(marker in normalized for marker in ('nucleoside', 'nucleos(t)ide', '核苷')):
            profile = next(
                item for item in CONSTRAINT_PROFILES
                if item['capability_id'] == capability_id
                and 'nucleoside-treatment-naive' in item['keywords']
            )
            runtime['question'] = profile['parameters']['question']
            runtime['nucleos_tide_analogues'] = [
                'Entecavir', 'Lamivudine', 'Adefovir dipivoxil', 'Telbivudine',
                'Tenofovir disoproxil fumarate (TDF)',
                'Tenofovir alafenamide fumarate (TAF)',
            ]
            runtime['context_paths'] = [
                *runtime.get('context_paths', []),
                '用药信息.药品通用名',
                '用药信息.药品名',
            ]
            runtime['context_paths'] = list(dict.fromkeys(runtime['context_paths']))
            function_parameters['question'] = runtime['question']
            function_parameters['nucleos_tide_analogues'] = deepcopy(
                runtime['nucleos_tide_analogues']
            )

    materialized_field = capability['field']
    materialized_field_key = capability['field_key']
    variants = capability.get('materialization_variants', {})
    if variants:
        variant = variants[parameters['evidence_scope']]
        materialized_field = variant['field']
        materialized_field_key = variant['field_key']

    paths = runtime.get('context_paths') or [
        f"{source}.{runtime['field_path']}"
        for source in (runtime.get('source_paths') or [runtime.get('source_path')])
        if source and runtime.get('field_path')
    ]
    if capability_id == 'charge_same_day_relation':
        paths = [f"{runtime['source_path']}.{runtime['field_path']}",
                 f"{runtime['source_path']}.{runtime['date_field']}",
                 f"{runtime['source_path']}.{runtime['quantity_field']}",
                 f"{runtime['source_path']}.{runtime['amount_field']}"]
    elif capability_id == 'charge_frequency_limit':
        paths = [f"{runtime['source_path']}.{runtime['field_path']}",
                 f"{runtime['source_path']}.{runtime['date_field']}",
                 f"{runtime['source_path']}.{runtime['quantity_field']}"]
    elif capability_id == 'charge_surcharge_limit':
        paths = [f"{runtime['source_path']}.{runtime['field_path']}",
                 f"{runtime['source_path']}.{runtime['unit_price_field']}",
                 f"{runtime['source_path']}.{runtime['quantity_field']}",
                 f"{runtime['source_path']}.{runtime['amount_field']}",
                 f"{runtime['source_path']}.{runtime['date_field']}"]
    if runtime.get('code_field'):
        paths.insert(1, f"{runtime['source_path']}.{runtime['code_field']}")
    evidence_sources = [
        {'data_source': path.rsplit('.', 1)[0],
         'field': path.rsplit('.', 1)[1], 'path': path}
        for path in paths if '.' in path
    ]
    runtime['evidence_sources'] = deepcopy(evidence_sources)

    common = {
        'binding_type': role,
        'capability_id': capability_id,
        'status': 'bound',
        'validation_status': 'valid',
        'data_source': capability['data_source'],
        'field': materialized_field,
        'field_key': materialized_field_key,
        'logical_label': materialized_field,
        'evidence_sources': evidence_sources,
        'source_count': len(evidence_sources),
        'audit_function': capability['function'],
        'function_parameters': function_parameters,
        'expected_condition': True if role == 'applicability' else atom['normalized_constraint'],
        'runtime': runtime,
    }
    if role == 'applicability':
        common.update({
            'object': object_text,
            'compilation_strategy': compilation_strategy,
        })
    else:
        common.update({
            'atomic_constraint_id': atom['id'],
            'normalized_constraint': atom['normalized_constraint'],
        })
    return common


def _validate_and_materialize_applicability(
    plan: dict[str, Any],
    irr: dict[str, str],
    errors: list[str],
) -> dict[str, Any]:
    object_text = irr.get('constraint_object', '').strip()
    strategy = CATEGORY_STRATEGIES.get(irr.get('rule_category', '').strip())
    if plan.get('status') != 'bound':
        reason = str(plan.get('reason') or 'No approved applicability capability was selected.')
        errors.append(f'Applicability: {reason}')
        return _unbound_applicability(
            object_text,
            reason,
            strategy['name'] if strategy else 'unsupported_rule_category',
        )

    capability_id = str(plan.get('capability_id') or '').strip()
    if not strategy or capability_id not in strategy['capability_ids']:
        errors.append(
            f'Applicability: capability_id {capability_id or "<empty>"} is not approved for this rule category.'
        )
        return _unbound_applicability(
            object_text,
            'Invalid applicability capability.',
            strategy['name'] if strategy else 'unsupported_rule_category',
        )
    reference = plan.get('source_reference') or {}
    if (
        reference.get('type') != 'constraint_object'
        or str(reference.get('text') or '').strip().lower() != object_text.lower()
    ):
        errors.append('Applicability: source_reference must exactly reference Constraint Object.')

    parameters = plan.get('parameters')
    parameter_errors = _validate_parameters(
        capability_id,
        parameters,
        object_text,
        prefix='Applicability',
    )
    errors.extend(parameter_errors)
    if parameter_errors:
        return _unbound_applicability(
            object_text,
            'Invalid applicability parameters.',
            strategy['name'],
        )
    return materialize_binding(
        capability_id,
        parameters,
        role='applicability',
        object_text=object_text,
        compilation_strategy=strategy['name'],
    )


def _validate_and_materialize_constraint(
    plan: dict[str, Any],
    atom: dict[str, str],
    irr: dict[str, str],
    errors: list[str],
) -> dict[str, Any]:
    allowed_fields = {
        'atomic_id', 'status', 'capability_id', 'parameters', 'source_span', 'reason',
    }
    forbidden = sorted(set(plan) - allowed_fields)
    if forbidden:
        errors.append(
            f"{atom['id']}: LLM output contains unsupported fields: {', '.join(forbidden)}."
        )
    if plan.get('status') != 'bound':
        reason = str(plan.get('reason') or 'No approved capability can evaluate this condition.')
        errors.append(f"{atom['id']}: {reason}")
        return _unbound_constraint(atom, reason)

    capability_id = str(plan.get('capability_id') or '').strip()
    capability = CAPABILITY_CATALOG.get(capability_id)
    if not capability or 'constraint' not in capability.get('roles', []):
        errors.append(
            f"{atom['id']}: capability_id {capability_id or '<empty>'} is not an approved constraint capability."
        )
        return _unbound_constraint(atom, 'Invalid capability_id.')

    supplied_span = str(plan.get('source_span') or '').strip()
    if supplied_span != atom['source_span']:
        errors.append(f"{atom['id']}: source_span was modified by the binding model.")

    trace_text = ' '.join([
        atom['normalized_constraint'],
        atom['source_span'],
        irr.get('constraint_object', ''),
    ])
    parameters = plan.get('parameters')
    parameter_errors = _validate_parameters(
        capability_id,
        parameters,
        trace_text,
        prefix=atom['id'],
    )
    errors.extend(parameter_errors)
    if parameter_errors or forbidden:
        return _unbound_constraint(atom, 'Binding validation failed.')
    return materialize_binding(
        capability_id,
        parameters,
        role='constraint',
        atom=atom,
    )


def _validate_parameters(
    capability_id: str,
    parameters: Any,
    trace_text: str,
    *,
    prefix: str,
) -> list[str]:
    capability = CAPABILITY_CATALOG.get(capability_id)
    if capability is None:
        return [f'{prefix}: unknown capability_id {capability_id}.']
    if not isinstance(parameters, dict):
        return [f'{prefix}: parameters must be an object.']

    errors = []
    schema = capability['parameter_schema']
    unknown = sorted(set(parameters) - set(schema))
    if unknown:
        errors.append(f'{prefix}: unsupported parameters: {", ".join(unknown)}.')
    for name in capability.get('required_parameters', []):
        if name not in parameters:
            errors.append(f'{prefix}: missing required parameter {name}.')
    for name, value in parameters.items():
        spec = schema.get(name)
        if not spec:
            continue
        expected_type = spec.get('type')
        if expected_type == 'string' and not isinstance(value, str):
            errors.append(f'{prefix}: parameter {name} must be a string.')
            continue
        if expected_type == 'number' and (
            isinstance(value, bool) or not isinstance(value, (int, float))
        ):
            errors.append(f'{prefix}: parameter {name} must be a number.')
            continue
        if expected_type == 'array':
            if not isinstance(value, list):
                errors.append(f'{prefix}: parameter {name} must be an array.')
                continue
            if len(value) < spec.get('minItems', 0):
                errors.append(f'{prefix}: parameter {name} contains too few values.')
            if spec.get('items', {}).get('type') == 'string' and not all(
                isinstance(item, str) and item.strip() for item in value
            ):
                errors.append(f'{prefix}: parameter {name} must contain non-empty strings.')
        if 'enum' in spec and value not in spec['enum']:
            errors.append(f'{prefix}: parameter {name} has unsupported value {value!r}.')
        if isinstance(value, str) and len(value) < spec.get('minLength', 0):
            errors.append(f'{prefix}: parameter {name} is too short.')

    if errors:
        return errors
    return _validate_parameter_traceability(
        capability_id,
        parameters,
        trace_text,
        prefix,
    )


def _validate_parameter_traceability(
    capability_id: str,
    parameters: dict[str, Any],
    trace_text: str,
    prefix: str,
) -> list[str]:
    errors = []
    lowered = trace_text.lower()
    numbers = {
        float(value) for value in re.findall(r'(?<![a-z])\d+(?:\.\d+)?', lowered)
    }
    numeric_values = []
    if 'threshold' in parameters:
        numeric_values.append(parameters['threshold'])
    numeric_values.extend(
        parameters[name] for name in ('lower', 'upper', 'window_days', 'max_quantity')
        if name in parameters
    )
    for value in numeric_values:
        if float(value) not in numbers and not (
            capability_id == 'age_comparison'
            and float(value) == 18
            and 'adult' in lowered
        ):
            errors.append(f'{prefix}: numeric value {value} is not traceable to the rule text.')

    if capability_id in {
        'age_comparison', 'age_range', 'numeric_comparison',
        'statistical_calculation', 'temporal_interval_calculation',
        'charge_surcharge_limit',
    }:
        operator_items = [
            (name, parameters[name])
            for name in ('operator', 'lower_operator', 'upper_operator')
            if name in parameters
        ]
        for name, operator in operator_items:
            surcharge_limit = (
                capability_id == 'charge_surcharge_limit'
                and operator == '<='
                and any(marker in lowered for marker in ('surcharge', 'additional charge', '加收'))
            )
            if not surcharge_limit and not _operator_is_traceable(operator, lowered, name):
                errors.append(
                    f'{prefix}: {name} value {operator!r} is not traceable to the rule text.'
                )

    for key in (
        'match_values', 'expected_values', 'target_match_values',
        'related_match_values', 'base_match_values', 'method_match_values',
    ):
        for value in parameters.get(key, []):
            if not _value_is_traceable(str(value), lowered):
                errors.append(
                    f'{prefix}: {key} value {value!r} is not traceable to the rule text or approved aliases.'
                )

    relation = parameters.get('relation')
    if relation == 'same_time_with_applicability' and not any(
        marker in lowered for marker in ('same time', 'simultaneous', '同时', '同一秒', '同日')
    ):
        errors.append(f'{prefix}: same-time relation is not traceable to the rule text.')
    if capability_id == 'charge_same_day_relation' and not any(
        marker in lowered for marker in ('same day', 'calendar day', '同日', '单日', '同一自然日')
    ):
        errors.append(f'{prefix}: same-day relation is not traceable to the rule text.')
    if capability_id == 'charge_frequency_limit' and not any(
        marker in lowered for marker in ('period', 'day', 'frequency', '周期', '天', '频次')
    ):
        errors.append(f'{prefix}: rolling frequency window is not traceable to the rule text.')

    if capability_id == 'clinical_text_semantic_assessment':
        scope = parameters['evidence_scope']
        if scope == 'treatment_history' and not any(
            marker in lowered
            for marker in ('treatment', 'therapy', 'naive', 'history', '初治', '治疗', '病史')
        ):
            errors.append(f'{prefix}: treatment_history scope is not traceable to the atomic constraint.')
        question_words = {
            word for word in re.findall(r'[a-z]{4,}', parameters['question'].lower())
            if word not in {'does', 'record', 'patient', 'establish', 'medical'}
        }
        source_words = set(re.findall(r'[a-z]{4,}', lowered))
        if not question_words.intersection(source_words):
            errors.append(f'{prefix}: semantic question is not traceable to the atomic constraint.')
    return errors


def _value_is_traceable(value: str, lowered_source: str) -> bool:
    lowered_value = value.strip().lower()
    if lowered_value and lowered_value in lowered_source:
        return True
    for aliases in TRACEABLE_ALIAS_GROUPS:
        lowered_aliases = {item.lower() for item in aliases}
        if lowered_value in lowered_aliases and any(
            alias in lowered_source for alias in lowered_aliases
        ):
            return True
    return False


def _operator_is_traceable(operator: str, text: str, parameter_name: str) -> bool:
    markers = {
        '>': ('greater than', 'more than', 'exceeds', '超过', '>'),
        '>=': ('at least', 'or older', 'minimum', 'adult', '不少于', '不低于', '>='),
        '<': ('under', 'younger than', 'less than', 'below', '未满', '小于', '<'),
        '<=': ('at most', 'no more than', 'maximum', '不超过', '不高于', '<='),
        '==': ('equal to', 'exactly', '等于', '为', '=='),
    }
    if any(marker in text for marker in markers.get(operator, ())):
        return True
    if parameter_name == 'lower_operator' and operator == '>=':
        return bool(re.search(r'\b\d+(?:\.\d+)?\s+(?:to|through)\b', text))
    return False


def _expand_approved_aliases(values: list[str]) -> list[str]:
    expanded = list(values)
    lowered_values = {value.strip().lower() for value in values}
    for aliases in TRACEABLE_ALIAS_GROUPS:
        lowered_aliases = {item.lower() for item in aliases}
        if lowered_values.intersection(lowered_aliases):
            expanded.extend(aliases)
    return list(dict.fromkeys(expanded))


def _logic_references(node: Any) -> set[str]:
    if isinstance(node, str):
        return {node}
    references: set[str] = set()
    if isinstance(node, dict):
        for operands in node.values():
            if isinstance(operands, list):
                for operand in operands:
                    references.update(_logic_references(operand))
    return references


def _deterministic_resolution(
    irr: dict[str, str],
    atoms: list[dict[str, str]],
    *,
    source: str,
) -> dict[str, Any]:
    applicability = resolve_applicability_binding(irr)
    constraints = resolve_constraint_bindings(atoms, irr)
    errors = []
    if applicability['status'] != 'bound':
        errors.append('Applicability: Constraint Object has no approved applicability binding.')
    errors.extend(
        f"{item['atomic_constraint_id']}: {item['expected_condition']}"
        for item in constraints
        if item['status'] != 'bound'
    )
    result = {
        'applicability_binding': applicability,
        'constraint_bindings': constraints,
        'binding_source': source,
        'binding_validation': {'valid': not errors, 'errors': errors},
    }
    _annotate_bindings(result, source)
    return result


def _unbound_resolution(
    irr: dict[str, str],
    atoms: list[dict[str, str]],
    reason: str,
) -> dict[str, Any]:
    return {
        'applicability_binding': _unbound_applicability(
            irr.get('constraint_object', ''), reason, 'unresolved',
        ),
        'constraint_bindings': [
            _unbound_constraint(atom, reason) for atom in atoms
        ],
        'binding_source': 'llm',
        'binding_validation': {'valid': False, 'errors': [reason]},
    }


def _unbound_applicability(
    object_text: str,
    reason: str,
    strategy: str,
) -> dict[str, Any]:
    return {
        'binding_type': 'applicability',
        'object': object_text,
        'capability_id': None,
        'status': 'unbound',
        'validation_status': 'invalid',
        'compilation_strategy': strategy,
        'data_source': 'Unbound',
        'field': 'Unbound',
        'field_key': 'unbound',
        'audit_function': 'Unbound',
        'function_parameters': {},
        'expected_condition': reason,
    }


def _unbound_constraint(atom: dict[str, str], reason: str) -> dict[str, Any]:
    return {
        'binding_type': 'constraint',
        'atomic_constraint_id': atom['id'],
        'normalized_constraint': atom['normalized_constraint'],
        'capability_id': None,
        'status': 'unbound',
        'validation_status': 'invalid',
        'data_source': 'Unbound',
        'field': 'Unbound',
        'field_key': 'unbound',
        'audit_function': 'Unbound',
        'function_parameters': {},
        'expected_condition': reason,
    }


def _annotate_bindings(result: dict[str, Any], source: str) -> None:
    result['applicability_binding']['binding_source'] = source
    for binding in result['constraint_bindings']:
        binding['binding_source'] = source
