from io import StringIO
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from results.models import Result
from tasks.models import Task, TaskRule
from tasks.serializers import TaskSerializer

from .models import MedicalCode, Rule
from accounts.auth import build_access_token
from accounts.models import AccountProfile


class RuleDeleteTests(APITestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username='rule-reviewer')
        AccountProfile.objects.create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {build_access_token(user)}')

    def test_delete_keeps_historical_result_and_hides_rule(self):
        rule = Rule.objects.create(
            rule_id='duplicate-charge-1',
            drug_name='静脉注射',
            description='重复收费测试规则',
            type='重复收费',
            status=True,
        )
        task = Task.objects.create(
            name='重复收费测试任务',
            hospitalization_ids=['case-1'],
        )
        TaskRule.objects.create(task=task, rule=rule)
        result = Result.objects.create(
            task=task,
            rule=rule,
            hospitalization_id='case-1',
        )

        response = self.client.delete(reverse('rule-detail', args=[rule.pk]))

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        rule.refresh_from_db()
        self.assertTrue(rule.is_deleted)
        self.assertFalse(rule.status)
        self.assertTrue(Result.objects.filter(pk=result.pk, rule=rule).exists())
        self.assertTrue(TaskRule.objects.filter(task=task, rule=rule).exists())

        list_response = self.client.get(
            reverse('rule-list'),
            {'type': '重复收费'},
        )
        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        self.assertEqual(list_response.data['count'], 0)

        self.assertEqual(self.client.get(reverse('rule-detail', args=[rule.pk])).status_code, 404)
        self.assertEqual(self.client.patch(reverse('rule-detail', args=[rule.pk]), {'enabled': True}, format='json').status_code, 404)

    def test_delete_disabled_test_rule(self):
        rule = Rule.objects.create(rule_id='disabled-test', drug_name='111',
                                   description='111', type='重复收费', status=False)
        response = self.client.delete(reverse('rule-detail', args=[rule.pk]))
        self.assertEqual(response.status_code, 204)
        rule.refresh_from_db()
        self.assertTrue(rule.is_deleted)

    def test_deleted_rule_cannot_be_selected_by_a_new_task(self):
        rule = Rule.objects.create(rule_id='deleted-task-rule', drug_name='111',
                                   description='111', status=False, is_deleted=True)
        serializer = TaskSerializer(data={'name': '新任务', 'hospitalization_ids': ['case-1'],
                                          'rule_ids': [rule.pk]})
        self.assertFalse(serializer.is_valid())
        self.assertIn('rule_ids', serializer.errors)

    def test_deleted_rule_is_not_executed_when_selected_by_an_old_task(self):
        from engine.over_standard_v2 import execute_db_rules
        rule = Rule.objects.create(rule_id='deleted-old-task-rule', drug_name='111',
                                   description='111', type='重复收费', status=False,
                                   is_deleted=True, rule_code='raise AssertionError("deleted rule executed")')
        self.assertEqual(execute_db_rules({}, rule_type='重复收费', target_rules=[rule]), [])


class MedicalCodeImportCompatibilityTests(TestCase):
    def test_import_without_on_conflict_preserves_existing_and_first_duplicate(self):
        MedicalCode.objects.create(code='existing', name='原名称')
        records = [
            {'code': 'existing', '国家医保药品名称': '不应覆盖'},
            {'code': 'new', '国家医保药品名称': '首条名称'},
            {'code': 'new', '国家医保药品名称': '重复名称'},
        ]
        files = [StringIO(json.dumps(records)), StringIO('{}')]
        with patch('builtins.open', side_effect=files), \
                patch('django.db.connection.features.supports_ignore_conflicts', False):
            call_command('import_rules', stdout=StringIO())
        self.assertEqual(MedicalCode.objects.count(), 2)
        self.assertEqual(MedicalCode.objects.get(pk='existing').name, '原名称')
        self.assertEqual(MedicalCode.objects.get(pk='new').name, '首条名称')
