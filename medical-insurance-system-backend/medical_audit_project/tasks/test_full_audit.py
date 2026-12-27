from copy import deepcopy
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from cases.hainan import hainan_case_cache_key, prepare_hainan_rule_context
from cases.models import Case
from engine.imported_drugs import RESTRICTIONS
from engine.over_standard_v2 import execute_db_rules
from engine.rule_compat import EXPENSE_RULE, SYNTAX_RULE, effective_code
from engine.split_admission import split_fields
from rules.models import MedicalCode, Rule
from rules.serializers import RuleSerializer
from rules.services.feedback_code import validate_revision
from rules.services.rule_export import build_rule_export
from tasks.models import Task, TaskRule
from tasks.tasks import run_audit_task


def imported(n):
    key = f'imp_8_{n}'
    name, condition = RESTRICTIONS[key]
    return Rule(rule_id=key, drug_name=name, description=condition, type='超限定用药')


def evaluate(rule, data):
    issues = []
    results = execute_db_rules(prepare_hainan_rule_context(data), rule.type, [rule],
                               on_error=lambda _, reason: issues.append(reason))
    return results, issues


def lab(item, value, unit='U/L'):
    return {'检验项目': item, '检测值': value, '单位': unit}


def sample(n, **sections):
    return {'用药信息': [{'药品通用名': imported(n).drug_name}], **sections}


class FullAuditTests(TestCase):
    def test_each_original_import_and_non_target(self):
        for key, (drug, condition) in RESTRICTIONS.items():
            with self.subTest(key=key):
                rule = Rule(rule_id=key, drug_name=drug, description=condition)
                self.assertIn('def execute_rule(ctx)', effective_code(rule))
                self.assertEqual(evaluate(rule, {'用药信息': [{'药品通用名': '别的药品'}]}), ([], []))
                hits, issues = evaluate(rule, {'用药信息': [{'药品通用名': 'xxx'}]})
                self.assertFalse(hits)
                self.assertIn('药品名称', issues[0])
                self.assertEqual(rule.rule_code, '')
        rule = imported(15)
        rule.drug_name = rule.drug_name.replace('注射液', '注射\n液')
        self.assertTrue(effective_code(rule))
        rule.description += '其他限制'
        self.assertFalse(effective_code(rule))
        self.assertIn('缺少执行代码', evaluate(rule, {})[1][0])
        rule.rule_code = 'def execute_rule(ctx): return submit_result(False)'
        self.assertEqual(effective_code(rule), rule.rule_code)

    def test_transaminase_threshold_and_unknowns(self):
        for n in (7, 8, 9, 10, 12, 14):
            with self.subTest(n=n):
                rule = imported(n)
                rows = [lab('ALT', '120'), lab('AST', 100)]
                hits, issues = evaluate(rule, sample(n, 检验报告=rows))
                self.assertFalse(issues)
                self.assertEqual(len(hits), 1)
                self.assertIn('120', hits[0]['reason'])
                self.assertEqual(evaluate(rule, sample(n, 检验报告=[lab('谷草转氨酶', '120.1')])), ([], []))
                for tests in ([lab('AST', 120)], [lab('ALT', 999, 'mg/L')],
                              [lab('AST/ALT', 500)], [lab('AST', 'xxx')], []):
                    hits, issues = evaluate(rule, sample(n, 检验报告=tests))
                    self.assertFalse(hits)
                    self.assertIn('AST', issues[0])

    def test_other_restrictions(self):
        def case(n, name):
            return sample(n, 诊断信息=[{'诊断名称': name}])
        record = case(2, '十二指肠溃疡')
        self.assertIn('二线', evaluate(imported(2), record)[1][0])
        record['用药信息'][0]['开药信息'] = [{'给药目的': '二线用药'}]
        self.assertEqual(evaluate(imported(2), record), ([], []))
        self.assertEqual(len(evaluate(imported(2), case(2, '其他诊断'))[0]), 1)
        self.assertEqual(evaluate(imported(3), case(3, '胃食管反流病')), ([], []))
        self.assertIn('活动期', evaluate(imported(3), case(3, '十二指肠溃疡'))[1][0])
        self.assertEqual(evaluate(imported(3), {'用药信息': [{'药品名': '奥美拉唑碳酸氢钠干混悬剂(Ⅱ)'}]}), ([], []))
        for n in (5, 6):
            self.assertEqual(evaluate(imported(n), sample(n, 检查报告=[{'检查项目': '胃镜检查'}])), ([], []))
            self.assertTrue(evaluate(imported(n), sample(n, 检查报告=[{'检查项目': '其他检查'}]))[0])
        self.assertEqual(evaluate(imported(11), case(11, '肝功能异常')), ([], []))
        self.assertTrue(evaluate(imported(11), sample(11, 检验报告=[{'检验项目': '肝功能', '检验结果': '正常'}]))[0])
        self.assertEqual(evaluate(imported(13), sample(13, 检验报告=[{'检验项目': '血氨', '检测值': '30',
                                                               '正常值上限': '25'}])), ([], []))
        self.assertEqual(evaluate(imported(13), case(13, '肝性脑病')), ([], []))
        self.assertEqual(evaluate(imported(15), case(15, '肝功能衰竭')), ([], []))
        self.assertIn('口服制剂', evaluate(imported(15), case(15, '其他诊断'))[1][0])
        oral = case(15, '其他诊断')
        oral['用药信息'][0]['给药目的'] = '可以使用甘草酸口服制剂'
        self.assertTrue(evaluate(imported(15), oral)[0])

    def test_typed_helpers_constants_datetime_and_isolation(self):
        code = '''from datetime import timedelta
DAYS = 3
def helper(rows: List[Dict[str, Any]]) -> Optional[datetime]:
    return datetime.strptime(rows[0]["time"], "%Y-%m-%d") + timedelta(days=DAYS)
def execute_rule(ctx):
    return submit_result(True, helper([{"time": "2026-12-01"}]).day != 4, "typed")
'''
        rules = [Rule(rule_id='R-1787301462822', rule_code=code),
                 Rule(rule_id='R-1787301479698', rule_code='def execute_rule(ctx): return submit_result(True, datetime.datetime(2026, 1, 1).day != 1)'),
                 Rule(rule_id='third', rule_code='def execute_rule(ctx): return helper([])')]
        errors = []
        results = execute_db_rules({}, '超限定用药', rules, on_error=lambda r, msg: errors.append((r.rule_id, msg)))
        self.assertEqual([r['ruleId'] for r in results], [r.rule_id for r in rules[:2]])
        self.assertEqual(errors, [('third', '缺少函数或变量 helper。')])

    def test_only_the_known_syntax_failure_is_adapted(self):
        code = 'def execute_rule(ctx):\n' + '\n'*50 + '    return submit_result(True，False, "提示")'
        rule = Rule(rule_id=SYNTAX_RULE, drug_name='硝呋太尔制霉素阴道软胶囊', rule_code=code)
        self.assertTrue(evaluate(rule, {})[0])
        self.assertEqual(rule.rule_code, code)
        rule.uses_feedback = True
        self.assertIn('52', evaluate(rule, {})[1][0])
        rule.uses_feedback = False
        rule.rule_id = 'another'
        self.assertIn('52', evaluate(rule, {})[1][0])
        rule.rule_id = SYNTAX_RULE
        rule.rule_code = 'def execute_rule(ctx):\n    return ('
        self.assertIn('语法错误', evaluate(rule, {})[1][0])

    def test_catalog_is_exact_batched_and_does_not_invent_generics(self):
        MedicalCode.objects.create(code='001', name='通用名')
        MedicalCode.objects.create(code='002', name='该药品不在国家医保药品目录')
        data = {'用药信息': {'治疗用药': [
            {'药品国家编码': '001', '药品名': '商品', '药品通用名': 'xxx'},
            {'药品国家编码': '001', '药品通用名': '原始'},
            {'药品国家编码': '002', '药物名称': '商品'},
            {'药品国家编码': '01'}, {'DRG_CMN_NM': '原始字段'},
        ]}}
        raw = deepcopy(data)
        with patch.object(MedicalCode.objects, 'in_bulk', wraps=MedicalCode.objects.in_bulk) as lookup:
            context = prepare_hainan_rule_context(data)
            lookup.assert_called_once()
        execute_db_rules(context, '超限定用药', [])
        self.assertEqual(data, raw)
        self.assertEqual([r.get('药品通用名') for r in context['用药信息']], ['通用名', '原始', None, None, '原始字段'])
        self.assertEqual(context['用药信息'][0]['药品名称'], '商品')
        self.assertIn('来源', ''.join(context['用药信息'][0]))
        self.assertEqual(context['用药信息'][2]['药品名称'], '商品')

    def test_reports_and_order_linkage_preserve_source(self):
        data = {'医嘱': [{'医嘱号': '009'}], '检查报告': [{'检查项目': '检查A'}],
                '检验报告': [{'检验项目': '检验B'}], '收费报告': [{'ORDER_NO': '009'}]}
        saved = deepcopy(data)
        rule = Rule(rule_id=EXPENSE_RULE, type='其他类型', drug_name='虚记费用', rule_code='''def execute_rule(ctx):
    linked = get_val(ctx, "医嘱.ORDER_NO") == get_val(ctx, "收费报告.ORDER_NO")
    found = get_val(ctx, "检查项目.检查项目") == ["检查A"] and get_val(ctx, "检验项目.检验项目") == ["检验B"]
    return submit_result(linked and found, False, "路径可读")
''')
        self.assertTrue(evaluate(rule, data)[0])
        self.assertEqual(data, saved)
        data['收费报告'].append({'ORDER_NO': '109'})
        self.assertIn('部分', evaluate(rule, data)[1][0])
        data['收费报告'][0]['ORDER_NO'] = '9'
        self.assertIn('无精确匹配', evaluate(rule, data)[1][0])
        data['检验报告'][0]['检验项目'] = 'xxx'
        self.assertIn('检验报告.检验项目', evaluate(rule, data)[1][0])
        data['医嘱'][0]['ORDER_NO'] = '109'
        self.assertEqual(prepare_hainan_rule_context(data)['医嘱'][0]['ORDER_NO'], '109')

    def test_code_snapshot_feedback_and_read_only_preflight(self):
        rule = imported(7)
        rule.save()
        task = Task.objects.create(name='核验', data_source='hainan_emr', hospitalization_ids=['hidden-visit'],
                                   selected_schemas=['超限定用药'])
        task.rules.add(rule)
        Case.objects.create(pk=hainan_case_cache_key(task, 'hidden-visit'), json_content=sample(7))
        data = RuleSerializer(rule).data
        self.assertEqual(data['code_source'], 'runtime_compatibility')
        self.assertEqual(build_rule_export(Rule.objects.all())['summary']['enabled_without_code'], 0)
        buf = StringIO()
        call_command('check_audit_rules', task_id=task.pk, cases=True, stdout=buf)
        self.assertIn('运行时修复 1 条', buf.getvalue())
        self.assertNotIn('hidden-visit', buf.getvalue())
        rule.refresh_from_db()
        self.assertEqual(rule.rule_code, '')
        original = data['rule_code']
        feedback = original.replace(' > 120', ' > 115')
        validate_revision(feedback, original)
        TaskRule.objects.filter(task=task).update(feedback_code=feedback)
        with patch('cases.hainan.get_hainan_emr_record', return_value=sample(7, 检验报告=[lab('ALT', 120), lab('AST', 20)])), \
                patch('tasks.tasks.build_task_self_reflection', return_value=''):
            run_audit_task.run(task.pk)
        task.refresh_from_db()
        self.assertEqual(task.rule_issues, [])
        self.assertEqual(task.results.count(), 0)
        TaskRule.objects.filter(task=task).update(feedback_code='def execute_rule(ctx): return unknown(ctx)')
        with self.assertRaises(CommandError):
            call_command('check_audit_rules', task_id=task.pk, stdout=buf)
        self.assertIn('unknown', buf.getvalue())

    def test_formatting_does_not_override_real_diagnosis_conflicts(self):
        record = {'主要ICD10编码': {'name': '测 试诊断', 'code': 'Ａ01.1'},
                  '诊断信息': [{'主诊断标志': '是', '诊断类型名称': '出院诊断', '诊断名称': '测试诊断', 'ICD编码': 'A011'}]}
        self.assertFalse(split_fields(record, 'org', hainan=True)['_problem'])
        record['诊断信息'][0]['ICD编码'] = 'A01.2'
        self.assertIn('编码冲突', split_fields(record, 'org', hainan=True)['_problem'])

    def test_replay_500_synthetic_cases_with_17_rules(self):
        """Use original import metadata and synthetic equivalents of the four site-only rules."""
        task = Task.objects.create(name='回归', data_source='hainan_emr',
                                   hospitalization_ids=[f'test-{i}' for i in range(500)],
                                   selected_schemas=['超限定用药', '其他类型'])
        for key, (drug, condition) in RESTRICTIONS.items():
            task.rules.add(Rule.objects.create(rule_id=key, drug_name=drug, description=condition))
        task.rules.add(Rule.objects.create(
            rule_id=SYNTAX_RULE, drug_name='硝呋太尔制霉素阴道软胶囊',
            rule_code='def execute_rule(ctx):\n' + '\n'*50 + '    return submit_result(True，True)'))
        for key, code in (
            ('R-1787301462822', 'def execute_rule(ctx: Dict[str, List[Any]]): return submit_result(True)'),
            ('R-1787301479698', 'def execute_rule(ctx): return submit_result(datetime(2026,1,1).year == 2026)'),
            (EXPENSE_RULE, '''def execute_rule(ctx):
    return submit_result(True, get_val(ctx, "医嘱.ORDER_NO") == get_val(ctx, "收费报告.ORDER_NO")
                         and bool(get_val(ctx, "检查项目")) and bool(get_val(ctx, "检验项目")))'''),
        ):
            task.rules.add(Rule.objects.create(rule_id=key, drug_name=key, type='其他类型', rule_code=code))
        record = sample(7, 检验报告=[lab('AST', 121)], 检查报告=[{'检查项目': '检查'}],
                        医嘱=[{'医嘱号': '001'}], 收费报告=[{'ORDER_NO': '001'}])
        with patch('tasks.tasks.get_hainan_task_case', return_value=record) as get_case, \
                patch('tasks.tasks.build_task_self_reflection', return_value='完成'), \
                patch('engine.over_standard_v2.requests.post', side_effect=AssertionError('no external calls')):
            run_audit_task.run(task.pk)
        task.refresh_from_db()
        self.assertEqual(get_case.call_count, 500)
        self.assertEqual(task.status, Task.Status.COMPLETED)
        self.assertIn('500/500', task.summary)
        self.assertEqual(task.rule_issues, [])
        self.assertEqual(task.results.count(), 0)
        self.assertEqual(task.rules.count(), 17)

    def test_reject_enabled_non_entry_and_preserve_disabled_code(self):
        for code in ('x = 1', 'def execute_rule(ctx, item): return True', 'def execute_rule(): return False'):
            rule = Rule.objects.create(rule_id=str(len(code)), drug_name='项目', rule_code=code, status=False)
            serializer = RuleSerializer(rule, data={'enabled': True}, partial=True)
            self.assertFalse(serializer.is_valid())
            self.assertIn('rule_code', serializer.errors)
