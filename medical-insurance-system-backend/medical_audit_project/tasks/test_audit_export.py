from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from openpyxl import load_workbook
from rest_framework.test import APIClient

from accounts.auth import build_access_token
from accounts.models import AccountProfile
from cases.hainan import hainan_case_cache_key
from cases.models import Case
from engine.rule_compat import SYNTAX_RULE
from rules.models import MedicalCode, Rule
from tasks.audit_export import XLSX
from tasks.models import Task, TaskRule
from tasks.test_full_audit import imported


class AuditWorkbookTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username='task-export')
        AccountProfile.objects.create(user=user, role=AccountProfile.Role.NORMAL)
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {build_access_token(user)}')
        self.task = Task.objects.create(
            name='=1+2', hospitalization_ids=['0001', '0002', '0003'], selected_schemas=['超限定用药', '其他类型'],
            data_source=Task.DataSource.HAINAN_EMR, status=Task.Status.COMPLETED,
        )
        self.url = f'/api/tasks/{self.task.pk}/rule-issues/export/'

    def workbook(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIn('attachment', response['Content-Disposition'])
        self.assertEqual(response['Content-Type'], XLSX)
        book = load_workbook(BytesIO(b''.join(response.streaming_content)))
        for sheet in book:
            self.assertTrue(sheet.freeze_panes)
            self.assertFalse(any(cell.data_type in ('f', 'e') for row in sheet for cell in row))
        return book

    @staticmethod
    def records(sheet):
        header, *rows = sheet.values
        return [dict(zip(header, row)) for row in rows]

    def test_requires_login_and_finished_task(self):
        self.assertIn(APIClient().get(self.url).status_code, (401, 403))
        self.task.status = 'running'
        self.task.save()
        self.assertEqual(self.client.get(self.url).status_code, 409)

    @patch('cases.hainan.get_hainan_emr_record', side_effect=AssertionError('must only read cache'))
    @patch('engine.over_standard_v2.execute_db_rules', side_effect=AssertionError('no rule execution'))
    def test_old_task_current_checks_and_saved_code(self, *mocks):
        code = 'def execute_rule(ctx):\n' + '\n' * 50 + '    return submit_result（False)'
        self.task.rules.add(Rule.objects.create(rule_id=SYNTAX_RULE, rule_code=code,
                                                drug_name='硝呋太尔制霉素阴道软胶囊'))
        empty = imported(7)
        empty.save()
        self.task.rules.add(empty)
        rule = Rule.objects.create(rule_id='feedback', type='其他', drug_name='#REF!')
        TaskRule.objects.create(task=self.task, rule=rule, feedback_code=(
            'def execute_rule(ctx):\n    return "中文" + unknown(ctx)'))
        self.task.rules.add(Rule.objects.create(rule_id='ignored', type='重复收费'))
        self.task.rules.add(Rule.objects.create(rule_id='deleted', is_deleted=True))
        self.task.rule_issues = [
            {'rule_id': SYNTAX_RULE, 'reason': '执行代码第 52 行语法错误', 'hospitalization_ids': ['0001', '0002']},
            {'rule_id': 'feedback', 'reason': '未定义', 'hospitalization_ids': ['0002'],
             'diagnostic': {'line': 9, 'snippet': '=2+3', 'error_type': 'NameError', 'basis': '执行时记录'}},
        ]
        self.task.save()
        book = self.workbook()
        self.assertEqual(book.sheetnames, ['核查汇总', '报错明细', '规则代码核查', '病例字段核查',
                                          '错误规则完整代码', '代码逐行查看'])
        complete = self.records(book['错误规则完整代码'])
        old = next(row for row in complete if row['规则编号'] == SYNTAX_RULE and row['出错行号'] == '52')
        self.assertEqual(old['完整代码'], code)
        self.assertIn('仅供参考', old['版本依据'])
        self.assertEqual(old['代码索引'], self.records(book['报错明细'])[0]['代码索引'])
        self.assertTrue(any(row['规则编号'] == SYNTAX_RULE and 'submit_result(False)' in row['完整代码']
                            for row in complete))
        self.assertNotIn('ignored', str(complete))
        summary = {key: result for key, result, _ in book['核查汇总'].values}
        self.assertEqual(summary['已记录报错次数'], 3)
        self.assertEqual(summary['核查规则数'], 3)
        self.assertEqual(summary['需处理规则数'], 1)
        self.assertEqual(summary['运行时修复'], 2)
        self.assertEqual(summary['检查项目'], '无法核查')
        errors = self.records(book['报错明细'])
        self.assertEqual([r['住院号'] for r in errors], ['0001', '0002', '0002'])
        self.assertEqual(errors[0]['任务名称'], '=1+2')
        self.assertEqual(errors[0]['出错行号'], 52)
        self.assertIn('submit_result（', errors[0]['出错代码'])
        self.assertIn('仅供参考', errors[0]['定位依据'])
        self.assertEqual(errors[2]['出错代码'], '=2+3')
        self.assertEqual(errors[2]['出错行号'], 9)
        rows = self.records(book['规则代码核查'])
        current = {r['规则编号']: r for r in rows if r['核查对象'] == '当前执行代码'}
        self.assertEqual(current['imp_8_7']['检查结果'], '静态检查通过')
        self.assertEqual(current[SYNTAX_RULE]['运行时修复'], '是')
        self.assertEqual(current['feedback']['代码来源'], '任务反馈')
        self.assertEqual(current['feedback']['出错行号'], 2)
        self.assertEqual(current['feedback']['函数名'], 'execute_rule')
        self.assertEqual(current['feedback']['出错列号'], len('    return "中文" + ') + 1)
        self.assertEqual(current['feedback']['规则名称'], '#REF!')
        self.assertIn('unknown', current['feedback']['具体错误'])
        self.assertEqual({r['错误类型'] for r in rows if r['核查对象'] == '兼容前保存代码'},
                         {'SyntaxError', '缺少执行代码'})
        self.assertEqual(Rule.objects.get(rule_id=SYNTAX_RULE).rule_code, code)
        empty.refresh_from_db()
        self.assertFalse(empty.rule_code)
        for mock in mocks:
            mock.assert_not_called()

    @patch('cases.hainan.get_hainan_emr_record', side_effect=AssertionError('live fetch'))
    def test_cases_valid_missing_invalid_and_unmatched(self, source):
        MedicalCode.objects.create(code='drug', name='药品通用名样例')
        record = {'检查报告': [{'EXAM_ITM_NM': 'X'}], '检验报告': [{'检验项目': 'xxx'}],
                  '医嘱': [{'医嘱号': '01'}], '收费报告': [{'ORDER_NO': '101', 'CHRG_DT': '2024-01-01',
                                               'CHRG_ITM_NM': '收费项目样例'}],
                  '用药信息': {'一组': [{'药品国家编码': 'drug', '药品名': '原始药名'}]}}
        Case.objects.create(pk=hainan_case_cache_key(self.task, '0001'), json_content=record)
        Case.objects.create(pk=hainan_case_cache_key(self.task, '0003'), json_content={'error': '原始错误'})
        book = self.workbook()
        source.assert_not_called()
        summary = {key: result for key, result, _ in book['核查汇总'].values}
        for field in ['检查项目', '医嘱.ORDER_NO', '用药信息.药品通用名', '其中含目录补名', '用药信息.药品名称',
                      '收费报告.收费日期', '收费报告.收费项目名称', '虚记费用关联或报告待核对', '缓存可读']:
            self.assertEqual(summary[field], 1, field)
        self.assertEqual(summary['检验项目'], 0)
        self.assertEqual(summary['无缓存或缓存异常'], 2)
        rows = self.records(book['病例字段核查'])
        self.assertEqual([r['缓存状态'] for r in rows], ['缓存可读', '无缓存', '缓存无效'])
        self.assertIn('无精确匹配', rows[0]['待核对原因'])
        self.assertEqual(rows[0]['检验项目'], '无')
        self.assertIsNone(rows[1]['检验项目'])
        self.assertNotIn('原始', str(rows))
        self.assertEqual(Case.objects.get(pk=hainan_case_cache_key(self.task, '0001')).json_content, record)

    @patch('tasks.audit_export.MAX_DATA_ROWS', 2)
    def test_legacy_partial_results_and_multi_sheet_limit(self):
        self.task.status = 'failed'
        self.task.data_source = Task.DataSource.LEGACY
        self.task.rule_issues = [{'rule_id': 'old', 'reason': '旧报错', 'hospitalization_ids': ['A', 'B', 'C']}]
        self.task.save()
        book = self.workbook()
        self.assertEqual(self.records(book['报错明细 2'])[0]['住院号'], 'C')
        self.assertIn('不适用', self.records(book['病例字段核查'])[0]['缓存状态'])
        self.assertEqual(self.records(book['报错明细'])[0]['定位依据'], '未记录代码位置')

    @patch('tasks.tasks.get_patient_data')
    def test_frozen_source_per_version_not_per_visit_or_error_line(self, get_case):
        from tasks.tasks import run_audit_task
        get_case.side_effect = [{'case': n} for n in (1, 2, 2)]
        self.task.data_source = Task.DataSource.LEGACY
        self.task.save()
        code = ('# first line\ndef execute_rule(ctx):\n'
                '    if ctx["case"] == 1:\n        return 1 / 0\n    return 2 / 0\n# last line\n')
        rule = Rule.objects.create(rule_id='runtime', description='本次执行的描述', rule_code=code)
        self.task.rules.add(rule)
        run_audit_task.run(self.task.pk)
        self.task.refresh_from_db()
        self.assertEqual(len(self.task.rule_issues), 2)
        self.assertEqual(sum('code_snapshot' in r for r in self.task.rule_issues), 1)
        Rule.objects.filter(pk=rule.pk).update(rule_code='def execute_rule(ctx): return True', description='后来修改')
        preview = self.client.get(self.url.replace('export/', '')).data
        self.assertNotIn('code_snapshot', str(preview))
        self.assertNotIn('last line', str(preview))
        book = self.workbook()
        source, = self.records(book['错误规则完整代码'])
        self.assertEqual(source['完整代码'], code)
        self.assertEqual(source['规则描述'], '本次执行的描述')
        self.assertEqual(source['版本依据'], '执行时快照')
        self.assertEqual(source['出错行号'], '4、5')
        self.assertEqual({r['代码索引'] for r in self.records(book['报错明细'])}, {source['代码索引']})
        lines = self.records(book['代码逐行查看'])
        self.assertEqual([r['行号'] for r in lines if r['定位']], [4, 5])
        self.assertEqual(lines[3]['代码内容'], '        return 1 / 0')
        self.assertEqual(book['代码逐行查看']['G5'].fill.patternType, 'solid')

    @patch('tasks.tasks.get_patient_data', return_value={'ok': True})
    def test_feedback_syntax_snapshot_survives_clearing_feedback(self, _case):
        from tasks.tasks import run_audit_task
        self.task.data_source = Task.DataSource.LEGACY
        self.task.save()
        code = '# 反馈\ndef execute_rule(ctx):\n    return (\n# 末行'
        link = TaskRule.objects.create(task=self.task, feedback_code=code, rule=Rule.objects.create(
            rule_id='review', rule_code='def execute_rule(ctx): return True'))
        run_audit_task.run(self.task.pk)
        link.feedback_code = ''
        link.save()
        source, = self.records(self.workbook()['错误规则完整代码'])
        self.assertEqual(source['代码来源'], '任务反馈')
        self.assertEqual(source['完整代码'], code)
        self.assertEqual(source['出错行号'], '3')

    def test_long_source_and_indentation_can_be_reassembled_without_truncation(self):
        code = ('=not_a_formula\r\n' + ('    # retained indentation\r\n' * 510)
                + '# ' + '中🧪' * 23000 + '\n# end')
        self.task.rules.add(Rule.objects.create(rule_id='long', rule_code=code))
        book = self.workbook()
        rows = self.records(book['错误规则完整代码'])
        self.assertGreater(len(rows), 3)
        self.assertEqual(''.join(row['完整代码'] for row in rows), code)
        self.assertEqual([r['分段序号'] for r in rows], list(range(1, len(rows)+1)))
        self.assertTrue(all(r['总段数'] == len(rows) for r in rows))
        self.assertEqual(self.records(book['代码逐行查看'])[0]['代码内容'], '=not_a_formula')

    def test_legacy_version_changed_no_false_highlight_and_missing_code(self):
        code = 'api_key = "private-value"\ndef execute_rule(ctx):\n    return True'
        self.task.rules.add(Rule.objects.create(rule_id='legacy', rule_code=code))
        self.task.rule_issues = [
            {'rule_id': 'legacy', 'reason': '历史报错', 'hospitalization_ids': ['0001'],
             'diagnostic': {'line': 3, 'version': 'old-version'}},
            {'rule_id': 'unlinked', 'reason': '无法读取', 'hospitalization_ids': ['0003']},
        ]
        self.task.save()
        book = self.workbook()
        rows = self.records(book['错误规则完整代码'])
        self.assertIn('版本已变化', rows[0]['版本依据'])
        self.assertIn('敏感配置已隐藏', rows[0]['版本依据'])
        self.assertNotIn('private-value', str(rows))
        self.assertIn('无可用代码', rows[1]['版本依据'])
        self.assertFalse(any(row['定位'] for row in self.records(book['代码逐行查看'])))
