"""End-to-end feedback tests with no clinical data or network access."""
from io import BytesIO
import json
import os
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import override_settings
from docx import Document
from rest_framework.test import APITestCase

from accounts.auth import build_access_token
from accounts.models import AccountProfile
from engine.over_standard_v2 import execute_db_rules
from rules.models import Rule
from rules.services.agenta_service import RuleCompilationError
from rules.services.feedback_code import FeedbackCompiler, validate_revision
from tasks.models import Task, TaskRule
from tasks.tasks import run_audit_task
from .models import Result


ORIGINAL = '''def execute_rule(ctx):
    value = get_val(ctx, "基本信息.住院天数", 0)
    return submit_result(True, value < 5, "住院超过限值")'''
REVISED = ORIGINAL.replace('< 5', '< 8')

# Same two grouping sites and legacy result shape as the imported R-0026.
LEGACY_BILLING = '''def execute_rule(ctx):
    fees = get_val(ctx, "收费报告", [])
    left, right = {}, {}
    for item in filter_list(fees, "收费项目名称", "肌肉注射"):
        charge_time = item.get("收费日期", "")
        if charge_time:
            time_key = charge_time[:19]
            left.setdefault(time_key, []).append(item)
    for item in filter_list(fees, "收费项目名称", ["皮下注射", "皮内注射"], "in"):
        charge_time = item.get("收费日期", "")
        if charge_time:
            time_key = charge_time[:19]
            right.setdefault(time_key, []).append(item)
    conflicts = [key for key in left if key in right]
    return {
        "is_applicable": bool(left or right),
        "is_compliant": not conflicts,
        "failure_message": "同一秒内同时收取",
        "evidence": {"conflict_times": conflicts}
    }'''


def completion(content, finish_reason='stop'):
    choice = Mock(finish_reason=finish_reason)
    choice.message.content = content
    return Mock(choices=[choice])


class FeedbackTests(APITestCase):
    def setUp(self):
        self.login('reviewer')
        self.task = Task.objects.create(
            name='评审', status='completed', selected_schemas=['挂床住院'],
            hospitalization_ids=['private-01', 'private-02'], summary='之前的结论',
        )
        self.rule = Rule.objects.create(rule_id='R01', type='挂床住院', drug_name='测试规则',
                                        description='核对天数', rule_code=ORIGINAL)
        self.task.rules.add(self.rule)
        self.result = Result.objects.create(task=self.task, rule=self.rule,
                                            hospitalization_id='private-01', reason='患者隐私')
        self.path = f'/api/results/{self.result.pk}/'
        self.stub(patch.dict(os.environ, {'AGENTA_DISABLE_LLM_TEST': ''}))
        self.model = Mock()
        self.stub(patch.object(FeedbackCompiler, '_create_client', return_value=(self.model, 'local')))
        self.enqueue = self.stub(patch('tasks.tasks.run_audit_task.delay'))
        self.stub(patch('tasks.tasks.build_task_self_reflection', return_value='完成'))
        self.stub(patch('tasks.tasks.get_patient_data', side_effect=lambda key, org: {
            '基本信息': {'住院天数': 6 if key.endswith('01') else 10, '出院日期': '2026-01-01'},
        }))

    def stub(self, mocked):
        self.addCleanup(mocked.stop)
        return mocked.start()

    def login(self, name):
        user = get_user_model().objects.create_user(username=name)
        AccountProfile.objects.create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + build_access_token(user))

    def preview(self, code=REVISED):
        self.model.chat.completions.create.return_value = completion(code)
        return self.client.post(self.path + 'feedback/', {'feedback': '把 5 天改成 8 天'}, format='json')

    def apply(self, token):
        return self.client.post(self.path + 'apply-feedback/', {'token': token}, format='json')

    @override_settings(RULE_COMPILE_LLM_TIMEOUT=120, RULE_COMPILE_LLM_MAX_TOKENS=500)
    def test_length_retries_compact_edits_on_original_and_executes_both_billing_groups(self):
        self.rule.type = '重复收费'
        self.rule.rule_id = 'R-0026'
        self.rule.drug_name = '肌肉注射'
        self.rule.rule_code = LEGACY_BILLING
        self.rule.save()
        self.task.selected_schemas = [self.rule.type]
        self.task.save()
        edits = json.dumps({'edits': [
            {'old': 'charge_time[:19]', 'new': 'charge_time[:10]', 'count': 2},
            {'old': '同一秒内', 'new': '同一天内', 'count': 1},
        ]}, ensure_ascii=False)
        create = self.model.chat.completions.create
        create.side_effect = [completion(REVISED, 'length'), completion('```json\n' + edits + '\n```')]
        with patch('rules.services.feedback_code.monotonic', side_effect=[0, 1, 81]):
            response = self.client.post(self.path + 'feedback/', {'feedback': '同一天同时收取算违规'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        first, retry = [call.kwargs for call in create.call_args_list]
        self.assertEqual((first['timeout'], retry['timeout']), (119, 39))
        self.assertEqual((first['max_tokens'], retry['max_tokens']), (500, 500))
        self.assertLess(len(retry['messages'][0]['content']), len(first['messages'][0]['content']))
        self.assertEqual(first['messages'][1], retry['messages'][1])
        self.assertNotIn('private-01', str(retry['messages']))
        self.assertEqual(response.data['original_code'], LEGACY_BILLING)
        self.assertIsNone(TaskRule.objects.get(task=self.task).feedback_code)
        self.enqueue.assert_not_called()
        self.rule.rule_code = response.data['proposed_code']
        self.rule.uses_feedback = True
        self.assertEqual(self.rule.rule_code.count('charge_time[:10]'), 2)
        for name in ('皮下注射', '皮内注射'):
            for second, hit in [('2026-01-01 21:10:10', True), ('2026-01-02 07:00:00', False)]:
                rows = [{'收费项目名称': '肌肉注射', '收费日期': '2026-01-01 07:00:00'},
                        {'收费项目名称': name, '收费日期': second}]
                results = execute_db_rules({'收费报告': rows}, self.rule.type, [self.rule], strict=True)
                self.assertEqual(bool(results), hit)
                if hit:
                    self.assertEqual(results[0]['reason'], '同一天内同时收取')

    def test_truncated_edits_are_never_signed_even_if_the_response_looks_valid(self):
        create = self.model.chat.completions.create
        create.return_value = completion('{"edits":[{"old":"< 5","new":"< 8","count":1}]}', 'length')
        response = self.client.post(self.path + 'feedback/', {'feedback': '改为 8 天'}, format='json')
        self.assertEqual(response.status_code, 422)
        self.assertNotIn('token', response.data)
        self.assertEqual(create.call_count, 2)
        self.assertIsNone(TaskRule.objects.get(task=self.task).feedback_code)
        self.enqueue.assert_not_called()

    def test_overlapping_mismatched_unsafe_or_empty_edits_are_rejected(self):
        valid = {'old': '< 5', 'new': '< 8', 'count': 1}
        for edits in ([valid, {**valid, 'old': '5'}], [{**valid, 'count': 2}],
                      [{**valid, 'old': '< 10'}], [{**valid, 'new': '< open("file")'}],
                      [{**valid, 'new': '<  5'}], [{**valid, 'new': '< 8' + ' ' * 32000}], []):
            response = self.preview(json.dumps({'edits': edits}))
            self.assertEqual(response.status_code, 422, response.data)
        self.assertEqual(self.preview('{"edits": [').status_code, 422)
        self.assertEqual(self.preview(json.dumps({'edits': [valid]})).data['proposed_code'], REVISED)

    def test_legacy_return_only_supports_expected_keys_and_preserves_validation(self):
        edits = '{"edits":[{"old":"[:19]","new":"[:10]","count":2}]}'
        for source in (LEGACY_BILLING.replace('"evidence":', '"other":'),
                       LEGACY_BILLING.replace('bool(left or right)', 'open("x")')):
            self.rule.rule_code = source
            self.rule.save()
            self.assertEqual(self.preview(edits).status_code, 422)
        self.rule.rule_code = LEGACY_BILLING
        self.rule.save()
        self.assertEqual(self.preview(edits.replace('[:10]', '[:19]')).status_code, 422)

    def test_preview_apply_recompute_export_repeat_and_other_tasks(self):
        other = Task.objects.create(name='其他任务', hospitalization_ids=['private-01'],
                                    selected_schemas=self.task.selected_schemas)
        other.rules.add(self.rule)
        preview = self.preview()
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertEqual(preview.data['original_code'], ORIGINAL)
        self.assertEqual(preview.data['proposed_code'], REVISED)
        self.assertEqual(preview.data['scope'], 'task')
        self.assertIn('no-store', preview['Cache-Control'])
        prompt = self.model.chat.completions.create.call_args.kwargs['messages'][1]['content']
        self.assertIn('把 5 天改成 8 天', prompt)
        self.assertIn('value < 5', prompt)
        self.assertNotIn('private-01', prompt)
        self.assertNotIn('患者隐私', prompt)
        self.assertFalse(TaskRule.objects.exclude(feedback_code=None).exists())
        self.enqueue.assert_not_called()
        token = preview.data['token']
        self.assertEqual(self.apply(token).status_code, 202)
        self.assertEqual(self.apply(token).status_code, 409)
        self.assertEqual(self.client.post(f'/api/tasks/{self.task.pk}/execute/').status_code, 409)
        self.enqueue.assert_called_once()
        self.assertEqual(self.task.results.get().pk, self.result.pk)
        run_audit_task.run(*self.enqueue.call_args.args, **self.enqueue.call_args.kwargs)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'completed', self.task.summary)
        self.assertEqual(self.task.results.get().hospitalization_id, 'private-02')
        self.assertTrue(self.task.results.get().discharge_date)
        self.assertEqual(self.apply(token).status_code, 404)
        self.rule.refresh_from_db()
        self.assertEqual(self.rule.rule_code, ORIGINAL)
        self.assertEqual(TaskRule.objects.get(task=self.task).feedback_code, REVISED)
        self.assertIsNone(TaskRule.objects.get(task=other).feedback_code)
        exported = self.client.get('/api/rules/export/', {'task_id': self.task.pk}).json()['rules'][0]
        self.assertEqual(exported['rule_code'], REVISED)
        self.assertEqual(exported['code_source'], 'task_feedback')
        for t, code in [(self.task, REVISED), (other, ORIGINAL)]:
            data = self.client.get(f'/api/tasks/{t.pk}/').data
            self.assertEqual(data['rules'][0]['rule_code'], code)
        run_audit_task.run(self.task.pk)
        run_audit_task.run(other.pk)
        self.assertEqual(self.task.results.get().hospitalization_id, 'private-02')
        self.assertEqual(other.results.get().hospitalization_id, 'private-01')
        detail = self.client.get('/api/results/', {'task_id': self.task.pk}).data['results'][0]
        self.assertEqual(detail['rule']['rule_code'], REVISED)
        self.assertTrue(detail['has_feedback_code'])
        self.assertEqual(detail['hospitalization_ids'], ['private-02'])
        self.path = f"/api/results/{detail['id']}/"
        second = self.preview(REVISED.replace('< 8', '< 20'))
        self.assertEqual(second.data['original_code'], REVISED)
        self.enqueue.side_effect = run_audit_task.run
        self.assertEqual(self.apply(second.data['token']).status_code, 202)
        self.assertFalse(self.task.results.exists())

    def test_invalid_code_unchanged_code_and_disabled_model(self):
        for candidate in [ORIGINAL, ORIGINAL + '\n# 伪修改', 'not python',
                          'def execute_rule(ctx):\n    import os\n    return submit_result(False)',
                          'def execute_rule(ctx):\n    return submit_result(ctx.__class__)',
                          'def execute_rule(ctx):\n    return submit_result(open("x"))',
                          'def execute_rule(ctx):\n    while True: pass\n    return submit_result(True)',
                          'def execute_rule(ctx):\n    return submit_result(False)\nprint("x")']:
            self.assertEqual(self.preview(candidate).status_code, 422)
        with patch.dict(os.environ, {'AGENTA_DISABLE_LLM_TEST': '1'}):
            self.assertEqual(self.preview().status_code, 503)
        with self.assertRaises(RuleCompilationError):
            validate_revision('def execute_rule(ctx):\n    return submit_result(False)\nx = 1', ORIGINAL)
        self.enqueue.assert_not_called()

    def test_no_direct_code_submission_wrong_user_wrong_result_or_stale_preview(self):
        self.assertEqual(self.client.post(self.path + 'apply-feedback/', {'rule_code': REVISED}).status_code, 400)
        for text in ['  ', 'x' * 1001, 1]:
            response = self.client.post(self.path + 'feedback/', {'feedback': text}, format='json')
            self.assertEqual(response.status_code, 400)
        token = self.preview().data['token']
        self.assertEqual(self.apply(token + 'x').status_code, 409)
        with patch('django.core.signing.time.time', return_value=1_900_000_000):
            # The access token must still be current, so issue a new one at the simulated time.
            user = get_user_model().objects.get(username='reviewer')
            self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + build_access_token(user))
            self.assertEqual(self.apply(token).status_code, 409)
        second = Result.objects.create(task=self.task, rule=self.rule, hospitalization_id='private-02')
        self.assertEqual(self.client.post(f'/api/results/{second.pk}/apply-feedback/', {'token': token}).status_code, 403)
        self.login('other-reviewer')
        self.assertEqual(self.apply(token).status_code, 403)
        token = self.preview().data['token']
        self.rule.rule_code = REVISED
        self.rule.save()
        self.assertEqual(self.apply(token).status_code, 409)
        self.task.rules.clear()
        self.assertEqual(self.preview().status_code, 409)
        self.client.credentials()
        self.assertEqual(self.preview().status_code, 401)
        self.assertEqual(self.apply(token).status_code, 401)
        self.enqueue.assert_not_called()

    def test_queue_failure_and_worker_failure_leave_original_and_result(self):
        self.enqueue.side_effect = ConnectionError('private broker details')
        response = self.apply(self.preview().data['token'])
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b'private broker', response.content)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'completed')
        self.assertEqual(self.task.summary, '之前的结论')
        self.enqueue.side_effect = run_audit_task.run
        response = self.apply(self.preview(REVISED.replace('value < 8', 'value / 0 < 8')).data['token'])
        self.assertEqual(response.status_code, 202)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'failed')
        self.assertIn('保留原规则和原结果', self.task.summary)
        self.assertEqual(self.task.results.get().pk, self.result.pk)
        self.assertIsNone(TaskRule.objects.get(task=self.task).feedback_code)
        self.assertEqual(self.task.rule_issues[0]['rule_id'], self.rule.rule_id)

    def test_failure_while_committing_replacement_results_rolls_back_code_and_deletion(self):
        self.enqueue.side_effect = run_audit_task.run
        with patch('tasks.tasks._save_violation', side_effect=RuntimeError('storage unavailable')):
            self.assertEqual(self.apply(self.preview().data['token']).status_code, 202)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'failed')
        self.assertEqual(self.task.results.get().pk, self.result.pk)
        self.assertIsNone(TaskRule.objects.get(task=self.task).feedback_code)

    def test_unrelated_missing_case_still_allows_feedback_and_reports_partial_coverage(self):
        self.enqueue.side_effect = run_audit_task.run
        with patch('tasks.tasks.get_patient_data', side_effect=[{'基本信息': {'住院天数': 6}}, None]):
            self.assertEqual(self.apply(self.preview().data['token']).status_code, 202)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'completed')
        self.assertEqual(self.task.rule_issues[0]['hospitalization_ids'], ['private-02'])
        self.assertFalse(self.task.results.exists())
        self.assertEqual(TaskRule.objects.get(task=self.task).feedback_code, REVISED)

    def test_split_task_needs_a_rule_and_two_distinct_visits(self):
        rule = Rule.objects.create(rule_id='S01', type='分解住院', rule_code=ORIGINAL)
        data = {'name': '分解住院检查', 'selectedSchemas': ['分解住院'],
                'hospitalization_ids': ['A', ' A '], 'rule_ids': [rule.pk]}
        self.assertEqual(self.client.post('/api/tasks/', data, format='json').status_code, 400)
        data['hospitalization_ids'] = ['A', 'B', ' B ']
        self.assertEqual(self.client.post('/api/tasks/', {**data, 'rule_ids': []}, format='json').status_code, 400)
        response = self.client.post('/api/tasks/', data, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['hospitalization_ids'], ['A', 'B'])

    def test_related_visit_filters_paging_and_reports(self):
        self.result.previous_hospitalization_id = 'private-02'
        self.result.save()
        for params in ({'hospitalization_id': 'private-02'}, {'hospitalization_id__icontains': 'TE-02'},
                       {'hospitalization_id': 'private-01', 'view': 'summary'}):
            response = self.client.get('/api/results/', {'task_id': self.task.pk, **params})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data['count'], 1)
            self.assertEqual(response.data['results'][0]['hospitalization_ids'], ['private-02', 'private-01'])
        data = self.client.get('/api/results/download-json-report/', {
            'task_id': self.task.pk, 'hospitalization_id': 'private-02',
        }).json()
        self.assertEqual(data[0]['关联住院号'], ['private-02', 'private-01'])
        doc = Document(BytesIO(self.client.get(f'/api/tasks/{self.task.pk}/download-report/').content))
        self.assertEqual(doc.tables[0].cell(1, 2).text, 'private-02 → private-01')
