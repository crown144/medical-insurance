from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APITestCase

from accounts.auth import build_access_token
from accounts.models import AccountProfile
from sql_analysis.hainan_rules import HAINAN_SQL_RULES, UNMATCHED_DRUG_SALE_RULE_NAME
from sql_analysis.models import SQLRule
from tasks.models import Task

from .models import Rule
from .services.sql_dependencies import inspect_sql_dependencies


class RuleExportTests(APITestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username='audit-export')
        AccountProfile.objects.create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {build_access_token(user)}')
        self.path = reverse('rule-export')

    def test_all_rules_export_preserves_status_and_resolves_data_sources(self):
        Rule.objects.create(
            rule_id='fee-audit', drug_name='收费审核', description='核对收费金额',
            status=False, type='超标准收费', match_field='收费项目代码', match_value='fee',
            rule_code="""raise AssertionError('export must never execute saved code')
def execute_rule(ctx):
    rows = get_val(ctx, 'charges', [])
    for row in rows:
        required_field = 'amount'
        if row.get(required_field):
            break
    return ctx.get('患者信息', {}).get('性别')
""",
        )
        Rule.objects.create(
            rule_id='drug-limit', drug_name='甘草酸二铵', description='限 AST 或 ALT 大于 120U/L 的患者',
            logic_expression="fieldMatch(data, ['诊断.诊断名称'], '肝病')",
            type='超限定用药', status=True,
        )
        Rule.objects.create(rule_id='hidden', drug_name='已删除', is_deleted=True)
        sql_rule = HAINAN_SQL_RULES[UNMATCHED_DRUG_SALE_RULE_NAME]
        SQLRule.objects.create(rule_name=UNMATCHED_DRUG_SALE_RULE_NAME, **sql_rule)

        response = self.client.get(self.path, {'page_size': 1, 'status': 'true', 'search': 'no-match'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Disposition'], 'attachment; filename="audit-rules.json"')
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        payload = response.json()
        self.assertEqual(payload['scope'], {'kind': 'all_rules'})
        self.assertEqual(payload['summary']['audit_rules'], 2)
        self.assertEqual(payload['summary']['enabled_without_code'], 1)
        self.assertEqual(payload['summary']['sql_rules'], 1)
        drug, fee = payload['rules']
        self.assertEqual(drug['ruleId'], 'drug-limit')
        self.assertEqual(drug['execution_status'], 'no_code')
        drug_dependencies = {path['path']: path['evidence'] for path in drug['dependencies']}
        self.assertEqual(drug_dependencies['检验报告.@AST结果'], 'description')
        self.assertEqual(drug_dependencies['诊断.诊断名称'], 'legacy_expression')
        self.assertIn(['检验报告.@AST结果', '检验报告.@ALT结果'], drug['alternative_paths'])
        self.assertEqual(fee['ruleId'], 'fee-audit')
        self.assertFalse(fee['enabled'])
        self.assertEqual(fee['execution_status'], 'code_present')
        self.assertIn('raise AssertionError', fee['rule_code'])
        dependencies = {path['path']: path for path in fee['dependencies']}
        self.assertEqual(dependencies['charges.amount']['evidence'], 'code')
        self.assertEqual(dependencies['charges.amount']['sources'][0]['json_paths'], ['收费报告.项目费用'])
        self.assertEqual(dependencies['charges.amount']['sources'][1]['columns'], ['ITM_FEE'])
        self.assertIn('医保信息.性别', dependencies['患者信息.性别']['sources'][0]['json_paths'])
        self.assertEqual(dependencies['收费报告.收费项目代码']['evidence'], 'configuration')
        sql_dependencies = {item['table']: item['columns'] for item in payload['sql_rules'][0]['dependencies']}
        self.assertEqual(set(sql_dependencies), {'fee_list_d', 'trns_sell'})
        self.assertIn('rx_drord_no', sql_dependencies['fee_list_d'])
        self.assertIn('prod_code', sql_dependencies['trns_sell'])

    def test_task_scope_exports_linked_rules_without_fetching_cases(self):
        allowed = Rule.objects.create(rule_id='selected', type='其他', rule_code='def execute_rule(ctx): pass')
        outside_schema = Rule.objects.create(rule_id='linked-but-other-type', type='超限定用药', rule_code='bad code')
        deleted = Rule.objects.create(rule_id='hidden', is_deleted=True)
        Rule.objects.create(rule_id='unlinked', type='其他')
        task = Task.objects.create(
            pk=37, name='规则核查', hospitalization_ids=['not-exported'],
            selected_schemas=['其他类型'], data_source=Task.DataSource.HAINAN_EMR,
        )
        task.rules.add(allowed, outside_schema, deleted)

        response = self.client.get(self.path, {'task_id': 37})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Disposition'], 'attachment; filename="audit-rules-task-37.json"')
        self.assertNotIn(b'not-exported', response.content)
        payload = response.json()
        self.assertEqual(payload['scope']['task_id'], 37)
        self.assertEqual(payload['scope']['data_source'], 'hainan_emr')
        self.assertEqual(payload['sql_rules'], [])
        self.assertEqual(payload['summary']['selected_for_task'], 1)
        self.assertEqual([(row['ruleId'], row['selected_for_task']) for row in payload['rules']],
                         [('linked-but-other-type', False), ('selected', True)])
        self.assertEqual(payload['rules'][0]['execution_status'], 'invalid_code')
        self.assertEqual(payload['rules'][0]['code_diagnostics'][0]['error_type'], 'SyntaxError')
        self.assertTrue(payload['rules'][0]['code_diagnostics'][0]['line'])
        self.assertTrue(payload['rules'][0]['code_diagnostics'][0]['snippet'])

    def test_invalid_missing_and_unauthenticated_requests(self):
        self.assertEqual(self.client.get(self.path, {'task_id': 'invalid'}).status_code, 400)
        self.assertEqual(self.client.get(self.path, {'task_id': 37}).status_code, 404)
        self.client.credentials()
        self.assertEqual(self.client.get(self.path).status_code, 401)

    def test_sql_analysis_marks_cte_columns_without_treating_cte_as_source_table(self):
        analysis = inspect_sql_dependencies(
            'WITH scoped AS (SELECT id, hospital_id FROM ops.visits WHERE amount > 1) '
            'SELECT s.id FROM scoped s JOIN master.hospitals h ON s.hospital_id = h.id'
        )
        self.assertEqual({item['table']: item['columns'] for item in analysis['dependencies']},
                         {'master.hospitals': ['id'], 'ops.visits': ['amount', 'hospital_id', 'id']})
        self.assertIn('s.hospital_id', analysis['unresolved_columns'])
