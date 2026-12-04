import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from rules import test_compiled_runtime as runtime_fixture
from engine.compiled_runtime import execute_compiled_plan
from engine.over_standard_v2 import execute_db_rules
from rules.services.agenta_service import AgentAService
from rules.services.binding_resolver import resolve_constraint_bindings
from rules.services.readable_renderer import compiled_plan_from_code, render_readable_python


class ChargeCompilationTests(unittest.TestCase):
    def compile(self, category, object_name, condition):
        irr = {
            'rule_category': category,
            'constraint_object': object_name,
            'constraint_condition': condition,
        }
        with patch.dict(os.environ, {'AGENTA_DISABLE_LLM_TEST': '1'}):
            result = AgentAService.build(condition, irr=irr)
        self.assertTrue(result.validation['valid'], result.validation['errors'])
        self.assertTrue(result.binding_validation['valid'], result.binding_validation['errors'])
        self.assertTrue(result.generated_code)
        return result, compiled_plan_from_code(result.generated_code)

    def test_same_day_charge_relation_compiles_and_executes(self):
        result, plan = self.compile(
            'Duplicate Charge', '急诊监护费',
            '急诊监护费单日不得与急诊诊查费同时收费',
        )
        self.assertEqual(plan['constraints'][0]['runtime']['mode'], 'charge_same_day_relation')
        violation = {'收费报告': [
            {'收费项目名称': '急诊监护费(CCU、ICU)', '收费日期': '2026-01-02 08:00:00'},
            {'收费项目名称': '急诊诊查费', '收费日期': '2026-01-02 11:00:00'},
        ]}
        compliant = {'收费报告': [
            {'收费项目名称': '急诊监护费', '收费日期': '2026-01-02 08:00:00'},
            {'收费项目名称': '急诊诊查费', '收费日期': '2026-01-03 08:00:00'},
        ]}
        self.assertEqual(execute_compiled_plan(violation, plan)['review_status'], 'violation')
        self.assertEqual(execute_compiled_plan(compliant, plan)['review_status'], 'compliant')
        self.assertIn('charge_same_day', result.tool_schema)

    def test_english_same_day_as_relation_compiles(self):
        _, plan = self.compile(
            'Duplicate Charge', 'Emergency Monitoring Fee',
            'Emergency Monitoring Fee may not be charged on the same day as the General Ward Bed Fee.',
        )
        runtime = plan['constraints'][0]['runtime']
        self.assertEqual(runtime['mode'], 'charge_same_day_relation')
        self.assertIn('Emergency Monitoring Fee', runtime['target_match_values'])
        self.assertIn('General Ward Bed Fee', runtime['related_match_values'])

    def test_imported_emergency_monitoring_rule_without_explicit_day_compiles(self):
        _, plan = self.compile(
            '重复收费', '急诊监护费',
            '不得与普通病房床位费同时收费',
        )
        runtime = plan['constraints'][0]['runtime']
        self.assertEqual(runtime['mode'], 'charge_same_day_relation')
        self.assertIn('急诊监护费', runtime['target_match_values'])
        self.assertIn('普通病房床位费', runtime['related_match_values'])

    def test_rolling_frequency_limit_compiles_and_executes(self):
        _, plan = self.compile(
            'Excessive Frequency Billing', '糖化血红蛋白测定',
            '在设定的周期内超出限定支付数量，周期为7天，限制次数为1',
        )
        self.assertEqual(plan['constraints'][0]['runtime']['mode'], 'charge_frequency_limit')
        violation = {'收费报告': [
            {'收费项目名称': '糖化血红蛋白测定', '收费日期': '2026-01-01', '项目数量': '1'},
            {'收费项目名称': '糖化血红蛋白测定', '收费日期': '2026-01-07', '项目数量': '1'},
        ]}
        compliant = {'收费报告': [
            {'收费项目名称': '糖化血红蛋白测定', '收费日期': '2026-01-01', '项目数量': '1'},
            {'收费项目名称': '糖化血红蛋白测定', '收费日期': '2026-01-08', '项目数量': '1'},
        ]}
        self.assertEqual(execute_compiled_plan(violation, plan)['review_status'], 'violation')
        self.assertEqual(execute_compiled_plan(compliant, plan)['review_status'], 'compliant')
        missing_date = {'收费报告': [
            {'收费项目名称': '糖化血红蛋白测定', '收费日期': '', '项目数量': '1'},
        ]}
        self.assertEqual(execute_compiled_plan(missing_date, plan)['review_status'], 'needs_review')

    def test_separate_surcharge_records_compile_and_compare_unit_price(self):
        _, plan = self.compile(
            'Over-standard Charge', '糖化血红蛋白测定',
            '免疫学方法加收10元，色谱法加收15元',
        )
        modes = [item['runtime']['mode'] for item in plan['constraints']]
        self.assertEqual(modes, ['charge_surcharge_limit', 'charge_surcharge_limit'])
        compliant = {'收费报告': [
            {'收费项目名称': '糖化血红蛋白测定', '项目费用': '40', '项目数量': '1'},
            {'收费项目名称': '糖化血红蛋白测定(色谱法加收)', '项目单价': '15', '项目数量': '2', '项目费用': '30'},
        ]}
        violation = {'收费报告': [
            {'收费项目名称': '糖化血红蛋白测定', '项目费用': '40', '项目数量': '1'},
            {'收费项目名称': '糖化血红蛋白测定(色谱法加收)', '项目单价': '16', '项目数量': '1', '项目费用': '16'},
        ]}
        self.assertEqual(execute_compiled_plan(compliant, plan)['review_status'], 'compliant')
        result = execute_compiled_plan(violation, plan)
        self.assertEqual(result['review_status'], 'violation')
        self.assertIn('exceeds the policy limit by 1', result['failure_message'])
        self.assertTrue(any('项目单价' in item['field_path'] for item in result['evidence']['highlights']))

    def test_real_charge_record_shape_uses_separate_surcharge_fee(self):
        case_path = Path(__file__).resolve().parent.parent / 'mock_patient_data' / 'ZY00002315.json'
        patient = json.loads(case_path.read_text(encoding='utf-8'))

        _, surcharge_plan = self.compile(
            'Over-standard Charge', '糖化血红蛋白测定',
            '免疫学方法加收10元，色谱法加收15元',
        )
        surcharge_result = execute_compiled_plan(patient, surcharge_plan)
        self.assertEqual(surcharge_result['review_status'], 'violation')
        self.assertTrue(any(
            item.get('highlighted_text') == '15.00' and '项目费用' in item.get('field_path', '')
            for item in surcharge_result['evidence']['highlights']
        ))

        _, frequency_plan = self.compile(
            'Excessive Frequency Billing', '糖化血红蛋白测定',
            '在设定的周期内超出限定支付数量，周期为15天，限制次数为1',
        )
        frequency_result = execute_compiled_plan(patient, frequency_plan)
        self.assertEqual(frequency_result['review_status'], 'violation')
        self.assertTrue(any(
            '收费日期' in item.get('field_path', '')
            for item in frequency_result['evidence']['highlights']
        ))

    def test_split_frequency_atoms_share_policy_derived_binding(self):
        irr = {
            'rule_category': 'Excessive Frequency Billing',
            'constraint_object': '糖化血红蛋白测定',
            'constraint_condition': '在设定的周期内超出限定支付数量，周期为7天，限制次数为1',
        }
        atoms = [
            {'id': 'A1', 'normalized_constraint': 'The billing period is 7 days.', 'source_span': irr['constraint_condition']},
            {'id': 'A2', 'normalized_constraint': 'The maximum quantity is 1.', 'source_span': irr['constraint_condition']},
        ]
        bindings = resolve_constraint_bindings(atoms, irr)
        self.assertEqual([item['status'] for item in bindings], ['bound', 'bound'])
        self.assertEqual(
            [item['capability_id'] for item in bindings],
            ['charge_frequency_limit', 'charge_frequency_limit'],
        )
        self.assertTrue(all(item['runtime']['window_days'] == 7 for item in bindings))
        self.assertTrue(all(item['runtime']['max_quantity'] == 1 for item in bindings))

    def test_duplicate_frequency_atoms_are_collapsed_before_codegen(self):
        condition = '糖化血红蛋白测定在15天内最多收费1次'
        duplicate_decomposition = {
            'atomic_constraints': [
                {'id': 'A1', 'normalized_constraint': 'The assay is performed within a 15-day period.', 'source_span': condition},
                {'id': 'A2', 'normalized_constraint': 'The assay is performed more than once in the 15-day period.', 'source_span': condition},
            ],
            'logic_tree': {'and': ['A1', 'A2']},
        }
        irr = {
            'rule_category': 'Excessive Frequency Billing',
            'constraint_object': '糖化血红蛋白测定',
            'constraint_condition': condition,
        }
        with (
            patch.dict(os.environ, {'AGENTA_DISABLE_LLM_TEST': '1'}),
            patch('rules.services.agenta_service.fallback_decomposition', return_value=duplicate_decomposition),
        ):
            result = AgentAService.build(condition, irr=irr)
        plan = compiled_plan_from_code(result.generated_code)
        self.assertEqual(len(result.atomic_constraints), 1)
        self.assertEqual(len(plan['constraints']), 1)
        self.assertEqual(plan['logic'], 'A1')
        self.assertIn('must not exceed 1', result.atomic_constraints[0]['normalized_constraint'])
        self.assertEqual(plan['constraints'][0]['runtime']['window_days'], 15)
        preview = render_readable_python(plan)
        self.assertEqual(preview.count("atomic_id='A1'"), 1)
        self.assertNotIn("atomic_id='A2'", preview)

    def test_charge_bindings_do_not_assume_a_local_charge_code(self):
        _, frequency_plan = self.compile(
            'Excessive Frequency Billing', '糖化血红蛋白测定',
            '糖化血红蛋白测定在15天内最多收费1次。',
        )
        _, surcharge_plan = self.compile(
            'Over-standard Charge', '糖化血红蛋白测定',
            '免疫学方法加收10元，色谱法加收15元。',
        )

        for plan in (frequency_plan, surcharge_plan):
            for constraint in plan['constraints']:
                runtime = constraint['runtime']
                self.assertNotIn('code_field', runtime)
                self.assertNotIn('收费项目代码', [
                    source['field'] for source in constraint['evidence_sources']
                ])

    def test_r4_frequency_uses_only_exact_base_items(self):
        compiled, plan = self.compile(
            'Excessive Frequency Billing', '糖化血红蛋白测定',
            '糖化血红蛋白测定在15天内最多收费1次',
        )
        base = lambda date, quantity='1': {
            '收费项目名称': '糖化血红蛋白测定',
            '收费日期': date, '项目数量': quantity,
        }
        surcharge = {
            '收费项目名称': '糖化血红蛋白测定（免疫化学法加收）',
            '收费日期': '2026-10-12', '项目数量': '1',
        }
        cases = [
            ({'收费报告': [base('2026-10-12'), base('2026-10-15')]}, 'violation'),
            ({'收费报告': [base('2026-10-12'), surcharge]}, 'compliant'),
            ({'收费报告': [base('2026-10-12'), base('2026-10-28')]}, 'compliant'),
            ({'收费报告': [base('2026-10-12', '2')]}, 'violation'),
            ({'收费报告': [base('', '1')]}, 'needs_review'),
            ({'收费报告': [base('2026-10-12', '')]}, 'needs_review'),
        ]
        for patient, expected in cases:
            with self.subTest(expected=expected, patient=patient):
                self.assertEqual(execute_compiled_plan(patient, plan)['review_status'], expected)
        frequency_execution = execute_compiled_plan(cases[0][0], plan)
        frequency_metrics = frequency_execution['evidence']['atomic_results']['A1']['metrics']
        self.assertEqual(frequency_metrics['kind'], 'frequency_limit')
        self.assertEqual(frequency_metrics['actual_quantity'], 2)
        self.assertEqual(frequency_metrics['allowed_quantity'], 1)
        self.assertEqual(frequency_metrics['window_days'], 15)
        rule = SimpleNamespace(
            rule_code=compiled.generated_code,
            rule_id='r4-regression',
            drug_name='糖化血红蛋白测定',
            type='超频次收费',
            description=compiled.rule_text,
        )
        executor_results = execute_db_rules(cases[0][0], '超频次收费', [rule])
        self.assertEqual(len(executor_results), 1)
        self.assertTrue(executor_results[0]['violation'])

    def test_r5_surcharge_applicability_amounts_and_multiple_records(self):
        _, plan = self.compile(
            'Over-standard Charge', '糖化血红蛋白测定',
            '免疫学方法加收10元，色谱法加收15元',
        )
        base = {'收费项目名称': '糖化血红蛋白测定', '项目数量': '1'}
        def surcharge(method, price, quantity='1', total=None, item='糖化血红蛋白测定'):
            row = {
                '收费项目名称': f'{item}（{method}加收）',
                '项目单价': price, '项目数量': quantity,
            }
            if total is not None:
                row['项目费用'] = total
            return row
        cases = [
            ([base, surcharge('免疫化学法', '10')], 'compliant'),
            ([base, surcharge('免疫化学法', '15')], 'violation'),
            ([base, surcharge('色谱法', '15')], 'compliant'),
            ([base, surcharge('色谱法', '20')], 'violation'),
            ([base, surcharge('免疫化学法', '10'), surcharge('色谱法', '20')], 'violation'),
            ([base, surcharge('免疫化学法', '')], 'needs_review'),
            ([base, surcharge('免疫化学法', '30', quantity='2', total='60')], 'violation'),
            ([base, surcharge('免疫化学法', '10', quantity='2', total='20')], 'compliant'),
            ([base, surcharge('免疫化学法', '20', item='其他检验项目')], 'compliant'),
            ([
                base,
                surcharge('免疫化学法', '15', quantity='1', total='15'),
                surcharge('免疫化学法', '15', quantity='-1', total='-15'),
            ], 'compliant'),
        ]
        for rows, expected in cases:
            with self.subTest(expected=expected, rows=rows):
                self.assertEqual(execute_compiled_plan({'收费报告': rows}, plan)['review_status'], expected)
        self.assertEqual(execute_compiled_plan({}, plan)['review_status'], 'needs_review')

    def test_r6_general_ward_same_day_relation_and_tri_state(self):
        result, plan = self.compile(
            'Duplicate Charge', '急诊监护费',
            '同一自然日内，急诊监护费与普通病房床位费不得同时收费',
        )
        self.assertEqual(result.logic_tree, {'not': ['A1']})
        self.assertIn('General Ward Bed Fee', result.atomic_constraints[0]['normalized_constraint'])
        runtime = plan['constraints'][0]['runtime']
        self.assertIn('普通病房床位费', runtime['related_match_values'])
        target = {'收费项目名称': '急诊监护费(CCU、ICU)', '收费日期': '2026-10-12 08:00:00', '项目数量': '1'}
        related = {'收费项目名称': '普通病房床位费(三人)', '收费日期': '2026-10-12 18:00:00', '项目数量': '1'}
        different = {**related, '收费日期': '2026-10-13 00:01:00'}
        missing = {**related, '收费日期': ''}
        reversed_related = {**related, '项目数量': '-1', '项目费用': '-10'}
        cases = [
            ([target, related], 'violation'),
            ([target], 'compliant'),
            ([target, different], 'compliant'),
            ([related], 'not_applicable'),
            ([target, missing], 'needs_review'),
            ([target, related, reversed_related], 'compliant'),
        ]
        for rows, expected in cases:
            with self.subTest(expected=expected):
                execution = execute_compiled_plan({'收费报告': rows}, plan)
                self.assertEqual(execution['review_status'], expected)
                if expected == 'not_applicable':
                    self.assertFalse(execution['is_applicable'])
                    self.assertFalse(execution['is_compliant'])

    def test_parallel_compliance_limits_reconcile_model_or_to_and(self):
        condition = '免疫学方法加收10元，色谱法加收15元'
        wrong_model_decomposition = {
            'atomic_constraints': [
                {
                    'id': 'A1',
                    'normalized_constraint': 'The immunological-method surcharge does not exceed 10 yuan.',
                    'source_span': condition,
                },
                {
                    'id': 'A2',
                    'normalized_constraint': 'The chromatography-method surcharge does not exceed 15 yuan.',
                    'source_span': condition,
                },
            ],
            'logic_tree': {'or': ['A1', 'A2']},
        }
        irr = {
            'rule_category': 'Over-standard Charge',
            'constraint_object': '糖化血红蛋白测定',
            'constraint_condition': condition,
        }
        with (
            patch.dict(os.environ, {'AGENTA_DISABLE_LLM_TEST': '1'}),
            patch(
                'rules.services.agenta_service.fallback_decomposition',
                return_value=wrong_model_decomposition,
            ),
        ):
            result = AgentAService.build(condition, irr=irr)

        self.assertEqual(result.logic_tree, {'and': ['A1', 'A2']})
        self.assertEqual(result.logical_expression, 'A1 AND A2')
        logic_fixes = [
            item for item in result.rule_snapshot['logic_corrections']
            if item.get('from') == 'or'
        ]
        self.assertTrue(
            result.rule_snapshot['runtime_mode'] == 'semantic_completeness_fallback'
            or any(item.get('to') == 'and' for item in logic_fixes)
        )
        plan = compiled_plan_from_code(result.generated_code)
        self.assertEqual(plan['logic'], {'and': ['A1', 'A2']})

        one_method_exceeds = {'收费报告': [
            {'收费项目名称': '糖化血红蛋白测定', '项目数量': '1'},
            {'收费项目名称': '糖化血红蛋白测定（免疫化学法加收）', '项目单价': '10', '项目数量': '1', '项目费用': '10'},
            {'收费项目名称': '糖化血红蛋白测定（色谱法加收）', '项目单价': '16', '项目数量': '1', '项目费用': '16'},
        ]}
        execution = execute_compiled_plan(one_method_exceeds, plan)
        self.assertEqual(execution['review_status'], 'violation')
        self.assertEqual(execution['evidence']['evaluated_atomic_ids'], ['A1', 'A2'])


if __name__ == '__main__':
    unittest.main()
