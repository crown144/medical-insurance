"""Compilation regression tests; model calls are mocked, never sent to a server."""
import os
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, override_settings
from openai import APIConnectionError, APIStatusError, APITimeoutError
from rest_framework.test import APITestCase

from accounts.auth import build_access_token
from accounts.models import AccountProfile
from .models import Rule
from .services.agenta_service import AgentAService, RuleCompilationError, TEMP_DISABLE_LLM_ENV


VALID_CODE = '''def execute_rule(ctx):
    return submit_result(is_applicable=False)
'''
TRUNCATED_CODE = '''def execute_rule(ctx):
    if not ctx.get("target"):
        return submit_result(is_applicable=False)
    actual_compliance_check = [
'''


def model_client(code=VALID_CODE, finish_reason='stop'):
    client = Mock()
    client.chat.completions.create.return_value = SimpleNamespace(choices=[
        SimpleNamespace(message=SimpleNamespace(content=code), finish_reason=finish_reason),
    ])
    return client


class CompilationTests(SimpleTestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {TEMP_DISABLE_LLM_ENV: ''})
        self.env.start()
        self.addCleanup(self.env.stop)

    @override_settings(RULE_COMPILE_LLM_API_KEY='', RULE_COMPILE_LLM_BASE_URL='http://127.0.0.1:9234',
                       RULE_COMPILE_LLM_MODEL='qwen')
    def test_local_model_can_work_without_an_authentication_key(self):
        with patch('rules.services.agenta_service.OpenAI') as sdk:
            AgentAService._create_client()
        self.assertEqual(sdk.call_args.kwargs['api_key'], 'EMPTY')
        self.assertEqual(sdk.call_args.kwargs['base_url'], 'http://127.0.0.1:9234/v1')
        self.assertEqual(sdk.call_args.kwargs['max_retries'], 0)

    def test_cleaner_does_not_truncate_broken_logic_into_a_valid_early_return(self):
        code = AgentAService._clean_code(TRUNCATED_CODE)
        self.assertIn('actual_compliance_check = [', code)
        self.assertFalse(AgentAService.validate_code(code)['valid'])

    def test_cleaner_can_remove_formatting_without_removing_valid_logic(self):
        raw = '<think>internal test reasoning</think>\n```python\n' + VALID_CODE + '```'
        self.assertEqual(AgentAService._clean_code(raw), VALID_CODE.strip())

    def test_validation_rejects_wrong_signature_and_out_of_scope_return(self):
        for code in ['def execute_rule(ctx, item):\n    return submit_result(False)',
                     VALID_CODE + '\nreturn 1',
                     'def execute_rule(ctx):\n    break\n    return submit_result(False)',
                     'def execute_rule(ctx):\n    def inner():\n        return submit_result(False)\n    return None']:
            self.assertFalse(AgentAService.validate_code(code)['valid'])

    def test_generated_prefix_matching_contract_is_implemented_by_runtime(self):
        from engine.over_standard_v2 import filter_list
        data = [{'code': 'K26.9'}, {'code': 'K21.0'}, {'code': 'J00'}]
        self.assertEqual(filter_list(data, 'code', ['K26', 'K21'], 'startswith'), data[:2])
        self.assertEqual(filter_list(data, 'code', 'K26', 'startswith'), data[:1])

    @override_settings(RULE_COMPILE_LLM_API_KEY='', RULE_COMPILE_LLM_BASE_URL='https://model.example.com/v1')
    def test_public_model_still_requires_an_explicit_key(self):
        with patch('rules.services.agenta_service.OpenAI') as sdk:
            with self.assertRaises(RuleCompilationError) as error:
                AgentAService._create_client()
        self.assertEqual(error.exception.status_code, 400)
        sdk.assert_not_called()

    def test_complete_fenced_function_is_extracted_without_explanation(self):
        cleaned = AgentAService._clean_code('说明\n```python\n' + VALID_CODE + '```\n结束说明')
        self.assertEqual(cleaned, VALID_CODE.strip())

    def test_complete_generated_function_is_accepted(self):
        client = model_client()
        with patch.object(AgentAService, '_create_client', return_value=(client, 'local-model')):
            generated = AgentAService.build('示例规则')
        self.assertTrue(generated.validation['valid'])
        self.assertEqual(generated.generated_code, VALID_CODE.strip())
        self.assertEqual(generated.finish_reason, 'stop')
        self.assertNotIn('api_key', generated.rule_snapshot['llm_config'])

    def test_build_rejects_length_finish_even_if_prefix_looks_valid(self):
        client = model_client(VALID_CODE, 'length')
        with patch.object(AgentAService, '_create_client', return_value=(client, 'local-model')):
            with self.assertRaises(RuleCompilationError) as error:
                AgentAService.build('示例规则')
        self.assertEqual(error.exception.status_code, 422)
        self.assertFalse(error.exception.result['validation']['valid'])

    def test_build_rejects_empty_choices_and_invalid_generated_code(self):
        for client, expected in [(model_client(TRUNCATED_CODE), 422), (model_client(''), 422)]:
            with patch.object(AgentAService, '_create_client', return_value=(client, 'local-model')):
                with self.assertRaises(RuleCompilationError) as error:
                    AgentAService.build('示例规则')
                self.assertEqual(error.exception.status_code, expected)
        client = model_client()
        client.chat.completions.create.return_value.choices = []
        with patch.object(AgentAService, '_create_client', return_value=(client, 'local-model')):
            with self.assertRaises(RuleCompilationError) as error:
                AgentAService.build('示例规则')
        self.assertEqual(error.exception.status_code, 502)

    def test_model_network_errors_have_actionable_messages_without_raw_details(self):
        request = httpx.Request('POST', 'http://127.0.0.1:9234/v1/chat/completions')
        failures = [
            (APITimeoutError(request=request), 504),
            (APIConnectionError(request=request), 503),
            (APIStatusError('private-test-details', response=httpx.Response(401, request=request), body={}), 502),
        ]
        for failure, expected in failures:
            client = model_client()
            client.chat.completions.create.side_effect = failure
            with patch.object(AgentAService, '_create_client', return_value=(client, 'local-model')):
                with self.assertRaises(RuleCompilationError) as error:
                    AgentAService.build('示例规则')
            self.assertEqual(error.exception.status_code, expected)
            self.assertNotIn('private-test-details', str(error.exception))


class CompilationApiTests(APITestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username='compiler-reviewer')
        AccountProfile.objects.create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {build_access_token(user)}')

    def test_model_error_response_contains_message_instead_of_generic_500(self):
        for path in ['/api/rules/agenta/generate/', '/api/rules/agenta/run/']:
            with patch.object(AgentAService, 'build', side_effect=RuleCompilationError('模型连接失败', 503)):
                response = self.client.post(path, {'rule_text': '示例规则'}, format='json')
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.data['message'], '模型连接失败')

    def test_generate_reports_invalid_output_as_failure(self):
        failure = RuleCompilationError('生成代码不完整', 422, {'validation': {'valid': False, 'errors': ['截断']}})
        with patch.object(AgentAService, 'build', side_effect=failure):
            response = self.client.post('/api/rules/agenta/generate/', {'rule_text': '示例规则'}, format='json')
        self.assertEqual(response.status_code, 422)
        self.assertFalse(response.data['result']['validation']['valid'])

    def test_save_cannot_enable_syntactically_invalid_generated_code(self):
        rule = Rule.objects.create(rule_id='compile-save', drug_name='项目', description='示例', status=False)
        response = self.client.patch(f'/api/rules/{rule.pk}/',
                                    {'rule_code': TRUNCATED_CODE, 'enabled': True}, format='json')
        self.assertEqual(response.status_code, 400)
        rule.refresh_from_db()
        self.assertFalse(rule.status)
        self.assertEqual(rule.rule_code, '')

    def test_import_cannot_write_syntactically_invalid_generated_code(self):
        response = self.client.post('/api/rules/agenta/import/', {
            'ruleId': 'compile-import', 'drugName': '项目', 'description': '示例',
            'type': '重复收费', 'status': True, 'ruleCode': TRUNCATED_CODE,
        }, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Rule.objects.filter(rule_id='compile-import').exists())
