from io import BytesIO
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from docx import Document
from rest_framework.test import APIClient

from accounts.auth import build_access_token
from accounts.models import AccountProfile
from rules.models import Rule
from tasks.models import Task
from tasks.tasks import run_audit_task


class RuleIssueTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username='rule-report')
        AccountProfile.objects.create(user=user, role=AccountProfile.Role.NORMAL)
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {build_access_token(user)}')
        self.task = Task.objects.create(
            name='部分规则审核', hospitalization_ids=['A01', 'B02'],
            selected_schemas=['超限定用药', '超标准收费', '其他类型'],
        )
        self.url = f'/api/tasks/{self.task.id}/'
        reflection = patch('tasks.tasks.build_task_self_reflection', return_value='正常完成')
        self.reflection = reflection.start()
        self.addCleanup(reflection.stop)

    def test_case_issues_only_on_demand(self):
        self.rule('age', 'return True')
        self.task.rule_issues = [{'rule_id': 'age', 'reason': '缺少年龄', 'hospitalization_ids': ['A01']}]
        self.task.summary = '未完成 1 次规则审核。规则 age 缺少年龄'
        self.task.save()
        params = {'include_rules': 'false'}
        for row in (self.client.get(self.url, params).data,
                    self.client.get('/api/tasks/', params).data['results'][0]):
            self.assertNotIn('rule_issues', row)
            self.assertNotIn('rules', row)
            self.assertEqual(row['summary'], '未完成 1 次规则审核。')
        response = self.client.get(self.url + 'rule-issues/')
        self.assertEqual(response.data['rule_issues'], self.task.rule_issues)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIn(APIClient().get(self.url + 'rule-issues/').status_code, (401, 403))

    def rule(self, code, body, kind='超标准收费'):
        rule = Rule.objects.create(
            rule_id=code, drug_name='项目' + code, type=kind, description='说明',
            rule_code='def execute_rule(ctx):\n    ' + body if body else '',
        )
        self.task.rules.add(rule)
        return rule

    def run_task(self):
        run_audit_task.run(self.task.pk)
        self.task.refresh_from_db()

    @patch('tasks.tasks.get_patient_data')
    def test_mixed_rules_and_reports(self, get_case):
        get_case.side_effect = [{'基本信息': {}}, {'基本信息': {'年龄': 0}}]
        self.rule('first', 'return submit_result(True, False, "第一项")')
        self.rule('bad', 'return missing_helper(ctx)')
        self.rule('age', 'return submit_result(get_val(ctx, "基本信息.年龄") is not None)')
        self.rule('last', 'return submit_result(True, False, "最后一项")')
        self.rule('other', 'return submit_result(True, False, "其他类型")', '其他')
        self.run_task()
        self.assertEqual(self.task.status, 'completed')
        self.assertIn('部分完成', self.task.summary)
        self.assertEqual(self.task.results.count(), 6)
        self.assertEqual(self.task.results.filter(hospitalization_id='A01').count(), 3)
        self.assertIn('未完成 3 次', self.task.self_reflection)
        self.reflection.assert_not_called()
        issues = {row['rule_id']: row for row in self.task.rule_issues}
        self.assertEqual(issues['age']['hospitalization_ids'], ['A01'])
        self.assertIn('基本信息.年龄', issues['age']['reason'])
        self.assertIn('missing_helper', issues['bad']['reason'])
        self.assertEqual(issues['bad']['hospitalization_ids'], ['A01', 'B02'])
        report = self.client.get(self.url + 'download-report/')
        doc = Document(BytesIO(report.content))
        self.assertEqual(len(doc.tables[0].rows), 7)
        self.assertEqual(len(doc.tables[1].rows), 3)
        self.assertIn('基本信息.年龄', doc.tables[1].cell(2, 2).text)
        self.assertEqual(doc.tables[1].cell(2, 3).text, 'A01')
        txt = self.client.get(self.url + 'download-txt-report/').content.decode()
        self.assertIn('未完成规则', txt)
        self.assertIn('missing_helper', txt)
        data = json.loads(self.client.get(self.url + 'download-json-report/').content)
        self.assertEqual(len(data['违规明细']), 6)
        self.assertEqual(len(data['未完成规则']), 2)
        for ext in ('json', 'txt'):
            case = self.client.get(f'/api/results/download-{ext}-report/', {
                'task_id': self.task.pk, 'hospitalization_id': 'B02',
            }).content.decode()
            self.assertIn('missing_helper', case)
            self.assertNotIn('A01', case)
            self.assertNotIn('基本信息.年龄', case)

    @patch('cases.hainan.get_hainan_emr_record')
    def test_hainan_missing_section_does_not_block_other_rules(self, source):
        self.task.data_source = 'hainan_emr'
        self.task.save()
        source.side_effect = [{'诊断信息': [], '用药信息': []}, {'诊断信息': [], '收费报告': []}]
        self.rule('med', 'return submit_result(bool(get_val(ctx, "用药信息", [])))', '超限定用药')
        self.rule('charge', 'return submit_result(bool(get_val(ctx, "收费报告", [])))')
        self.rule('valid', 'return submit_result(True, False, "保留")', '其他类型')
        self.run_task()
        self.assertEqual(self.task.status, 'completed')
        self.assertEqual(self.task.results.count(), 2)
        self.assertEqual({r['rule_id']: r['hospitalization_ids'] for r in self.task.rule_issues},
                         {'med': ['B02'], 'charge': ['A01']})

    @patch('tasks.tasks.get_patient_data', return_value={'基本信息': {'性别': '男'}})
    def test_all_failed_then_recalculate(self, _case):
        self.rule('empty', '')
        self.rule('broken', 'return (')
        self.rule('missing', 'return ctx["诊断信息"]')
        self.rule('invalid', 'return None')
        self.rule('exception', 'raise ValueError("sensitive detail")')
        self.run_task()
        self.assertEqual(self.task.status, 'failed')
        self.assertFalse(self.task.results.exists())
        self.assertEqual(len(self.task.rule_issues), 5)
        txt = self.client.get(self.url + 'download-txt-report/').content.decode()
        for expected in ('缺少执行代码', '语法错误', '诊断信息', '无效的审核结果', 'ValueError'):
            self.assertIn(expected, txt)
        self.assertNotIn('sensitive detail', txt)
        self.assertNotIn('未发现违规情况', txt)
        self.task.rules.all().update(rule_code='def execute_rule(ctx):\n    return submit_result(False)')
        self.run_task()
        self.assertEqual(self.task.status, 'completed')
        self.assertEqual(self.task.rule_issues, [])
        self.assertEqual(json.loads(self.client.get(self.url + 'download-json-report/').content), [])
        doc = Document(BytesIO(self.client.get(self.url + 'download-report/').content))
        self.assertEqual(len(doc.tables), 1)

    @patch('tasks.tasks.get_patient_data', return_value={'诊断信息': [{'诊断名称': '示例'}]})
    def test_lookup_errors_and_normal_nonmatches(self, _case):
        self.rule('missing', 'return submit_result(bool(filter_list(get_val(ctx, "诊断信息"), "ICD编码", "X")))')
        self.rule('not_target', 'return submit_result(bool(filter_list(get_val(ctx, "诊断信息"), "诊断名称", "Y")))')
        self.rule('alternate', 'return submit_result(bool(get_val(ctx, "诊断") or get_val(ctx, "诊断信息")))')
        self.rule('not_read', 'return submit_result(False and bool(get_val(ctx, "不存在")))')
        self.run_task()
        self.assertEqual([i['rule_id'] for i in self.task.rule_issues], ['missing'])
        self.assertIn('诊断信息.ICD编码', self.task.rule_issues[0]['reason'])

    @patch('tasks.tasks.get_patient_data')
    def test_diagnostics_are_snapshots_and_group_by_line_in_all_exports(self, get_case):
        get_case.side_effect = [{'基本信息': {'分组': value}} for value in (1, 2)]
        self.rule('syntax', 'return (')
        missing = self.rule('helper', 'return missing_name(ctx)')
        self.rule('field', 'return submit_result(bool(get_val(ctx, "基本信息.年龄")))')
        self.rule('runtime', 'if ctx["基本信息"]["分组"] == 1:\n        return 1 / 0\n    return 1 / 0')
        self.rule('secret', 'raise ValueError("sensitive detail")')
        self.run_task()
        # Editing a rule after the run must not change the reported code.
        missing.rule_code = 'def execute_rule(ctx): return submit_result(False)'
        missing.save()
        rows = self.client.get(self.url + 'rule-issues/').data['rule_issues']
        diag = {r['rule_id']: r['diagnostic'] for r in rows}
        self.assertEqual(diag['syntax']['line'], 2)
        self.assertEqual(diag['syntax']['error_type'], 'SyntaxError')
        self.assertEqual(diag['helper']['line'], 2)
        self.assertEqual(diag['helper']['function'], 'execute_rule')
        self.assertIn('missing_name', diag['helper']['snippet'])
        self.assertEqual(diag['field']['line'], 2)
        self.assertEqual(diag['field']['error_type'], '字段缺失')
        self.assertEqual({r['diagnostic']['line'] for r in rows if r['rule_id'] == 'runtime'}, {3, 4})
        self.assertNotIn('sensitive detail', str(rows))
        export = self.client.get('/api/rules/export/', {'task_id': self.task.pk})
        self.assertNotIn(b'A01', export.content)
        current = next(row for row in export.json()['rules'] if row['ruleId'] == 'helper')
        self.assertFalse(current['code_diagnostics'])
        self.assertEqual(current['task_diagnostics'][0]['affected_count'], 2)
        self.assertIn('missing_name', current['task_diagnostics'][0]['snippet'])
        data = json.loads(self.client.get(self.url + 'download-json-report/').content)
        self.assertEqual([r['代码定位'] for r in data['未完成规则']], [r['diagnostic'] for r in rows])
        txt = self.client.get(self.url + 'download-txt-report/').content.decode()
        self.assertIn('第 3 行', txt)
        doc = Document(BytesIO(self.client.get(self.url + 'download-report/').content))
        self.assertTrue(any('return missing_name(ctx)' in r.cells[2].text for r in doc.tables[1].rows))

    def test_legacy_syntax_location_is_explicitly_marked_as_current_reference(self):
        self.rule('old', 'return (')
        self.task.rule_issues = [{'rule_id': 'old', 'name': '旧规则', 'type': '其他',
                                  'reason': '执行代码第 2 行语法错误。', 'hospitalization_ids': ['A01']}]
        self.task.save()
        detail = self.client.get(self.url + 'rule-issues/').data['rule_issues'][0]['diagnostic']
        self.assertIn('历史记录', detail['basis'])
        self.assertEqual(detail['line'], 2)
        self.assertIn('return (', detail['snippet'])
        self.task.refresh_from_db()
        self.assertNotIn('diagnostic', self.task.rule_issues[0])
