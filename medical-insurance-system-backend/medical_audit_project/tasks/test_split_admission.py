from contextlib import closing
from datetime import date
from decimal import Decimal
from io import StringIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from pymysql.err import OperationalError, ProgrammingError
from rest_framework.test import APIClient

from accounts.auth import build_access_token
from accounts.models import AccountProfile
from engine.split_admission import HAINAN_BASIS, HAINAN_SPLIT_RULE_CODE, SPLIT_RULE_CODE, SPLIT_RULE_ID, SPLIT_TYPE
from tasks.serializers import TaskSerializer
from results.serializers import ResultSerializer
from rules.models import Rule
from rules.services.feedback_code import validate_revision
from sql_analysis.hainan_rules import HAINAN_SQL_RULES, READMISSION_RULE_NAME
from sql_analysis.services import render_query_sql

from .models import Task, TaskRule
from .tasks import run_audit_task


def visit(day, **changes):
    values = {
        'certno': 'testPatient', 'fixmedins_code': 'org',
        'adm_time': f'2026-11-{day:02} 08:00:00',
        'dscg_time': f'2026-11-{day:02} 18:00:00',
        'adm_way_code': '1', 'otp_wm_diag': '测试诊断',
        'otp_wm_diag_dise_code': 'A01.1', 'vali_flag': '0',
    }
    return {**values, **changes}


class SplitAdmissionTests(TestCase):
    def setUp(self):
        # Tests in this class only supply selected records. Lookups outside
        # the task are exercised separately by the history integration tests.
        history = patch('data_adapter.emr_db.iter_hainan_history', return_value=())
        self.read_history = history.start()
        self.addCleanup(history.stop)
        call_command('install_split_rule', stdout=StringIO())
        self.rule = Rule.objects.get(rule_id=SPLIT_RULE_ID)
        self.task = Task.objects.create(
            name='住院测试', mdc_org_cd='org', selected_schemas=[SPLIT_TYPE], hospitalization_ids=[],
        )
        self.task.rules.add(self.rule)
        for target in ['tasks.tasks.build_task_self_reflection', 'engine.split_admission.source_medical_cursor']:
            stub = patch(target)
            mock = stub.start()
            self.addCleanup(stub.stop)
            if target.endswith('cursor'):
                self.cursor = mock
            else:
                mock.return_value = '已完成'

    def run_cases(self, cases):
        self.task.hospitalization_ids = list(cases)
        self.task.save()
        with patch('tasks.tasks.get_patient_data', side_effect=lambda key, org: cases[key]):
            run_audit_task.run(self.task.pk)
        self.task.refresh_from_db()
        return [
            (row.previous_hospitalization_id, row.hospitalization_id)
            for row in self.task.results.order_by('id')
        ]

    def test_install_preserves_edits_and_status(self):
        self.rule.rule_code = 'def execute_rule(ctx):\n    return submit_result(False)'
        self.rule.status = False
        self.rule.save()
        call_command('install_split_rule', stdout=StringIO())
        existing = Rule.objects.get(type=SPLIT_TYPE)
        self.assertEqual(existing.rule_code, self.rule.rule_code)
        self.assertFalse(existing.status)

    def test_matches_original_sql_including_calendar_boundary_and_exclusions(self):
        rows = {
            'C': visit(16),
            'A': visit(1, adm_time='2026-11-01 23:59:00', dscg_time='2026-11-08 10:00:00'),
            'B': visit(15, otp_wm_diag_dise_code='A01.2', dscg_time='2026-11-18 10:00:00'),
            'D': visit(13, adm_way_code='2', dscg_time='2026-11-18 10:00:00'),
            'E': visit(8, adm_time='2026-11-08 10:00:00', dscg_time='2026-11-18 10:00:00'),
            'F': visit(9, certno='other'),
            'G': visit(9, otp_wm_diag='不同诊断'),
            'H': visit(9, otp_wm_diag_dise_code='A02.0'),
            'I': visit(9, vali_flag='1'),
        }
        for index, changes in enumerate((
            {'certno': '未办理'}, {'certno': '12-34'},
            {'otp_wm_diag': '肿瘤'}, {'otp_wm_diag': '白血病'},
            {'otp_wm_diag': '新生儿'}, {'otp_wm_diag': '高危儿'},
            {'otp_wm_diag_dise_code': 'C01'}, {'otp_wm_diag_dise_code': 'N18.1'},
        )):
            for day in (1, 2):
                rows[f'X{index}_{day}'] = visit(day, **{'certno': f'patient{index}', **changes})

        # Run the previous SQL independently as an oracle, on synthetic data only.
        query = HAINAN_SQL_RULES[READMISSION_RULE_NAME]['sql_content']
        with closing(sqlite3.connect(':memory:')) as db:
            db.create_function('DATEDIFF', 2, lambda a, b: (
                date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])
            ).days)
            db.execute(f'CREATE TABLE mdtrt_d (ipt_otp_no, fixmedins_name, {", ".join(visit(1))})')
            db.executemany(
                'INSERT INTO mdtrt_d VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [(key, '医院', *row.values()) for key, row in rows.items()],
            )
            expected = [
                (row[3], row[4])
                for row in db.execute(render_query_sql(query, '2026-11-01', '2026-12-01'))
            ]
        self.assertEqual(expected, [('A', 'B')])
        self.assertEqual(self.run_cases(rows), expected)
        self.assertEqual(self.task.rule_issues, [])
        self.assertEqual(self.task.status, Task.Status.COMPLETED)
        self.cursor.assert_not_called()
        result = self.task.results.get()
        item = json.loads(result.violation_item)
        self.assertEqual(item['hospitalization_ids'], ['A', 'B'])
        self.assertEqual(item['入院相隔天数'], 14)
        self.assertIn('前次住院号 A，本次住院号 B', result.reason)
        self.assertNotIn('testPatient', result.violation_item + result.reason)
        self.assertNotIn('收费明细', item)

    def test_non_adjacent_pairs_mixed_with_normal_check_and_recalculated(self):
        ordinary = Rule.objects.create(
            rule_id='normal', type='挂床住院', drug_name='普通规则',
            rule_code='def execute_rule(ctx):\n    return submit_result(True, False, "普通违规")',
        )
        self.task.selected_schemas.append(ordinary.type)
        self.task.rules.add(ordinary)
        cases = {'B': visit(4), 'A': visit(1), 'C': visit(5)}
        self.assertCountEqual(
            self.run_cases(cases),
            [('A', 'B'), ('A', 'C'), ('B', 'C'), (None, 'A'), (None, 'B'), (None, 'C')],
        )
        revision = SPLIT_RULE_CODE.replace('days >= 15', 'days >= 2')
        validate_revision(revision, SPLIT_RULE_CODE)
        TaskRule.objects.filter(task=self.task, rule=self.rule).update(feedback_code=revision)
        self.assertCountEqual(
            self.run_cases(cases), [('B', 'C'), (None, 'A'), (None, 'B'), (None, 'C')],
        )
        self.assertEqual(self.task.rule_issues, [])
        self.rule.refresh_from_db()
        self.assertEqual(self.rule.rule_code, SPLIT_RULE_CODE)

    def test_fallback_reads_only_missing_visits_in_task_and_skips_ambiguous(self):
        query = self.cursor.return_value.__enter__.return_value
        query.fetchall.return_value = [
            ('B', *visit(3).values()), ('B', *visit(3).values()),
            ('C', *visit(4).values()), ('C', *visit(4, certno='other').values()),
            ('outside', *visit(5).values()),
        ]
        cases = {'A': visit(1), 'B': {'基本信息': {}}, 'C': {'基本信息': {}}}
        self.assertEqual(self.run_cases(cases), [('A', 'B')])
        sql, params = query.execute.call_args.args
        self.assertEqual(params, ['org', 'B', 'C'])
        self.assertIn('fixmedins_code = %s AND ipt_otp_no IN (%s,%s)', sql)
        self.assertNotIn('JOIN', sql)
        self.assertEqual(self.task.rule_issues[0]['hospitalization_ids'], ['C'])
        self.assertIn('多个不同', self.task.rule_issues[0]['reason'])

    def test_successful_first_batch_is_kept_when_other_batch_fails(self):
        query = self.cursor.return_value.__enter__.return_value
        cases = {f'visit{i}': {'基本信息': {}} for i in range(500)}
        first_batch = [
            (key, *visit(1 if i == 0 else 2, certno='patient' if i < 2 else f'patient{i}').values())
            for i, key in enumerate(list(cases)[:300])
        ]
        query.fetchall.side_effect = [first_batch, OperationalError(3024, 'private-details')]
        self.assertEqual(self.run_cases(cases), [('visit0', 'visit1')])
        self.assertEqual(self.task.status, Task.Status.COMPLETED)
        self.assertIn('部分完成', self.task.summary)
        issue, = self.task.rule_issues
        self.assertEqual(issue['hospitalization_ids'], list(cases)[300:])
        self.assertIn('超时', issue['reason'])
        self.assertNotIn('private-details', self.task.summary)
        self.assertEqual([len(call.args[1]) for call in query.execute.call_args_list[1:]], [301, 201])

    def test_disconnect_retries_just_that_batch_and_preserves_task_scope(self):
        query = self.cursor.return_value.__enter__.return_value
        query.fetchall.side_effect = [
            OperationalError(2013, 'private-details'),
            [('B', *visit(2, adm_way_code=Decimal('1.0'), vali_flag=Decimal('0.0')).values())],
        ]
        self.assertEqual(self.run_cases({'A': visit(1), 'B': {'基本信息': {}}}), [('A', 'B')])
        self.assertEqual(self.task.rule_issues, [])
        self.assertEqual(query.execute.call_args_list[-1], query.execute.call_args_list[-2])
        self.assertEqual(query.execute.call_args.args[1], ['org', 'B'])
        self.assertEqual(self.cursor.call_count, 3)  # Probe, first query, fresh connection.

    def test_case_sensitive_table_and_columns_are_checked_without_visit_numbers(self):
        query = self.cursor.return_value.__enter__.return_value
        query.execute.side_effect = [ProgrammingError(1146, 'private'), None, None]
        query.fetchall.return_value = [('B', *visit(3).values())]
        self.assertEqual(self.run_cases({'A': visit(1), 'B': {'基本信息': {}}}), [('A', 'B')])
        for call, table in zip(query.execute.call_args_list, ('mdtrt_d', 'MDTRT_D')):
            self.assertEqual(len(call.args), 1)
            self.assertTrue(call.args[0].endswith(f'FROM {table} LIMIT 0'))
        self.assertIn('FROM MDTRT_D WHERE', query.execute.call_args.args[0])

    @staticmethod
    def emr(key, day, patient='org|P001'):
        start = f'2026-11-{day:02} 08:00:00'
        end = f'2026-11-{day:02} 17:00:00'
        return {
            '基本信息': {'住院流水号': key, '患者ID': patient, '医疗机构代码': 'org',
                       '入院日期': start, '出院日期': end, '主要ICD10编码': 'A01.x01'},
            '病案首页': [{'患者ID': 'xxx', '入院时间': start, '出院时间': end, '入院途径': '门诊'}],
            '入院记录': {'入院时间': start[:10] + '08:00'},
            '出院记录': {'出院日期': end[:10]},
            '主要ICD10编码': {'code': 'A01.x01', 'name': '测试出院诊断'},
            '诊断信息': [
                {'主诊断标志': '0', '诊断类型名称': '出院诊断', '诊断名称': '其他诊断', 'ICD编码': 'B20'},
                {'主诊断标志': '1', '诊断类型名称': '出院诊断', '诊断名称': '测试出院诊断', 'ICD编码': 'A01.x01'},
            ],
            '病案首页诊断信息': [{'主诊断标识': '1', '出院主要诊断编码': 'A01.x01',
                                '出院主要诊断名称': '测试出院诊断'}],
        }

    @override_settings(HAINAN_EMR_DATABASE_URL='mysql+pymysql://readonly@emr.invalid/records')
    @patch('data_adapter.emr_db.create_engine')
    def test_hainan_uses_only_export_json_for_audit_and_live_check(self, create):
        self.task.data_source = Task.DataSource.HAINAN_EMR
        self.task.dss_nm = '测试病种'
        conn = create.return_value.connect.return_value.__enter__.return_value
        cases = {'A': self.emr('A', 1), 'B': self.emr('B', 15)}
        def read(query, params):
            self.assertEqual(params['dss_nm'], '测试病种')
            self.assertIn('FROM record_store_medicalrecordexport', str(query))
            return SimpleNamespace(fetchall=lambda: [(cases[params['inhos_no']],)])
        conn.execute.side_effect = read
        self.assertEqual(self.run_cases(cases), [('A', 'B')])
        self.assertEqual(self.task.rule_issues, [])
        self.assertIn(HAINAN_BASIS, self.task.summary)
        result = self.task.results.get()
        item = json.loads(result.violation_item)
        self.assertIn(HAINAN_BASIS, result.reason)
        self.assertNotIn('org|P001', result.violation_item + result.reason)
        self.assertEqual(item['本次住院']['ICD编码'], 'A01.x01')
        self.assertEqual(item['本次住院']['入院途径'], '门诊')
        self.assertFalse(item['本次住院']['有效标志'])
        self.assertFalse(item['本次住院']['入院方式'])
        self.assertEqual(TaskSerializer(self.task).data['rules'][0]['rule_code'], HAINAN_SPLIT_RULE_CODE)
        self.assertEqual(ResultSerializer(result).data['rule']['rule_code'], HAINAN_SPLIT_RULE_CODE)
        self.rule.refresh_from_db()
        self.assertEqual(self.rule.rule_code, SPLIT_RULE_CODE)
        output = StringIO()
        call_command('check_split_source', task_id=self.task.pk, stdout=output)
        self.assertIn('可用导出病历 2 个', output.getvalue())
        self.assertNotIn('org|P001', output.getvalue())
        self.assertEqual(conn.execute.call_count, 4)
        conn.connection.cursor.assert_not_called()
        self.cursor.assert_not_called()

    @patch('data_adapter.emr_db.create_engine')
    def test_hainan_source_command_only_probes_export_table(self, create):
        conn = create.return_value.connect.return_value.__enter__.return_value
        cursor = conn.connection.cursor.return_value.__enter__.return_value
        with TemporaryDirectory() as temp, override_settings(BASE_DIR=temp, HAINAN_EMR_DATABASE_URL=''):
            Path(temp, '.env.hainan-emr-url').write_text('mysql+pymysql://readonly@mounted.invalid/records')
            for args in ([], ['--hainan']):
                call_command('check_split_source', *args, stdout=StringIO())
        self.assertEqual(cursor.execute.call_count, 2)
        for call in cursor.execute.call_args_list:
            self.assertIn('FROM record_store_medicalrecordexport LIMIT 0', call.args[0])
        self.cursor.assert_not_called()

    def test_hainan_missing_discharge_diagnosis_cannot_be_patched_by_outpatient(self):
        self.task.data_source = Task.DataSource.HAINAN_EMR
        cases = {key: {'基本信息': visit(day)} for day, key in enumerate(['A', 'B'], 1)}
        with patch('cases.hainan.get_hainan_emr_record', side_effect=lambda org, key, **kw: cases[key]), \
                patch('data_adapter.emr_db.hainan_emr_cursor') as emr:
            self.assertEqual(self.run_cases(cases), [])
            self.assertEqual(self.task.status, Task.Status.FAILED)
            self.assertIn('出院主诊断', self.task.rule_issues[0]['reason'])
            self.assertNotIn('mdtrt_d', self.task.summary)
            self.assertEqual(self.task.rule_issues[0]['hospitalization_ids'], ['A', 'B'])
            emr.assert_not_called()
        self.cursor.assert_not_called()

    def test_500_exported_records_no_other_connection(self):
        self.task.data_source = Task.DataSource.HAINAN_EMR
        cases = {f'v{i}': self.emr(f'v{i}', 1, f'org|P{i}') for i in range(500)}
        cases['v499'] = self.emr('v499', 2, 'org|P0')
        with patch('cases.hainan.get_hainan_emr_record', side_effect=lambda org, key, **kw: cases[key]) as read, \
                patch('data_adapter.emr_db.hainan_emr_cursor') as emr:
            self.assertEqual(self.run_cases(cases), [('v0', 'v499')])
            self.assertEqual(self.task.rule_issues, [])
            out = StringIO()
            call_command('check_split_source', task_id=self.task.pk, verify_cases=True, stdout=out)
            self.assertIn('可用缓存 500 个，就诊信息未核实 0 个，同人同院候选 1 对', out.getvalue())
            self.assertEqual(read.call_count, 500)
            emr.assert_not_called()
        self.cursor.assert_not_called()

    def test_hainan_no_repeated_patient_and_feedback_uses_effective_template(self):
        self.task.data_source = Task.DataSource.HAINAN_EMR
        cases = {'A': self.emr('A', 1), 'B': self.emr('B', 7, 'org|P002')}
        with patch('cases.hainan.get_hainan_emr_record', side_effect=lambda org, key, **kw: cases[key]):
            self.assertEqual(self.run_cases(cases), [])
            self.assertEqual(self.task.status, Task.Status.COMPLETED)
            self.assertEqual(self.task.rule_issues, [])
            self.assertIn('同人同院候选 0 对', self.task.summary)
            cases['B'] = self.emr('B', 7)
            self.assertEqual(self.run_cases(cases), [('A', 'B')])
            from results.feedback import _preview, _apply
            revision = HAINAN_SPLIT_RULE_CODE.replace('days >= 15', 'days >= 5')
            validate_revision(revision, HAINAN_SPLIT_RULE_CODE)
            result = self.task.results.get()
            with patch('results.feedback.generate_revision', return_value=revision):
                proposal = _preview(result, 1, {'feedback': '改为相隔不足5天'})
            self.assertEqual(proposal['original_code'], HAINAN_SPLIT_RULE_CODE)
            with patch('tasks.tasks.run_audit_task.delay', side_effect=run_audit_task.run):
                self.assertEqual(_apply(result, 1, {'token': proposal['token']})['task_id'], self.task.pk)
            self.task.refresh_from_db()
            self.assertEqual(self.task.status, Task.Status.COMPLETED)
            self.assertFalse(self.task.results.exists())
            self.assertEqual(TaskRule.objects.get(task=self.task).feedback_code, revision)
            self.assertEqual(Rule.objects.get(pk=self.rule.pk).rule_code, SPLIT_RULE_CODE)
        self.cursor.assert_not_called()

    def test_read_only_source_check_reports_counts_without_outputting_ids(self):
        self.task.hospitalization_ids = ['privateA', 'privateB']
        self.task.save()
        query = self.cursor.return_value.__enter__.return_value
        query.fetchall.return_value = [('privateB',)]
        output = StringIO()
        call_command('check_split_source', task_id=self.task.pk, stdout=output)
        self.assertIn('匹配 1 个，未匹配 1 个', output.getvalue())
        self.assertNotIn('private', output.getvalue())
        self.assertNotIn('testPatient', output.getvalue())
        self.assertEqual(query.execute.call_args.args[1], ['org', 'privateA', 'privateB'])
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Task.Status.PENDING)
        self.assertFalse(self.task.results.exists())
        self.cursor.side_effect = ValueError('sensitive')
        with self.assertRaisesMessage(CommandError, 'SOURCE_DB_'):
            call_command('check_split_source', legacy=True, stdout=StringIO())

    def test_explicit_visit_fields_do_not_require_a_connection(self):
        cases = {'A': {'MDTRT_D': [{k.upper(): v for k, v in visit(1).items()}]},
                 'B': {'基本信息': {'证件号': 'testPatient', '入院日期': '2026-11-02', '出院日期': '2026-11-03',
                                 '入院途径代码': '1', '门急诊西医诊断': '测试诊断',
                                 '门急诊西医诊断疾病代码': 'A01.9', '有效标志': 0}}}
        self.assertEqual(self.run_cases(cases), [('A', 'B')])
        self.cursor.assert_not_called()

    def test_only_second_admission_requires_an_admission_route(self):
        self.cursor.return_value.__enter__.return_value.fetchall.return_value = []
        cases = {'A': visit(1, adm_way_code=None), 'B': visit(2), 'C': visit(3, adm_way_code=None)}
        self.assertEqual(self.run_cases(cases), [('A', 'B')])
        self.assertEqual(self.task.rule_issues[0]['hospitalization_ids'], ['C'])
        self.assertIn('入院方式', self.task.rule_issues[0]['reason'])

    @patch('rules.services.feedback_code.FeedbackCompiler.is_temp_llm_disabled', return_value=False)
    def test_confirmed_feedback_recalculates_pairs_and_searches_either_id(self, _enabled):
        cases = {'firstVisit': visit(1), 'secondVisit': visit(7), 'thirdVisit': visit(8)}
        self.assertEqual(len(self.run_cases(cases)), 3)
        user = get_user_model().objects.create_user(username='split-reviewer')
        AccountProfile.objects.create(user=user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {build_access_token(user)}')
        first_result = self.task.results.get(
            previous_hospitalization_id='firstVisit', hospitalization_id='secondVisit'
        )
        url = f'/api/results/{first_result.pk}/'
        revision = SPLIT_RULE_CODE.replace('days >= 15', 'days >= 5').strip()
        model = Mock()
        model.chat.completions.create.return_value = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=revision), finish_reason='stop'),
        ])
        with patch('rules.services.feedback_code.FeedbackCompiler._create_client', return_value=(model, 'local')):
            preview = client.post(url + 'feedback/', {'feedback': '改为相隔不足5天'}, format='json')
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertEqual(preview.data['proposed_code'], revision)
        self.assertEqual(self.task.results.count(), 3)
        self.assertFalse(TaskRule.objects.get(task=self.task).feedback_code)
        prompt = str(model.chat.completions.create.call_args.kwargs['messages'])
        self.assertIn('改为相隔不足5天', prompt)
        self.assertNotIn('testPatient', prompt)
        self.assertNotIn('firstVisit', prompt)
        with patch('tasks.tasks.get_patient_data', side_effect=lambda key, org: cases[key]), \
                patch('tasks.tasks.run_audit_task.delay', side_effect=run_audit_task.run):
            applied = client.post(url + 'apply-feedback/', {'token': preview.data['token']}, format='json')
        self.assertEqual(applied.status_code, 202, applied.data)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Task.Status.COMPLETED, self.task.summary)
        self.assertEqual(TaskRule.objects.get(task=self.task).feedback_code, revision)
        self.assertEqual(Rule.objects.get(pk=self.rule.pk).rule_code, SPLIT_RULE_CODE)
        result = self.task.results.get()
        self.assertEqual(result.hospitalization_ids, ['secondVisit', 'thirdVisit'])
        for key in result.hospitalization_ids:
            page = client.get('/api/results/', {'task_id': self.task.pk, 'hospitalization_id': key})
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page.data['count'], 1)
            self.assertEqual(page.data['results'][0]['hospitalization_ids'], result.hospitalization_ids)
            self.assertEqual(page.data['results'][0]['rule']['rule_code'], revision)

    def test_missing_source_and_malformed_visits_report_incomplete_checks(self):
        self.cursor.side_effect = RuntimeError('sensitive connection detail')
        self.assertEqual(self.run_cases({'A': visit(1, certno='***'), 'B': visit(2, certno='***')}), [])
        self.assertEqual(self.task.status, Task.Status.FAILED)
        self.assertIn('mdtrt_d', self.task.rule_issues[0]['reason'])
        self.assertNotIn('sensitive', self.task.summary)
        self.assertEqual(self.run_cases({'A': visit(1, adm_time='2026-02-30'), 'B': visit(3)}), [])
        self.assertEqual(self.task.rule_issues[0]['hospitalization_ids'], ['A'])
        self.assertEqual(self.run_cases({'only': visit(1)}), [])
        self.assertIn('至少两个', self.task.rule_issues[0]['reason'])

    def test_hainan_chinese_fields_same_day_and_different_facility(self):
        def record(day, **overrides):
            return {
                '基本信息': {
                    '入院日期': f'2026-11-01 {day:02}:00:00', '出院日期': f'2026-11-01 {day + 1:02}:00:00',
                    '门诊西医诊断': '测试', '门诊西医诊断编码': 'A01',
                    '有效标志': 0, '入院方式代码': 1, **overrides,
                },
                '医保信息': [{'身份证号码': 'testPatient'}],
                '主要ICD10编码': {'code': 'A01', 'name': '测试出院诊断'},
            }
        self.task.data_source = Task.DataSource.HAINAN_EMR
        cases = {'A': record(8), 'B': record(10), 'C': record(12, 医疗机构代码='other')}
        with patch('cases.hainan.get_hainan_emr_record', side_effect=lambda org, key, **kw: cases[key]):
            self.assertEqual(self.run_cases(cases), [('A', 'B')])
        self.assertEqual(self.task.rule_issues[0]['hospitalization_ids'], ['C'])
        self.cursor.assert_not_called()

    def test_hainan_single_object_insurance_fields_survive_audit_preprocessing(self):
        self.task.data_source = Task.DataSource.HAINAN_EMR
        cases = {key: {'医保信息': {'证件号': 'testPatient'},
                       '基本信息': {'入院日期': visit(n)['adm_time'], '出院日期': visit(n)['dscg_time']},
                       '主要ICD10编码': {'code': 'A01', 'name': '测试出院诊断'}}
                 for n, key in enumerate(['A', 'B'], 1)}
        with patch('cases.hainan.get_hainan_emr_record', side_effect=lambda org, key, **kw: cases[key]), \
                patch('data_adapter.emr_db.hainan_emr_cursor') as emr:
            self.assertEqual(self.run_cases(cases), [('A', 'B')])
            before = list(self.task.results.values_list('pk', flat=True))
            out = StringIO()
            call_command('check_split_source', task_id=self.task.pk, verify_cases=True, stdout=out)
            self.assertIn('同人同院候选 1 对', out.getvalue())
            self.assertNotIn('testPatient', out.getvalue())
            self.assertEqual(list(self.task.results.values_list('pk', flat=True)), before)
            emr.assert_not_called()
            self.cursor.assert_not_called()
