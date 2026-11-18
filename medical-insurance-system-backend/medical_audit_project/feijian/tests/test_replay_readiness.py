from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from feijian.services import alignment, replay_readiness


class ReplayReadinessTests(SimpleTestCase):
    def test_bilingual_alias_selects_one_specific_rule_not_a_category(self):
        record = SimpleNamespace(
            issue_category='Restricted Medication Use',
            issue_description='Entecavir Oral Solution requires an indicated diagnosis.',
        )
        target = SimpleNamespace(
            status=True, rule_code='def execute_rule(ctx): pass',
            drug_name='恩替卡韦口服溶液', type='超限定用药', description='',
        )
        other = SimpleNamespace(
            status=True, rule_code='def execute_rule(ctx): pass',
            drug_name='艾普拉唑', type='超限定用药', description='',
        )
        self.assertEqual(replay_readiness.executable_rules_for_record(record, [target, other]), [target])

    def test_preflight_separates_case_and_rule_unavailability(self):
        records = [
            SimpleNamespace(id=1, hospitalization_no='CASE-READY'),
            SimpleNamespace(id=2, hospitalization_no='CASE-MISSING'),
            SimpleNamespace(id=3, hospitalization_no='RULE-MISSING'),
            SimpleNamespace(id=4, hospitalization_no='BOTH-MISSING'),
        ]
        available_cases = {'CASE-READY', 'RULE-MISSING'}

        def rules_for(record, _rules):
            return [] if record.id in {3, 4} else [SimpleNamespace(id=99)]

        with patch.object(replay_readiness, 'demo_case_available', side_effect=lambda case: case in available_cases), patch.object(
            replay_readiness, 'executable_rules_for_record', side_effect=rules_for
        ):
            checks = replay_readiness.assess_replay_readiness(records, [])

        self.assertEqual([check.status for check in checks], [
            replay_readiness.READY,
            replay_readiness.CASE_UNAVAILABLE,
            replay_readiness.RULE_UNAVAILABLE,
            replay_readiness.CASE_AND_RULE_UNAVAILABLE,
        ])
        self.assertEqual(replay_readiness.readiness_summary(checks), {
            'historicalRecords': 4, 'ready': 1, 'unavailable': 3,
        })

    def test_not_evaluated_is_excluded_from_comparable_alignment_rate(self):
        items = [
            {'feijianRecordId': 1, 'matchStatus': alignment.MATCHED},
            {'feijianRecordId': 2, 'matchStatus': alignment.DISAGREEMENT},
            {'feijianRecordId': 3, 'matchStatus': alignment.NOT_EVALUATED},
            {'feijianRecordId': None, 'matchStatus': alignment.SYSTEM_ONLY},
        ]
        summary = alignment._build_summary(items)
        self.assertEqual(summary['total'], 3)
        self.assertEqual(summary['matched'], 1)
        self.assertEqual(summary['disagreement'], 1)
        self.assertEqual(summary['notEvaluated'], 1)
        self.assertEqual(summary['alignmentRate'], 50.0)
