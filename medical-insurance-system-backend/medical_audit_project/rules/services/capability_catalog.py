from __future__ import annotations

from copy import deepcopy
from typing import Any


COMPARISON_OPERATORS = ['>', '>=', '<', '<=', '==']


# This is the single authoritative definition of executable rule capabilities.
# Public fields may be sent to the binding LLM; runtime fields never leave the
# backend and are attached only after deterministic validation.
CAPABILITY_CATALOG: dict[str, dict[str, Any]] = {
    'medication_name_matching': {
        'capability_id': 'medication_name_matching',
        'description': 'Match an audited medication by generic medication name.',
        'roles': ['applicability'],
        'object_kinds': ['medication'],
        'data_source': 'Medication Records',
        'field': 'Generic Drug Name',
        'field_key': 'medication_name',
        'function': 'filter_list',
        'allowed_evidence_paths': [
            '用药信息.药品名',
            '用药信息.药品通用名',
            '用药信息.药品国家编码',
        ],
        'parameter_schema': {
            'operator': {'type': 'string', 'enum': ['contains']},
            'match_values': {
                'type': 'array', 'items': {'type': 'string'}, 'minItems': 1,
            },
        },
        'required_parameters': ['operator', 'match_values'],
        'supported_examples': [
            'The patient used Ilaprazole.',
            'The patient used Entecavir Oral Solution.',
        ],
        'runtime': {
            'mode': 'list_filter',
            'source_path': '用药信息',
            'field_path': '药品通用名',
        },
    },
    'diagnosis_name_matching': {
        'capability_id': 'diagnosis_name_matching',
        'description': 'Match a diagnosis using approved aliases and ICD-10 codes.',
        'roles': ['constraint'],
        'data_source': 'Diagnosis Records',
        'field': 'Diagnosis Name',
        'field_key': 'diagnosis_name',
        'function': 'diagnosis_concept_match',
        'allowed_evidence_paths': [
            '诊断.诊断名称',
            '诊断.ICD10名称',
            '诊断.ICD10编码',
        ],
        'parameter_schema': {
            'operator': {'type': 'string', 'enum': ['contains']},
            'match_values': {
                'type': 'array', 'items': {'type': 'string'}, 'minItems': 1,
            },
        },
        'required_parameters': ['operator', 'match_values'],
        'supported_examples': [
            'The patient has chronic hepatitis B.',
            'The patient has a diagnosis of duodenal ulcer.',
        ],
        'runtime': {
            'mode': 'diagnosis_concept_match',
            'name_paths': ['诊断.诊断名称', '诊断.ICD10名称'],
            'code_path': '诊断.ICD10编码',
            'context_paths': [
                '诊断.诊断名称',
                '诊断.ICD10名称',
                '诊断.ICD10编码',
            ],
        },
    },
    'prior_first_line_ppi_exposure': {
        'capability_id': 'prior_first_line_ppi_exposure',
        'description': (
            'Verify that a first-line PPI was recorded before the first use of '
            'ilaprazole.'
        ),
        'roles': ['constraint'],
        'data_source': 'Medication Records',
        'field': 'Medication Name and Charge Time',
        'field_key': 'prior_first_line_ppi_exposure',
        'function': 'medication_sequence',
        'allowed_evidence_paths': [
            '用药信息.药品名',
            '用药信息.药品通用名',
            '用药信息.开药信息.药品收费时间',
        ],
        'parameter_schema': {},
        'required_parameters': [],
        'supported_examples': [
            'Before the first use of ilaprazole, the patient received at least one first-line PPI.',
        ],
        'runtime': {
            'mode': 'prior_medication_exposure',
            'source_path': '用药信息',
            'name_fields': ['药品通用名', '药品名'],
            'date_path': '开药信息.药品收费时间',
            'target_match_values': ['艾普拉唑', 'Ilaprazole'],
            'prior_match_values': [
                '奥美拉唑', 'Omeprazole',
                '兰索拉唑', 'Lansoprazole',
                '泮托拉唑', 'Pantoprazole',
                '雷贝拉唑', 'Rabeprazole',
                '埃索美拉唑', 'Esomeprazole',
            ],
            'relation': 'before_first_target_use',
            'context_paths': [
                '用药信息.药品通用名',
                '用药信息.药品名',
                '用药信息.开药信息.药品收费时间',
            ],
        },
    },
    'age_comparison': {
        'capability_id': 'age_comparison',
        'description': 'Compare patient age with a policy-defined threshold.',
        'roles': ['constraint'],
        'data_source': 'Insurance Information',
        'field': 'Age',
        'field_key': 'patient_age',
        'function': 'is_compare',
        'parameter_schema': {
            'operator': {'type': 'string', 'enum': COMPARISON_OPERATORS},
            'threshold': {'type': 'number'},
        },
        'required_parameters': ['operator', 'threshold'],
        'supported_examples': ['The patient is at least 18 years old.'],
        'runtime': {
            'mode': 'numeric_comparison',
            'source_path': '医保信息',
            'field_path': '年龄',
        },
    },
    'age_range': {
        'capability_id': 'age_range',
        'description': 'Check whether patient age is within a policy-defined range.',
        'roles': ['constraint'],
        'data_source': 'Insurance Information',
        'field': 'Age',
        'field_key': 'patient_age',
        'function': 'is_compare',
        'parameter_schema': {
            'lower_operator': {'type': 'string', 'enum': ['>', '>=']},
            'lower': {'type': 'number'},
            'upper_operator': {'type': 'string', 'enum': ['<', '<=']},
            'upper': {'type': 'number'},
        },
        'required_parameters': [
            'lower_operator', 'lower', 'upper_operator', 'upper',
        ],
        'supported_examples': ['The patient is aged 2 to under 18 years.'],
        'runtime': {
            'mode': 'numeric_comparison',
            'source_path': '医保信息',
            'field_path': '年龄',
        },
    },
    'charge_record_filtering': {
        'capability_id': 'charge_record_filtering',
        'description': 'Match a charge item and optionally relate it to the audited charge time.',
        'roles': ['applicability', 'constraint'],
        'object_kinds': ['charge'],
        'data_source': 'Charge Records',
        'field': 'Charge Item Name',
        'field_key': 'charge_item_name',
        'function': 'filter_list',
        'parameter_schema': {
            'operator': {'type': 'string', 'enum': ['contains']},
            'match_values': {
                'type': 'array', 'items': {'type': 'string'}, 'minItems': 1,
            },
            'relation': {
                'type': 'string',
                'enum': ['exists', 'same_time_with_applicability'],
            },
            'match_strategy': {
                'type': 'string',
                'enum': ['contains', 'normalized_exact', 'base_with_qualifiers'],
            },
            'item_codes': {'type': 'array', 'items': {'type': 'string'}},
        },
        'required_parameters': ['operator', 'match_values'],
        'supported_examples': [
            'A venous blood collection is charged at the same time.',
            'The audited charge item exists.',
        ],
        'runtime': {
            'mode': 'list_filter',
            'source_path': '收费报告',
            'field_path': '收费项目名称',
            'time_field': '收费日期',
        },
    },
    'charge_same_day_relation': {
        'capability_id': 'charge_same_day_relation',
        'description': 'Check whether two charge items occur on the same calendar day.',
        'roles': ['constraint'],
        'data_source': 'Charge Records',
        'field': 'Charge Item and Date',
        'field_key': 'charge_item_date_relation',
        'function': 'charge_same_day',
        'allowed_evidence_paths': [
            '收费报告.收费项目名称', '收费报告.收费项目代码',
            '收费报告.收费日期', '收费报告.项目数量',
            '收费报告.项目费用',
        ],
        'parameter_schema': {
            'target_match_values': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1},
            'related_match_values': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1},
            'target_item_codes': {'type': 'array', 'items': {'type': 'string'}},
            'related_item_codes': {'type': 'array', 'items': {'type': 'string'}},
        },
        'required_parameters': ['target_match_values', 'related_match_values'],
        'supported_examples': ['Emergency monitoring and consultation fees occur on the same day.'],
        'runtime': {
            'mode': 'charge_same_day_relation', 'source_path': '收费报告',
            'field_path': '收费项目名称',
            'date_field': '收费日期', 'quantity_field': '项目数量',
            'amount_field': '项目费用', 'match_strategy': 'base_with_qualifiers',
        },
    },
    'charge_frequency_limit': {
        'capability_id': 'charge_frequency_limit',
        'description': 'Check that the quantity of a charge item stays within a rolling-day limit.',
        'roles': ['constraint'],
        'data_source': 'Charge Records',
        'field': 'Charge Item, Date, and Quantity',
        'field_key': 'charge_frequency_window',
        'function': 'charge_frequency_limit',
        'allowed_evidence_paths': [
            '收费报告.收费项目名称', '收费报告.收费项目代码',
            '收费报告.收费日期', '收费报告.项目数量',
        ],
        'parameter_schema': {
            'match_values': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1},
            'window_days': {'type': 'number'}, 'max_quantity': {'type': 'number'},
            'item_codes': {'type': 'array', 'items': {'type': 'string'}},
        },
        'required_parameters': ['match_values', 'window_days', 'max_quantity'],
        'supported_examples': ['A test may be paid at most once in any 7-day period.'],
        'runtime': {
            'mode': 'charge_frequency_limit', 'source_path': '收费报告',
            'field_path': '收费项目名称', 'date_field': '收费日期',
            'quantity_field': '项目数量',
            'amount_field': '项目费用', 'match_strategy': 'normalized_exact',
        },
    },
    'charge_surcharge_limit': {
        'capability_id': 'charge_surcharge_limit',
        'description': 'Check the amount of a separately billed method surcharge item.',
        'roles': ['constraint'],
        'data_source': 'Charge Records',
        'field': 'Surcharge Item and Amount',
        'field_key': 'charge_surcharge_amount',
        'function': 'charge_surcharge_limit',
        # Each binding is a compliance predicate (the matching surcharge stays
        # within its own limit). Parallel predicates therefore all have to
        # hold; OR would let one compliant/absent method hide another method's
        # excessive charge.
        'parallel_compliance_logic': 'and',
        'allowed_evidence_paths': [
            '收费报告.收费项目名称', '收费报告.收费项目代码',
            '收费报告.项目单价', '收费报告.项目数量',
            '收费报告.项目费用', '收费报告.收费日期',
        ],
        'parameter_schema': {
            'base_match_values': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1},
            'method_match_values': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1},
            'item_codes': {'type': 'array', 'items': {'type': 'string'}},
            'operator': {'type': 'string', 'enum': COMPARISON_OPERATORS},
            'threshold': {'type': 'number'},
        },
        'required_parameters': ['base_match_values', 'method_match_values', 'operator', 'threshold'],
        'supported_examples': ['A chromatography-method surcharge may not exceed 15 yuan.'],
        'runtime': {
            'mode': 'charge_surcharge_limit', 'source_path': '收费报告',
            'field_path': '收费项目名称',
            'unit_price_field': '项目单价', 'quantity_field': '项目数量',
            'amount_field': '项目费用', 'date_field': '收费日期',
            'match_strategy': 'base_and_method',
        },
    },
    'numeric_comparison': {
        'capability_id': 'numeric_comparison',
        'description': 'Compare a charge amount with a policy-defined numeric threshold.',
        'roles': ['constraint'],
        'data_source': 'Charge Records',
        'field': 'Charge Amount',
        'field_key': 'charge_amount',
        'function': 'is_compare',
        'parameter_schema': {
            'operator': {'type': 'string', 'enum': COMPARISON_OPERATORS},
            'threshold': {'type': 'number'},
        },
        'required_parameters': ['operator', 'threshold'],
        'supported_examples': ['The charge amount is greater than 100.'],
        'runtime': {
            'mode': 'numeric_comparison',
            'source_path': '收费报告',
            'field_path': '金额',
        },
    },
    'statistical_calculation': {
        'capability_id': 'statistical_calculation',
        'description': 'Calculate a statistic over charge amounts and compare the result.',
        'roles': ['constraint'],
        'data_source': 'Charge Records',
        'field': 'Charge Amount',
        'field_key': 'charge_amount',
        'function': 'calc_numeric_stats',
        'parameter_schema': {
            'method': {
                'type': 'string',
                'enum': ['sum', 'count', 'avg', 'max', 'min', 'distinct_count'],
            },
            'operator': {'type': 'string', 'enum': COMPARISON_OPERATORS},
            'threshold': {'type': 'number'},
        },
        'required_parameters': ['method', 'operator', 'threshold'],
        'supported_examples': ['The total charge amount exceeds 100.'],
        'runtime': {
            'mode': 'numeric_statistical_comparison',
            'source_path': '收费报告',
            'field_path': '金额',
        },
    },
    'temporal_interval_calculation': {
        'capability_id': 'temporal_interval_calculation',
        'description': 'Calculate the span or adjacent gaps between charge dates and compare the result.',
        'roles': ['constraint'],
        'data_source': 'Charge Records',
        'field': 'Charge Date',
        'field_key': 'charge_date',
        'function': 'calc_date_interval_stats',
        'parameter_schema': {
            'method': {
                'type': 'string',
                'enum': ['span_days', 'min_gap', 'max_gap'],
            },
            'operator': {'type': 'string', 'enum': COMPARISON_OPERATORS},
            'threshold': {'type': 'number'},
        },
        'required_parameters': ['method', 'operator', 'threshold'],
        'supported_examples': [
            'The minimum interval between charges is less than 7 days.',
        ],
        'runtime': {
            'mode': 'temporal_interval_comparison',
            'source_path': '收费报告',
            'field_path': '收费日期',
        },
    },
    'list_membership': {
        'capability_id': 'list_membership',
        'description': 'Check whether a structured list contains an approved policy value.',
        'roles': ['constraint'],
        'data_source': 'Diagnosis Records',
        'field': 'Diagnosis Code',
        'field_key': 'diagnosis_code',
        'function': 'list_contains',
        'parameter_schema': {
            'expected_values': {
                'type': 'array', 'items': {'type': 'string'}, 'minItems': 1,
            },
        },
        'required_parameters': ['expected_values'],
        'supported_examples': ['The diagnosis-code list contains K21.'],
        'runtime': {
            'mode': 'list_membership',
            'source_path': '诊断',
            'field_path': 'ICD10编码',
        },
    },
    'clinical_text_semantic_assessment': {
        'capability_id': 'clinical_text_semantic_assessment',
        'description': 'Assess a policy condition using approved admission-record text.',
        'roles': ['constraint'],
        'data_source': 'Admission Record',
        'field': 'Clinical Narrative',
        'field_key': 'admission_clinical_text',
        'function': 'llm_bool',
        'parameter_schema': {
            'evidence_scope': {
                'type': 'string',
                'enum': ['clinical_narrative', 'treatment_history'],
            },
            'question': {'type': 'string', 'minLength': 10},
        },
        'required_parameters': ['evidence_scope', 'question'],
        'supported_examples': [
            'The patient has compensated liver disease.',
            'The patient is nucleoside-treatment-naive.',
        ],
        'runtime': {
            'mode': 'llm_bool',
            'context_paths': [
                '入院记录.现病史',
                '入院记录.既往史',
                '入院记录.文档内容',
                '入院记录.初步诊断',
                '入院记录.更正诊断',
                '首次病程记录.病例特点',
                '首次病程记录.诊断依据',
            ],
        },
        'materialization_variants': {
            'clinical_narrative': {
                'field': 'Clinical Narrative',
                'field_key': 'admission_clinical_text',
            },
            'treatment_history': {
                'field': 'Treatment History',
                'field_key': 'treatment_history',
            },
        },
    },
}


def get_capability(capability_id: str) -> dict[str, Any] | None:
    capability = CAPABILITY_CATALOG.get(capability_id)
    return deepcopy(capability) if capability else None


def public_capability(capability_id: str) -> dict[str, Any]:
    capability = CAPABILITY_CATALOG[capability_id]
    result = {
        key: deepcopy(value)
        for key, value in capability.items()
        if key not in {
            'runtime', 'field_key', 'object_kinds', 'materialization_variants',
        }
    }
    if 'allowed_evidence_paths' not in result:
        runtime = capability.get('runtime') or {}
        paths = runtime.get('context_paths')
        if paths is None:
            roots = runtime.get('source_paths') or [runtime.get('source_path')]
            field = runtime.get('field_path')
            paths = [f'{root}.{field}' for root in roots if root and field]
        result['allowed_evidence_paths'] = deepcopy(paths)
    return result


def public_catalog(capability_ids: list[str]) -> list[dict[str, Any]]:
    return [public_capability(item) for item in capability_ids]
