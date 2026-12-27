import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient, APIRequestFactory

from accounts.auth import build_access_token
from accounts.models import AccountProfile
from cases.hainan import prepare_hainan_rule_context
from cases.models import Case
from data_adapter.emr_db import (
    AmbiguousEmrRecordError,
    HainanEmrUnavailableError,
    InvalidEmrRecordError,
    get_hainan_emr_record,
    get_hainan_emr_url,
    search_hainan_emr_visits,
)
from rules.models import Rule

from .inhos_views import InhosNumbersAPIView
from .models import Task
from .tasks import run_audit_task


TEST_URL = 'mysql+pymysql://read_only@db.example.invalid/emr'


class HainanSourceTests(SimpleTestCase):
    def test_english_rule_paths_keep_source_rows_and_missing_evidence(self):
        record = {
            '医保信息': [{'性别': '女', '年龄': '0', '年龄单位': '岁', '医疗保险类别代码': 'xxx'}],
            '基本信息': {'住院流水号': 'ZY01', '入院日期': '2026-10-01', '病种名称': '测试病种'},
            '主要ICD10编码': {'code': 'Z01.0', 'name': '测试主诊断'},
            '诊断信息': [{'ICD编码': 'Z01.0', '诊断名称': '测试主诊断'}],
            '收费报告': [
                {'收费项目名称': '测试项目', '收费日期': '2026-10-01', '项目数量': 2,
                 '项目单价': 3, '项目费用': 5, '项目单位': '次', 'ORDER_NO': 'ORD1'},
            ],
            '检查报告': [{'检查项目': '测试检查', '检查所见': '所见', '检查结论': '结论', '检查描述': '过程'}],
            '病理报告': [{'病理诊断结果': 'xxx', '病理分期': 'xxx'}],
            '手术记录': [{'手术名称': 'xxx', '切口类别': 'xxx'}],
            '病案首页手术信息': [{'手术操作名称': '测试手术', '手术操作编码': 'OP1'}],
            '入院记录': {'创建时间': '2026-10-01', '主诉': '文本中未提及该内容'},
            '出院记录': {'文档内容': '出院正文', '诊疗经过': '临床经过'},
            '日常病程记录': [{'文本': '日常正文'}],
        }
        context = prepare_hainan_rule_context(record)
        self.assertEqual(context['encounter']['sex'], '女')
        self.assertEqual(context['encounter']['age'], 0)
        self.assertEqual(context['encounter']['medical_type'], '住院')
        self.assertEqual(context['encounter']['primary_icd10_name'], '测试主诊断')
        self.assertIsNone(context['encounter']['medical_type_code'])
        self.assertIsNone(context['encounter']['insurance_type_code'])
        self.assertEqual(context['diagnoses'], [{'diagnosis_code': 'Z01.0', 'diagnosis_name': '测试主诊断'}])
        self.assertEqual(context['charges'][0]['amount'], 5)
        self.assertIsNone(context['charges'][0]['procedure_id'])
        self.assertEqual(context['imaging_reports'][0]['finding'], '所见')
        self.assertIsNone(context['imaging_reports'][0]['result_text'])
        self.assertEqual(context['pathology_reports'], [])
        self.assertEqual(context['procedures'], [{
            'procedure_name': '测试手术', 'operation_type_code': None, 'operation_type': None, 'incision_type': None,
        }])
        documents = {doc['document_type']: doc for doc in context['documents']}
        self.assertIsNone(documents['入院记录']['chief_complaint'])
        self.assertIsNone(documents['入院记录']['document_text'])
        self.assertEqual(documents['出院记录']['clinical_course'], '临床经过')
        self.assertEqual(documents['日常病程记录']['document_text'], '日常正文')
        self.assertIsNone(context['record_summary']['rescue_count'])
        self.assertNotIn('encounter', record)

    def test_rule_aliases_preserve_existing_values_and_ignore_conflicting_sex(self):
        record = {
            '医保信息': [{'性别': '女'}, {'性别': '男'}],
            '入院记录': {'性别': '女'},
            '诊断信息': [{'ICD 编码': 'Z01.0'}, {'ICD编码': 'Z02.0', 'ICD 编码': 'Z03.0'}],
            '用药信息': {'治疗用药': [
                {'药品名': '展示名', '药品名称': '已有名称', '药品国家编码': 'xxx'},
                {'药品名': 'xxx'},
            ]},
        }
        context = prepare_hainan_rule_context(record)
        self.assertEqual(context['入院记录']['性别'], '女')
        self.assertNotIn('患者信息', context)
        self.assertEqual(context['诊断信息'][0]['ICD编码'], 'Z01.0')
        self.assertEqual(context['诊断信息'][1], record['诊断信息'][1])
        self.assertEqual(context['用药信息'], record['用药信息'])
        self.assertNotIn('ICD编码', record['诊断信息'][0])

    @patch('data_adapter.emr_db._select_rows')
    def test_lookup_uses_facility_visit_and_exact_disease_binds(self, select):
        select.return_value = [('{"诊断": []}',)]
        record = get_hainan_emr_record('hospital', 'visit', dss_nm="disease' OR 1=1")

        self.assertEqual(record, {'诊断': []})
        sql, params = select.call_args.args
        self.assertIn('mdc_org_cd = :mdc_org_cd AND inhos_no = :inhos_no', sql)
        self.assertIn('dss_nm = :dss_nm LIMIT 2', sql)
        self.assertEqual(params, {'mdc_org_cd': 'hospital', 'inhos_no': 'visit', 'dss_nm': "disease' OR 1=1"})

    @patch('data_adapter.emr_db._select_rows')
    def test_lookup_distinguishes_missing_ambiguous_and_invalid_records(self, select):
        select.side_effect = [[], [('{}',), ('{}',)], [('[]',)]]

        self.assertIsNone(get_hainan_emr_record('hospital', 'visit'))
        with self.assertRaises(AmbiguousEmrRecordError):
            get_hainan_emr_record('hospital', 'visit')
        with self.assertRaises(InvalidEmrRecordError):
            get_hainan_emr_record('hospital', 'visit')

    @patch('data_adapter.emr_db._select_rows', return_value=[('1',), ('2',), ('3',)])
    def test_search_bounds_distinct_visits_without_selecting_patient_json(self, select):
        start, end = datetime(2026, 10, 1), datetime(2026, 12, 1)
        self.assertEqual(
            search_hainan_emr_visits('hospital', limit=2, dss_nm='病种', start=start, end=end),
            (['1', '2'], True),
        )
        sql, params = select.call_args.args
        self.assertIn('SELECT DISTINCT inhos_no', sql)
        self.assertIn('dscg_tm >= :start AND dscg_tm < :end', sql)
        self.assertIn('ORDER BY inhos_no LIMIT :limit', sql)
        self.assertNotIn('json_content', sql)
        self.assertEqual(params, {'mdc_org_cd': 'hospital', 'limit': 3, 'dss_nm': '病种', 'start': start, 'end': end})

    def test_config_reads_fallback_without_exposing_invalid_url(self):
        with TemporaryDirectory() as directory, override_settings(BASE_DIR=directory, HAINAN_EMR_DATABASE_URL=''):
            config = Path(directory, '.env.hainan-emr-url')
            with self.assertRaisesMessage(HainanEmrUnavailableError, '未配置'):
                get_hainan_emr_url()
            config.write_text(TEST_URL + '\n', encoding='utf-8')
            self.assertEqual(get_hainan_emr_url().host, 'db.example.invalid')
            with override_settings(HAINAN_EMR_DATABASE_URL='mysql+pymysql://user@env.example.invalid/emr'):
                self.assertEqual(get_hainan_emr_url().host, 'env.example.invalid')
            config.write_text('example-invalid-secret-dsn', encoding='utf-8')
            with self.assertRaises(HainanEmrUnavailableError) as error:
                get_hainan_emr_url()
            self.assertNotIn('example-invalid-secret-dsn', str(error.exception))

    @override_settings(SOURCE_MDC_ORG_CD='ORG', INHOS_QUERY_MAX_RESULTS=1)
    @patch('tasks.inhos_views.search_hainan_emr_visits', return_value=(['ZY01'], True))
    def test_visit_endpoint_supports_org_only_search_and_reports_truncation(self, search):
        request = APIRequestFactory().get('/api/inhos-numbers/', {'data_source': 'hainan_emr'})
        response = InhosNumbersAPIView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['result']['inhos_numbers'], ['ZY01'])
        self.assertTrue(response.data['result']['truncated'])
        search.assert_called_once_with('ORG', limit=1, dss_nm='', start=None, end=None)


@override_settings(HAINAN_EMR_DATABASE_URL=TEST_URL, SOURCE_MDC_ORG_CD='ORG')
class HainanTaskTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username='hainan-developer', password='unused')
        AccountProfile.objects.create(user=user, role=AccountProfile.Role.DEVELOPER)
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {build_access_token(user)}')
        self.rule = Rule.objects.create(
            rule_id='Hainan-charge-test', drug_name='测试项目', type='超标准收费', description='测试',
            rule_code=(
                'def execute_rule(ctx):\n'
                '    if match_value in get_val(ctx, "收费报告.收费项目名称", []):\n'
                '        return submit_result(True, False, "已识别测试项目")\n'
                '    return submit_result(False)'
            ),
        )
        response = self.client.post('/api/tasks/', {
            'name': '海南任务测试', 'hospitalization_ids': [' ZY01 ', 'ZY01'],
            'data_source': 'hainan_emr', 'dss_nm': '测试病种', 'selectedSchemas': ['超标准收费'],
            'rule_ids': [self.rule.pk],
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.task = Task.objects.get(pk=response.data['id'])

    @patch('tasks.tasks.build_task_self_reflection', return_value='')
    @patch('cases.hainan.get_hainan_emr_record', return_value={'收费报告': [{'收费项目名称': '测试项目'}]})
    def test_real_rule_and_download_use_one_source_scoped_snapshot(self, source, _reflection):
        Case.objects.create(hospitalization_id='ORG:ZY01', json_content={'收费报告': []})
        self.assertEqual(self.task.hospitalization_ids, ['ZY01'])

        run_audit_task.run(self.task.id)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Task.Status.COMPLETED)
        self.assertEqual(self.task.results.get().reason, '已识别测试项目')

        params = {'task_id': self.task.id, 'hospitalization_id': 'ZY01', 'mdc_org_cd': 'OTHER'}
        preview = self.client.get('/api/cases/patient-case/', params)
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.data, {'收费报告': [{'收费项目名称': '测试项目'}]})
        outside_visit = self.client.get('/api/cases/patient-case/', {**params, 'hospitalization_id': 'outside'})
        self.assertEqual(outside_visit.status_code, 404)
        download = self.client.get(f'/api/tasks/{self.task.id}/download-result-cases/')
        self.assertEqual(download.status_code, 200)
        self.assertEqual(json.loads(download.content), preview.data)
        source.assert_called_once_with('ORG', 'ZY01', dss_nm='测试病种')

    @patch('tasks.tasks.build_task_self_reflection', return_value='')
    @patch('cases.hainan.get_hainan_emr_record')
    def test_legacy_rule_paths_use_hainan_fields_without_changing_raw_preview(self, source, _reflection):
        source.return_value = {
            '医保信息': [{'性别': 'xxx'}, {'性别': '女'}],
            '入院记录': {'性别': 'xxx'},
            '诊断信息': [{'ICD编码': 'Z01.0'}],
            '用药信息': [{'药品名': '展示名', '药品通用名': 'xxx', '药品国家编码': 'xxx'}],
            '收费报告': [],
        }
        self.rule.rule_code = (
            'def execute_rule(ctx):\n'
            '    if (get_val(ctx, "入院记录.性别") == "女"\n'
            '            and get_val(ctx, "患者信息.性别") == "女"\n'
            '            and get_val(ctx, "诊断信息.ICD 编码") == ["Z01.0"]\n'
            '            and get_val(ctx, "encounter.sex") == "女"\n'
            '            and get_val(ctx, "diagnoses.diagnosis_code") == ["Z01.0"]\n'
            '            and get_val(ctx, "用药信息.药品名称") == ["展示名"]\n'
            '            and get_val(ctx, "用药信息.药品通用名") == ["xxx"]\n'
            '            and get_val(ctx, "用药信息.药品国家编码") == ["xxx"]):\n'
            '        return submit_result(True, False, "已读取海南字段")\n'
            '    return submit_result(False)'
        )
        self.rule.save(update_fields=['rule_code'])

        run_audit_task.run(self.task.id)

        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Task.Status.COMPLETED)
        self.assertEqual(self.task.results.get().reason, '已读取海南字段')
        preview = self.client.get('/api/cases/patient-case/', {
            'task_id': self.task.id, 'hospitalization_id': 'ZY01',
        })
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.data['入院记录']['性别'], 'xxx')
        self.assertNotIn('患者信息', preview.data)
        self.assertNotIn('encounter', preview.data)
        self.assertNotIn('ICD 编码', preview.data['诊断信息'][0])
        self.assertNotIn('药品名称', preview.data['用药信息'][0])

    @patch('tasks.tasks.build_task_self_reflection', return_value='')
    @patch('cases.hainan.get_hainan_emr_record', return_value={'诊断': []})
    def test_incompatible_json_fails_audit_without_legacy_fallback(self, source, _reflection):
        Case.objects.create(hospitalization_id='ORG:ZY01', json_content={'收费报告': []})

        run_audit_task.run(self.task.id)

        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Task.Status.FAILED)
        self.assertIn('缺少模块 收费报告', self.task.summary)
        self.assertEqual(self.task.results.count(), 0)
        source.assert_called_once()

    @patch('tasks.tasks.build_task_self_reflection', return_value='')
    @patch('cases.hainan.get_hainan_emr_record', return_value={'收费报告': []})
    def test_rule_runtime_failure_is_not_counted_as_no_violations(self, _source, _reflection):
        self.rule.rule_code = 'def execute_rule(ctx):\n    raise ValueError("internal detail")'
        self.rule.save(update_fields=['rule_code'])

        run_audit_task.run(self.task.id)

        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Task.Status.FAILED)
        self.assertIn('执行失败，请核对规则代码与病历字段', self.task.summary)
        self.assertNotIn('internal detail', self.task.summary)

    @patch('tasks.tasks.build_task_self_reflection', return_value='')
    @patch('cases.hainan.get_hainan_emr_record')
    def test_rerun_refreshes_source_and_replaces_valid_snapshot(self, source, _reflection):
        source.side_effect = [
            {'收费报告': [{'收费项目名称': '测试项目'}]},
            {'收费报告': [{'收费项目名称': '其他项目'}]},
        ]
        run_audit_task.run(self.task.id)
        self.assertEqual(self.task.results.count(), 1)

        run_audit_task.run(self.task.id)

        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Task.Status.COMPLETED)
        self.assertFalse(self.task.results.exists())
        response = self.client.get('/api/cases/patient-case/', {
            'task_id': self.task.id, 'hospitalization_id': 'ZY01',
        })
        self.assertEqual(response.data, {'收费报告': [{'收费项目名称': '其他项目'}]})
        self.assertEqual(source.call_count, 2)

    @patch('tasks.tasks.build_task_self_reflection', return_value='')
    @patch('cases.hainan.get_hainan_emr_record', return_value={'收费报告': []})
    @patch('tasks.views.run_audit_task.delay', side_effect=run_audit_task.run)
    def test_fast_worker_completion_is_preserved_by_execute_api(self, _delay, _source, _reflection):
        response = self.client.post(f'/api/tasks/{self.task.id}/execute/')

        self.assertEqual(response.status_code, 202)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, Task.Status.COMPLETED)
