from copy import deepcopy

from django.test import SimpleTestCase

from cases.hainan import prepare_hainan_rule_context
from engine.rule_compat import SYNTAX_RULE, check_expense_links, effective_code
from engine.rule_diagnostics import RuleExecutionError
from engine.rule_locations import static_diagnostics
from engine.split_admission import _discharge_diagnosis
from rules.models import Rule
from tasks.test_full_audit import evaluate


def dual_name_code(first='药品通用名', second='药品名称', term='目标药'):
    return f'''def execute_rule(ctx):
     med_list = get_val(ctx, "用药信息", default=[])
     target_items_1 = filter_list(med_list, "{first}", "目标药", "contains")
     target_items_2 = filter_list(med_list, "{second}", "{term}", "contains")
     target_items = target_items_1 + target_items_2
     is_target = len(target_items) > 0
     if not is_target:
         return submit_result(is_applicable=False)
     gender = get_val(ctx, "患者信息.性别", "")
     return submit_result(True, gender == "女", "提示", {{"summary": {{
         "is_male": gender == "男", "is_female": gender == "女", "constraint": "限女性使用"
     }}}})'''


class Task61Tests(SimpleTestCase):
    def test_exact_duplicate_only_and_execution_at_line_52(self):
        first = dual_name_code()
        first += '\n ' * (51 - len(first.splitlines()))
        code = first + '\n ' + first.rstrip()
        self.assertEqual(static_diagnostics(code)[0]['line'], 52)
        rule = Rule(rule_id=SYNTAX_RULE, drug_name='硝呋太尔制霉素阴道软胶囊', rule_code=code)
        self.assertEqual(effective_code(rule), first.strip())
        self.assertEqual(evaluate(rule, {'用药信息': [{'药品名': '无关药物'}]}), ([], []))
        self.assertEqual(rule.rule_code, code)
        for attr, value in [('rule_id', 'other'), ('uses_feedback', True),
                            ('rule_code', code + ' # 另一个版本')]:
            other = deepcopy(rule)
            setattr(other, attr, value)
            self.assertEqual(effective_code(other), other.rule_code)

    def test_hospital_gap_uses_parser_in_nested_scope(self):
        rule = Rule(rule_id='R-1787301462822', type='其他类型', rule_code='''def execute_rule(ctx):
    def parse(t):
        try:
            return date_parser.parse(t)
        except Exception:
            return None
    def gap(times: List[str]):
        return (parse(times[1]) - parse(times[0])).days
    return submit_result(True, gap(get_val(ctx, '时间')) < 3, '间隔')
''')
        self.assertFalse(static_diagnostics(rule.rule_code))
        for end, count in [('2026-10-04 08:10:00', 1), ('2026-10-04 08:09:59', 0)]:
            results, errors = evaluate(rule, {'时间': ['2026-10-01 08:10:00', end]})
            self.assertFalse(errors)
            self.assertEqual(len(results), count)
        self.assertTrue(static_diagnostics(rule.rule_code, feedback=True))

    def test_explicit_either_name_in_both_orders_missing_and_partial_rows(self):
        for fields in [('药品名称', '药品通用名'), ('药品通用名', '药品名称')]:
            rule = Rule(rule_id='paired', rule_code=dual_name_code(*fields))
            for rows in [[{'药品名称': '其他'}], [{'药品通用名': '其他'}],
                         [{'药品通用名': 'xxx', '药品名': '其他'}, {'药品通用名': '不同'}]]:
                self.assertEqual(evaluate(rule, {'用药信息': rows}), ([], []))
            for rows in [[{'药品名': 'xxx'}], [{'药品名': '其他'}, {'药品名': 'xxx'}]]:
                self.assertTrue(evaluate(rule, {'用药信息': rows})[1])
            data = {'用药信息': [{'药品名': '目标药'}]}
            self.assertIn('性别', evaluate(rule, data)[1][0])
            self.assertFalse(evaluate(rule, data)[0])
            data['医保信息'] = [{'GDR_NM': '男'}]
            self.assertEqual(len(evaluate(rule, data)[0]), 1)
            data['医保信息'] = [{'性别': '女'}]
            self.assertEqual(evaluate(rule, data), ([], []))

    def test_generic_only_unrelated_target_and_feedback_remain_strict(self):
        data = {'用药信息': [{'药品名称': '其他'}]}
        for code in [dual_name_code(term='不同药'), dual_name_code().replace(
                'target_items_1 + target_items_2', 'target_items_1'),
                'def execute_rule(ctx):\n    return submit_result(bool(filter_list(get_val(ctx,"用药信息"),"药品通用名","目标药","contains")))']:
            self.assertIn('药品通用名', evaluate(Rule(rule_id='strict', rule_code=code), data)[1][0])
        rule = Rule(rule_id='override', rule_code=dual_name_code())
        rule.uses_feedback = True
        self.assertTrue(evaluate(rule, data)[1])

    def test_identical_source_fields_and_no_inferred_links(self):
        raw = {'用药信息': [{'药品名称': '商品名'}, {'药品通用名称': '通用名'}],
               '检查报告': [{'EXAM_ITM_NM': 'CT', 'EXAM_DT': '2026-11-11 09:30:00'}],
               '检验报告': [{'TEST_ITM_NM': '血检', 'TEST_CHD_ITM_NM': 'ALT', 'TEST_RSLT_VLU': 0,
                             'TEST_RSLT_VLU_UNT': 'U/L', 'NML_VLU_MAX': 40}],
               '医嘱': [{'ODR_NO': '009', 'ODR_ITM_NM': 'CT'}],
               '收费报告': [{'医嘱号': '009', 'FEE_CGY_NM': '检查费'}]}
        before = deepcopy(raw)
        ctx = prepare_hainan_rule_context(raw)
        self.assertEqual(raw, before)
        self.assertNotIn('药品通用名', ctx['用药信息'][0])
        self.assertEqual(ctx['用药信息'][1]['药品通用名'], '通用名')
        self.assertEqual(ctx['检查报告'][0]['检查时间'], '2026-11-11 09:30:00')
        self.assertEqual(ctx['检验报告'][0]['检测值'], 0)
        self.assertEqual(ctx['检验报告'][0]['单位'], 'U/L')
        self.assertEqual(ctx['医嘱'][0]['医嘱项目名称'], 'CT')
        check_expense_links(ctx)
        raw['收费报告'][0]['ORDER_NO'] = '9'
        with self.assertRaisesRegex(RuleExecutionError, '无精确匹配'):
            check_expense_links(prepare_hainan_rule_context(raw))

    def test_explicit_primary_discharge_only(self):
        name = '示例诊断'
        record = {'诊断': [{'诊断类型': '出院诊断', '主诊断标识': '1', '诊断名称': name, 'ICD10编码': 'A01'}]}
        self.assertEqual(_discharge_diagnosis(record, [], []), (name, 'A01', ''))
        self.assertIn('冲突', _discharge_diagnosis(record, [{'出院主要诊断编码': 'A02'}], [])[2])
        record['诊断'][0]['诊断类型'] = '入院诊断'
        self.assertIn('缺少', _discharge_diagnosis(record, [], [])[2])
