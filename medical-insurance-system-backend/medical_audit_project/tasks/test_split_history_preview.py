from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.auth import build_access_token
from accounts.models import AccountProfile
from cases.hainan import get_hainan_history_case, hainan_case_cache_key, save_hainan_history_case
from cases.models import Case
from engine.split_admission import SPLIT_RULE_ID, SPLIT_TYPE
from results.models import Result
from rules.models import Rule

from .models import Task


class SplitHistoryPreviewTests(TestCase):
    url = '/api/cases/patient-case/'
    history = {'基本信息': {'住院流水号': 'prior'}, '用药信息': [{'药品名': '示例'}]}

    def setUp(self):
        user = get_user_model().objects.create_user(username='history-reviewer')
        AccountProfile.objects.create(user=user)
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {build_access_token(user)}')
        self.rule = Rule.objects.create(rule_id=SPLIT_RULE_ID, type=SPLIT_TYPE, description='测试')
        self.task = self.make_task()
        for target in ('cases.hainan.get_hainan_emr_record', 'cases.views.get_source_db_config'):
            blocked = patch(target, side_effect=AssertionError('预览不应回源'))
            source = blocked.start()
            self.addCleanup(blocked.stop)
            self.addCleanup(source.assert_not_called)

    def make_task(self):
        task = Task.objects.create(
            name='历史预览测试', data_source=Task.DataSource.HAINAN_EMR,
            mdc_org_cd='ORG', hospitalization_ids=['current'], dss_nm='测试病种',
        )
        task.rules.add(self.rule)
        return task

    def finding(self, *, task=None, rule=None, current='current', previous='prior'):
        return Result.objects.create(
            task=task or self.task, rule=rule or self.rule,
            hospitalization_id=current, previous_hospitalization_id=previous,
        )

    def preview(self, **params):
        return self.client.get(self.url, {
            'task_id': self.task.pk, 'hospitalization_id': 'prior', **params,
        })

    def test_only_current_finding_unlocks_unmodified_history(self):
        save_hainan_history_case(self.task, 'prior', self.history)
        self.assertEqual(self.preview().status_code, 404)
        finding = self.finding()
        response = self.preview(mdc_org_cd='different')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, self.history)
        finding.delete()
        self.assertEqual(self.preview().status_code, 404)

    def test_wrong_rule_anchor_or_previous_visit_cannot_unlock_snapshot(self):
        save_hainan_history_case(self.task, 'prior', self.history)
        other = Rule.objects.create(rule_id='non-split', type='其他', description='测试')
        self.finding(rule=other)
        self.finding(current='outside')
        self.finding(previous='other-prior')
        self.assertEqual(self.preview().status_code, 404)

    def test_no_fallback_to_another_task_organization_or_ordinary_cache(self):
        self.finding()
        other = self.make_task()
        save_hainan_history_case(other, 'prior', self.history)
        self.assertEqual(self.preview(task_id=other.pk).status_code, 404)
        Case.objects.create(pk=hainan_case_cache_key(self.task, 'prior'), json_content=self.history)
        Case.objects.create(pk='ORG:prior', json_content=self.history)
        self.assertEqual(self.preview().status_code, 404)
        save_hainan_history_case(self.task, 'prior', self.history)
        Task.objects.filter(pk=self.task.pk).update(mdc_org_cd='different')
        self.assertEqual(self.preview(mdc_org_cd='ORG').status_code, 404)

    def test_failed_reaudit_preserves_prior_snapshot(self):
        self.finding()
        save_hainan_history_case(self.task, 'prior', self.history)
        with transaction.atomic():
            save_hainan_history_case(self.task, 'prior', {'基本信息': {'备注': '新版本'}})
            transaction.set_rollback(True)
        self.assertEqual(self.preview().data, self.history)

    def test_history_is_keyed_with_the_server_secret(self):
        self.finding()
        record = {'病案首页': [{'住院流水号': 'prior'}]}
        save_hainan_history_case(self.task, 'prior', record)
        with self.settings(SECRET_KEY='another-test-key'):
            self.assertIsNone(get_hainan_history_case(self.task, 'prior'))
        self.assertEqual(self.preview().data, record)

    def test_invalid_task_never_falls_through_to_legacy_data(self):
        Case.objects.create(pk='prior', json_content={'legacy': True})
        for task_id in ('', 'invalid', '0', str(2**63), str(self.task.pk + 100)):
            with self.subTest(task_id=task_id):
                self.assertEqual(self.preview(task_id=task_id).status_code, 404)
        legacy = self.client.get(self.url, {'hospitalization_id': 'prior'})
        self.assertEqual(legacy.data, {'legacy': True})

    def test_legacy_preview_cannot_address_internal_cache_keys(self):
        save_hainan_history_case(self.task, 'prior', self.history)
        Case.objects.create(pk=hainan_case_cache_key(self.task, 'current'), json_content={'selected': True})
        for key in Case.objects.values_list('pk', flat=True):
            prefix, suffix = key.split(':', 1)
            for params in ({'hospitalization_id': key}, {'mdc_org_cd': prefix, 'hospitalization_id': suffix}):
                self.assertEqual(self.client.get(self.url, params).status_code, 404)
        self.assertEqual(self.preview(hospitalization_id='current').data, {'selected': True})
