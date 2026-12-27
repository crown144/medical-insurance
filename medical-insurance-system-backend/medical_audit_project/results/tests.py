from django.test import SimpleTestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from accounts.auth import build_access_token
from accounts.models import AccountProfile
from rules.models import Rule
from tasks.models import Task
from .models import Result

from .views import (
    _SOURCE_SYSTEM,
    _build_charge_item_id,
    _build_clue_prompt,
    _build_external_clue_id,
    _merge_clues,
)


class CluePayloadTests(SimpleTestCase):
    def test_item_id_includes_full_charge_time_and_record_identity(self):
        item_id = _build_charge_item_id(
            'YBDR0010',
            '460000000228',
            'ZY090000375036',
            'Y00000013061',
            '2025-02-07 11:21:30',
            'Y00000013061',
            3,
            42,
        )

        self.assertIn('20250207112130', item_id)
        self.assertTrue(item_id.endswith('_Y00000013061_3_42'))

    def test_external_clue_uses_registered_source_system_code(self):
        self.assertEqual(_SOURCE_SYSTEM, 'THREE_MEDICAL_REG_EVAL')
        self.assertEqual(
            _build_external_clue_id('YBDR0010', '460000000228', 'ZY090000375036'),
            'THREE_MEDICAL_REG_EVAL_YBDR0010_460000000228_ZY090000375036',
        )

    def test_clue_prompt_starts_with_hospitalization_id(self):
        self.assertEqual(
            _build_clue_prompt('ZY090000375036', '适应症不符'),
            'ZY090000375036_适应症不符',
        )

    def test_merge_keeps_all_evidence_when_item_ids_collide(self):
        merged = _merge_clues([{
            'externalClueId': 'THREE_MEDICAL_REG_EVAL_YBDR0010_460000000228_ZY1',
            'clueEvidence': [{'itemId': 'charge-1'}, {'itemId': 'charge-1'}],
            'evidenceCount': 2,
            'evidenceType': 'MULTIPLE',
        }])

        self.assertEqual(merged[0]['evidenceCount'], 2)
        self.assertEqual(merged[0]['evidenceType'], 'MULTIPLE')
        self.assertEqual(
            [item['itemId'] for item in merged[0]['clueEvidence']],
            ['charge-1', 'charge-1_2'],
        )


class ResultItemNameCompatibilityTests(APITestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username='result-reviewer')
        AccountProfile.objects.create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {build_access_token(user)}')

    def test_summary_deduplicates_before_paging_and_respects_task_filter(self):
        rule = Rule.objects.create(rule_id='rule1', drug_name='项目', type='超限定用药')
        task = Task.objects.create(name='测试', hospitalization_ids=['A'])
        other = Task.objects.create(name='另一个', hospitalization_ids=['A'])
        def add(t, item):
            return Result.objects.create(task=t, rule=rule, hospitalization_id='A',
                                         reason='相同原因', violation_item=item)
        first = add(task, '项目1')
        add(task, '项目1')
        second = add(task, '项目2')
        add(other, '项目2')
        params = {'task_id': task.pk, 'view': 'summary', 'page_size': 1}
        pages = [self.client.get('/api/results/', {**params, 'page': i}).data for i in (1, 2)]
        self.assertEqual(pages[0]['count'], 2)
        self.assertEqual([page['results'][0]['id'] for page in pages], [second.pk, first.pk])
        self.assertNotIn('highlights', pages[0]['results'][0])
        self.assertNotIn('rule_code', pages[0]['results'][0]['rule'])
        self.assertEqual(self.client.get('/api/results/').data['count'], 3)

    def test_old_task_result_page_can_resolve_drug_name_without_changing_evidence(self):
        rule = Rule.objects.create(rule_id='indication-1', drug_name='乌司他丁',
                                   description='适应症不符', type='超限定用药')
        task = Task.objects.create(name='原审核任务', hospitalization_ids=['case-1'])
        result = Result.objects.create(task=task, rule=rule, hospitalization_id='case-1',
                                       violation_item='{}', reason='适应症不符')
        response = self.client.get('/api/results/', {'task_id': task.pk})
        self.assertEqual(response.status_code, 200)
        item = response.data['results'][0]
        self.assertEqual(item['rule']['drugName'], '乌司他丁')
        self.assertEqual(item['rule']['drug_name'], '乌司他丁')
        self.assertEqual(item['violation_item'], '{}')
        result.refresh_from_db()
        self.assertEqual(result.violation_item, '{}')
