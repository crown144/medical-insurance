"""End-to-end Hainan task checks with synthetic admissions and no external database."""
from datetime import datetime, timedelta
from io import StringIO
import json
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase
from sqlalchemy import create_engine, event, text

from cases.hainan import get_hainan_history_case
from cases.models import Case
from data_adapter.emr_db import HainanEmrError
from engine.split_admission import HAINAN_SPLIT_RULE_CODE, SPLIT_TYPE, SPLIT_RULE_ID
from results.feedback import _preview, _apply
from rules.models import Rule
from .models import Task
from .tasks import run_audit_task
from .test_history_adapter import _mysql_extract


def record(key, day, patient='facility|TEST', cert='', name='模拟诊断', org='org'):
    start = datetime(2026, 11, 1, 8) + timedelta(days=day - 1)
    return {
        '基本信息': {
            '住院流水号': key, '医疗机构代码': org, '患者ID': patient, '证件号码': cert,
            '入院日期': str(start), '出院日期': str(start + timedelta(hours=8)),
        },
        '主要ICD10编码': {'name': name, 'code': 'A01.1'},
    }


class HistoryTaskTests(TestCase):
    def setUp(self):
        db = create_engine('sqlite://')
        self.addCleanup(db.dispose)
        self.db = db
        with db.begin() as conn:
            conn.connection.driver_connection.create_function('JSON_EXTRACT', -1, _mysql_extract)
            conn.execute(text('CREATE TABLE record_store_medicalrecordexport '
                              '(mdc_org_cd, inhos_no, dscg_tm, dss_nm, json_content)'))
        self.scans = []

        @event.listens_for(db, 'before_cursor_execute')
        def count_scans(conn, cursor, sql, parameters, context, many):
            if 'JSON_EXTRACT' in sql:
                self.scans.append(sql)

        call_command('install_split_rule', stdout=StringIO())
        self.rule = Rule.objects.get(rule_id=SPLIT_RULE_ID)
        self.task = Task.objects.create(
            name='跨月审核', data_source='hainan_emr', mdc_org_cd='org', dss_nm='入选病种',
            hospitalization_ids=['B'], selected_schemas=[SPLIT_TYPE],
        )
        self.task.rules.add(self.rule)
        stub = patch('data_adapter.emr_db._emr_connection', side_effect=lambda **kw: db.connect())
        stub.start()
        self.addCleanup(stub.stop)
        for target in ('engine.split_admission.source_medical_cursor', 'data_adapter.emr_db.hainan_emr_cursor',
                       'data_adapter.emr_db.create_engine', 'socket.socket.connect'):
            guard = patch(target, side_effect=AssertionError('不得访问现场服务'))
            mock = guard.start()
            self.addCleanup(guard.stop)
            self.addCleanup(mock.assert_not_called)

    def add(self, *rows, disease='入选病种'):
        with self.db.begin() as conn:
            conn.execute(text('INSERT INTO record_store_medicalrecordexport VALUES '
                              '(:org, :key, :end, :disease, :content)'), [
                {'org': r['基本信息']['医疗机构代码'], 'key': r['基本信息']['住院流水号'],
                 'end': r['基本信息']['出院日期'], 'disease': disease,
                 'content': json.dumps(r, ensure_ascii=False)}
                for r in rows
            ])

    def audit(self, *keys):
        if keys:
            self.task.hospitalization_ids = list(keys)
            self.task.save()
        run_audit_task.run(self.task.pk)
        self.task.refresh_from_db()
        return sorted(self.task.results.values_list('previous_hospitalization_id', 'hospitalization_id'))

    def test_500_selected_only_one_external_prior_across_month_and_disease(self):
        controls = [record(f'K{i}', 3, f'org|CONTROL{i}') for i in range(499)]
        self.add(record('B', 3), *controls)
        prior = record('A', -3)
        self.add(prior, prior, record('X', -1, org='other'), record('later', 4), disease='其他病种')
        self.assertEqual(self.audit('B', *(f'K{i}' for i in range(499))), [('A', 'B')])
        self.assertEqual(len(self.scans), 1)
        self.assertEqual(len(self.task.hospitalization_ids), 500)
        self.assertNotIn('A', self.task.hospitalization_ids)
        self.assertEqual(self.task.status, 'completed')
        self.assertEqual(self.task.rule_issues, [])
        self.assertEqual(get_hainan_history_case(self.task, 'A'), prior)
        self.assertEqual(Case.objects.count(), 501)
        self.assertIn('任务外前次住院 1 例', self.task.self_reflection)
        self.assertIn('患者共 500 人', self.task.summary)
        self.assertIn('疑似分解住院 1 人、1 对', self.task.self_reflection)
        result = self.task.results.get()
        self.assertIn('三医历史住院', result.violation_item)
        self.assertNotIn('facility|TEST', self.task.summary + result.violation_item + result.reason)

    def test_certificate_spans_ids_and_only_selected_later_is_audited(self):
        self.add(*(record(k, day, 'org|' + k, 'TESTCERT') for day, k in enumerate('ABCD', 1)))
        self.assertEqual(self.audit('C', 'D'), [('A','C'), ('A','D'), ('B','C'), ('B','D'), ('C','D')])
        self.assertIn('证件号 1 人', self.task.summary)
        self.assertIn('疑似分解住院 1 人、5 对', self.task.self_reflection)
        self.assertNotIn('TESTCERT', self.task.summary)
        self.assertEqual(Case.objects.count(), 4)

    def test_500_with_eight_incomplete_diagnoses_still_displays_history_metrics(self):
        controls = [record(f'K{i}', 3, f'org|CONTROL{i}') for i in range(499)]
        for row in controls[:5]:
            row['基本信息']['主要ICD10编码'] = 'B02'
        for row in controls[5:8]:
            del row['主要ICD10编码']
        self.add(record('B', 3), *controls)
        self.add(record('A', -3), disease='上月其他病种')
        self.assertEqual(self.audit('B', *(f'K{i}' for i in range(499))), [('A', 'B')])
        self.assertCountEqual([len(issue['hospitalization_ids']) for issue in self.task.rule_issues], [5,3])
        self.assertIn('回查完成 492/500', self.task.self_reflection)
        self.assertIn('疑似分解住院 1 人、1 对', self.task.self_reflection)
        self.assertIn('未完成 8 次', self.task.summary)

    def test_only_current_admission_required_and_read_only_command(self):
        self.add(record('A', 1), record('B', 15))
        out = StringIO()
        call_command('check_split_source', task_id=self.task.pk, stdout=out)
        self.assertIn('任务外前次住院 1 例', out.getvalue())
        self.assertNotIn('facility|TEST', out.getvalue())
        self.assertFalse(Case.objects.exists())
        self.assertEqual(self.audit(), [('A', 'B')])

    def test_prior_diagnosis_exclusion_and_date_boundary(self):
        self.add(record('B', 16), record('A', 1), record('C', 2, name='其他诊断'))
        self.assertEqual(self.audit(), [])
        self.assertIn('同人同院候选 1 对', self.task.summary)
        self.assertIn('前次已出院 1 人', self.task.summary)
        self.assertIn('疑似分解住院 0 人', self.task.summary)
        self.assertEqual(Case.objects.count(), 1)

    def test_task_feedback_wider_bound(self):
        self.add(record('B', 16), record('A', 1))
        self.task.taskrule_set.update(feedback_code=HAINAN_SPLIT_RULE_CODE.replace('days >= 15', 'days >= 20'))
        self.assertEqual(self.audit(), [('A', 'B')])
        self.assertIn('前次已出院 0 人', self.task.summary)

    def test_only_unambiguous_identity_groups_are_compared(self):
        self.add(record('B', 3, cert='TESTC1'), record('A', 1, cert='TESTC2'))
        self.assertEqual(self.audit(), [])
        self.assertEqual(self.task.status, 'failed')
        self.assertIn('关联冲突', self.task.rule_issues[0]['reason'])
        self.assertEqual(self.task.rule_issues[0]['hospitalization_ids'], ['B'])

    def test_multiple_versions_of_one_history_do_not_produce_false_hits(self):
        self.add(record('A', 1), record('A', 1, name='另一诊断'), record('B', 3), record('C', 3, 'org|Y'))
        self.assertEqual(self.audit('B', 'C'), [])
        self.assertEqual(self.task.status, 'completed')
        self.assertEqual(self.task.rule_issues[0]['hospitalization_ids'], ['B'])
        self.assertIn('多份', self.task.rule_issues[0]['reason'])
        self.assertIn('疑似分解住院', self.task.self_reflection)

    def test_ambiguous_visit_not_resolved_by_filtering_the_other_person(self):
        self.add(record('A', 1), record('A', 1, 'org|else'), record('B', 3))
        self.assertEqual(self.audit(), [])
        self.assertIn('多份', self.task.rule_issues[0]['reason'])
        self.assertIn('回查完成 0/1', self.task.summary)

    def test_corroborated_certificate_bridge_between_patient_ids(self):
        self.add(record('B', 5), record('A', 4, cert='TESTC'),
                 record('earlier', 3, 'org|new', 'TESTC'), record('first', 2, 'org|new'))
        self.assertEqual(self.audit(), [('A', 'B'), ('earlier', 'B'), ('first', 'B')])
        self.assertEqual(len(self.scans), 3)
        self.assertIn('疑似分解住院 1 人、3 对', self.task.summary)

    def test_shared_placeholder_certificate_cannot_match_different_people(self):
        self.add(record('A', 1, 'org|other', '身份证不详'), record('B', 2, cert='身份证不详'),
                 record('C', 1, 'org|z', '1'*18), record('D', 2, 'org|y', '1'*18))
        self.assertEqual(self.audit('B','D'), [])
        self.assertIn('仅患者 ID 2 人', self.task.summary)

    def test_shortening_feedback_rechecks_old_history_pair(self):
        self.add(record('B', 18), record('A', 1))
        self.task.taskrule_set.update(feedback_code=HAINAN_SPLIT_RULE_CODE.replace('days >= 15', 'days >= 20'))
        self.assertEqual(self.audit(), [('A', 'B')])
        with patch('results.feedback.generate_revision', return_value=HAINAN_SPLIT_RULE_CODE):
            proposal = _preview(self.task.results.get(), 1, {'feedback':'恢复为不足十五天'})
        with patch('tasks.tasks.run_audit_task.delay', side_effect=run_audit_task.run):
            _apply(self.task.results.get(), 1, {'token': proposal['token']})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'completed')
        self.assertFalse(self.task.results.exists())
        self.assertIsNone(get_hainan_history_case(self.task, 'A'))

    def test_history_error_does_not_hide_other_pairs_or_count_as_clear(self):
        self.add(record('B', 3), record('C', 4), record('D', 4, 'org|Y'))
        def lookup(org, start, end, patients, certs, **kwargs):
            if 'org|Y' in patients:
                raise HainanEmrError('private driver data')
            return [('A', record('A', 1))]
        with patch('data_adapter.emr_db.iter_hainan_history', side_effect=lookup):
            self.assertEqual(self.audit('B', 'C', 'D'), [('A','B'), ('A','C'), ('B','C')])
        self.assertEqual(self.task.rule_issues[0]['hospitalization_ids'], ['D'])
        self.assertIn('历史查询失败 1 例', self.task.self_reflection)
        self.assertNotIn('private driver', self.task.summary)

    def test_unavailable_history_on_feedback_preserves_result(self):
        self.add(record('A', 1), record('B', 6))
        self.assertEqual(self.audit(), [('A', 'B')])
        result = self.task.results.get()
        code = HAINAN_SPLIT_RULE_CODE.replace('days >= 15', 'days >= 5')
        with patch('results.feedback.generate_revision', return_value=code):
            proposal = _preview(result, 1, {'feedback':'改为五天'})
        with patch('data_adapter.emr_db.iter_hainan_history', return_value=()), \
                patch('tasks.tasks.run_audit_task.delay', side_effect=run_audit_task.run):
            _apply(result, 1, {'token': proposal['token']})
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'failed')
        self.assertIn('已保留', self.task.summary)
        self.assertTrue(self.task.results.filter(pk=result.pk).exists())
        self.assertEqual(get_hainan_history_case(self.task, 'A'), record('A', 1))
