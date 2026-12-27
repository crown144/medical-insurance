"""Use synthetic, task-scoped records. Neither suite opens a database."""

from unittest.mock import patch

from django.test import SimpleTestCase
from pymysql.err import ProgrammingError

from engine import split_admission as split
from engine.over_standard_v2 import execute_db_rules
from rules.models import Rule

from .test_split_admission import visit


def emr(key, day, *, patient='org|P001', code='A01.1', name='测试诊断'):
    date = f'2026-11-{day:02}'
    return {
        '基本信息': {
            '患者ID': patient, '医疗机构代码': 'org', '住院流水号': key,
            '入院日期': date, '出院日期': date,
        },
        '病案首页': [{
            '入院时间': date + ' 08:00:00', '出院时间': date + ' 18:00:00', '入院途径': '门诊',
        }],
        '主要ICD10编码': {'code': code, 'name': name},
    }


def diagnosis(code, name, *, primary='1', kind='出院诊断'):
    return {'ICD编码': code, '诊断名称': name, '主诊断标志': primary, '诊断类型名称': kind}


def evaluate(context, code):
    """Run the real rule with task-style error reporting and an unsaved rule."""
    rule = Rule(rule_id=split.SPLIT_RULE_ID, type=split.SPLIT_TYPE, rule_code=code)

    def fail(_rule, reason):
        raise AssertionError(reason)

    return execute_db_rules(context, split.SPLIT_TYPE, [rule], on_error=fail)


class HainanSplitSourceTests(SimpleTestCase):
    def setUp(self):
        # Even incomplete exports must stay local. Guard the old entry points
        # and the connection factories in case an import is changed later.
        for target in ('data_adapter.emr_db.hainan_emr_cursor', 'engine.split_admission.source_medical_cursor',
                       'data_adapter.emr_db.create_engine', 'sql_analysis.services.pymysql.connect'):
            stub = patch(target)
            factory = stub.start()
            self.addCleanup(stub.stop)
            self.addCleanup(factory.assert_not_called)

    def resolve(self, cases):
        snapshots = {key: split.split_fields(record, 'org', hainan=True) for key, record in cases.items()}
        issues, candidates, seen = {}, [], []
        for key, error, contexts in split.split_contexts(snapshots, 'org', hainan=True):
            seen.append(key)
            if error:
                issues[key] = error
            candidates.extend(contexts)
        self.assertCountEqual(seen, cases.keys())
        self.assertNotIn('mdtrt_d', str(issues))
        for secret in ('P001', 'P002', 'testPatient', 'anotherPatient'):
            self.assertNotIn(secret, str((issues, candidates)))
        return issues, candidates

    def hits(self, first, second):
        issues, contexts = self.resolve({'B': second, 'A': first})
        self.assertFalse(issues)
        self.assertEqual(len(contexts), 1)
        result = evaluate(contexts[0], split.HAINAN_SPLIT_RULE_CODE)
        self.assertNotIn('P001', str(result))
        self.assertNotIn('testPatient', str(result))
        return [item['item']['hospitalization_ids'] for item in result]

    def assert_incomplete(self, second, first=None):
        issues, pairs = self.resolve({'A': first or emr('A', 1), 'B': second})
        self.assertIn('B', issues)
        self.assertFalse(pairs)

    def test_three_primary_discharge_sources_and_non_adjacent_pairs(self):
        a, b, c = emr('A', 1), emr('B', 3), emr('C', 5)
        del b['主要ICD10编码'], c['主要ICD10编码']
        b['诊断信息'] = [
            diagnosis('B01', '次要诊断', primary='0'),
            diagnosis('B02', '入院诊断', kind='入院诊断'),
            diagnosis('A01.2', '测试诊断'),
        ]
        c['病案首页诊断信息'] = [{'出院主要诊断编码': 'A01.3', '出院主要诊断名称': '测试诊断'}]
        a['基本信息'].update(门诊西医诊断='无关门诊诊断', 门诊西医诊断编码='Z01')
        issues, contexts = self.resolve({'C': c, 'B': b, 'A': a})
        self.assertFalse(issues)
        hits = [hit['item']['hospitalization_ids'] for ctx in contexts
                for hit in evaluate(ctx, split.HAINAN_SPLIT_RULE_CODE)]
        self.assertCountEqual(hits, [['A', 'B'], ['A', 'C'], ['B', 'C']])

    def test_outpatient_admission_and_secondary_diagnoses_cannot_replace_missing_primary(self):
        b = emr('B', 3)
        del b['主要ICD10编码']
        b['基本信息'].update(门诊西医诊断='测试诊断', 门诊西医诊断编码='A01.1')
        b['诊断信息'] = [diagnosis('A01.1', '测试诊断', primary='0'),
                       diagnosis('A01.1', '测试诊断', kind='入院诊断')]
        self.assert_incomplete(b)

    def test_incomplete_or_conflicting_diagnoses_are_not_paired(self):
        for partial in ({'code': 'A01.1'}, {'name': '测试诊断'}, {'code': 'xxx', 'name': '测试诊断'}):
            with self.subTest(partial=partial):
                b = emr('B', 3)
                b['主要ICD10编码'] = partial
                self.assert_incomplete(b)
        b = emr('B', 3)
        b['诊断信息'] = [diagnosis('B02.2', '冲突诊断')]
        self.assert_incomplete(b)

    def test_match_requires_both_discharge_name_and_icd_prefix(self):
        self.assertEqual(self.hits(emr('A', 1), emr('B', 3, code='A01.9')), [['A', 'B']])
        self.assertFalse(self.hits(emr('A', 1), emr('B', 3, code='A02.1')))
        self.assertFalse(self.hits(emr('A', 1), emr('B', 3, name='不同诊断')))

    def test_calendar_day_limit_and_discharge_order(self):
        self.assertEqual(self.hits(emr('A', 1), emr('B', 15)), [['A', 'B']])
        self.assertFalse(self.hits(emr('A', 1), emr('B', 16)))
        a, b = emr('A', 1), emr('B', 3)
        a['基本信息']['出院日期'] = '2026-11-03'
        a['病案首页'][0]['出院时间'] = '2026-11-03 08:00:00'
        self.assertFalse(self.hits(a, b))
        del a['病案首页'][0]['出院时间']
        self.assert_incomplete(b, first=a)

    def test_same_day_readmission_without_admission_time_is_inconclusive(self):
        a, b = emr('A', 1), emr('B', 3)
        a['基本信息']['出院日期'] = '2026-11-03'
        a['病案首页'][0]['出院时间'] = '2026-11-03 01:00:00'
        del b['病案首页'][0]['入院时间']
        self.assert_incomplete(b, first=a)

    def test_text_route_is_not_invented_numeric_code_and_explicit_exclusions_still_apply(self):
        a, b = emr('A', 1), emr('B', 3)
        _, contexts = self.resolve({'A': a, 'B': b})
        self.assertEqual(contexts[0]['本次住院']['入院途径'], '门诊')
        self.assertFalse(str(contexts[0]['本次住院'].get('入院方式', '')).isdigit())
        self.assertEqual(self.hits(a, b), [['A', 'B']])
        b['病案首页'][0]['入院途径代码'] = '2'
        self.assertFalse(self.hits(a, b))
        for target in ('A', 'B'):
            with self.subTest(invalid=target):
                cases = {'A': emr('A', 1), 'B': emr('B', 3)}
                cases[target]['基本信息']['有效标志'] = '1'
                self.assertFalse(self.hits(cases['A'], cases['B']))

    def test_diagnosis_exclusions(self):
        for overrides in ({'code': 'C12.3'}, {'code': 'N18.1'}, {'name': '测试肿瘤'},
                          {'name': '白血病'}, {'name': '新生儿'}, {'name': '高危儿'}):
            with self.subTest(overrides=overrides):
                self.assertFalse(self.hits(emr('A', 1, **overrides), emr('B', 3, **overrides)))

    def test_patient_identity_fallback_and_conflict(self):
        a, b = emr('A', 1), emr('B', 3)
        for case in (a, b):
            del case['基本信息']['患者ID']
            case['医保信息'] = [{'证件号': 'testPatient'}]
        self.assertEqual(self.hits(a, b), [['A', 'B']])
        for case in (a, b):
            case['基本信息']['患者ID'] = 'org|P001'
        b['医保信息'][0]['证件号'] = 'anotherPatient'
        issues, pairs = self.resolve({'A': a, 'B': b})
        self.assertTrue(issues)
        self.assertFalse(pairs)

    def test_patient_id_and_certificate_are_separate_without_verified_link(self):
        a, b = emr('A', 1, patient='testPatient'), emr('B', 3)
        del b['基本信息']['患者ID']
        b['医保信息'] = [{'证件号': 'testPatient'}]
        _, pairs = self.resolve({'A': a, 'B': b})
        self.assertFalse(pairs)
        a['基本信息']['患者ID'] = 'org|P001'
        a['医保信息'] = [{'证件号': 'testPatient'}]
        self.assertEqual(self.hits(a, b), [['A', 'B']])

    def test_organization_prefix_does_not_turn_placeholders_into_patient_ids(self):
        for suffix in ('未知', '不详', 'null', '-', 'N/A', 'xxx', '0000'):
            with self.subTest(suffix=suffix):
                patient = 'org|' + suffix
                issues, pairs = self.resolve({
                    'A': emr('A', 1, patient=patient), 'B': emr('B', 3, patient=patient),
                })
                self.assertEqual(set(issues), {'A', 'B'})
                self.assertFalse(pairs)

    def test_distinct_patients_and_shared_placeholders_never_form_pairs(self):
        self.assertEqual(self.resolve({'A': emr('A', 1), 'B': emr('B', 3, patient='org|P002')}), ({}, []))
        for placeholder in ('', '***', 'xxx', '未提供', '0.0', '1.234E+17', '无证件'):
            with self.subTest(placeholder=placeholder):
                cases = {'A': emr('A', 1, patient=placeholder), 'B': emr('B', 3, patient=placeholder)}
                for case in cases.values():
                    case['基本信息']['证件号'] = placeholder
                issues, pairs = self.resolve(cases)
                self.assertEqual(set(issues), {'A', 'B'})
                self.assertFalse(pairs)

    def test_conflicting_export_identity_facility_or_dates(self):
        for field, value in (('医疗机构代码', 'elsewhere'), ('住院流水号', 'wrongVisit'),
                             ('入院日期', '2026-11-02'), ('出院日期', '2026-11-04')):
            with self.subTest(field=field):
                b = emr('B', 3)
                b['基本信息'][field] = value
                self.assert_incomplete(b)
        b = emr('B', 3)
        b['病案首页'][0]['出院时间'] = '2026-11-03 07:00:00'
        self.assert_incomplete(b)

    def test_missing_dates_report_issues_without_database_fallback(self):
        for direction in ('入院', '出院'):
            with self.subTest(direction=direction):
                b = emr('B', 3)
                del b['基本信息'][direction + '日期'], b['病案首页'][0][direction + '时间']
                self.assert_incomplete(b)


class LegacySplitSourceTests(SimpleTestCase):
    @patch('data_adapter.emr_db.hainan_emr_cursor')
    @patch('engine.split_admission.source_medical_cursor')
    def test_legacy_uses_explicit_insurance_number_and_retains_export_key(self, source, hainan):
        cursor = source.return_value.__enter__.return_value
        cursor.fetchall.return_value = [('0007', *visit(3).values())]
        snapshots = {
            'A': split.split_fields(visit(1), 'org'),
            'B': split.split_fields({'IPT_OTP_NO': '0007', '住院流水号': 'B', '证件号': 'testPatient'}, 'org'),
        }
        outcomes = {key: (error, list(pairs)) for key, error, pairs in split.split_contexts(snapshots, 'org')}
        self.assertEqual(cursor.execute.call_args.args[1], ['org', '0007'])
        self.assertIsNone(outcomes['B'][0])
        context, = outcomes['B'][1]
        hit, = evaluate(context, split.SPLIT_RULE_CODE)
        self.assertEqual(hit['item']['hospitalization_ids'], ['A', 'B'])
        hainan.assert_not_called()

    @patch('data_adapter.emr_db.hainan_emr_cursor')
    @patch('engine.split_admission.source_medical_cursor')
    def test_legacy_compatible_columns_and_missing_visit_stay_in_legacy(self, source, hainan):
        cursor = source.return_value.__enter__.return_value
        cursor.execute.side_effect = [ProgrammingError(1054, "'adm_time'"), None, None, None]
        columns = ('ipt_otp_no', 'certno', 'fixmedins_code', 'adm_tm', 'dscg_tm',
                   'adm_way_code', 'otp_wm_diag', 'vali_flag', 'unrelated_column')
        cursor.fetchall.side_effect = [[(key,) for key in columns], [
            ('B', *visit(3, otp_wm_diag_dise_code=None).values())]]
        snapshots = {
            'A': split.split_fields(visit(1), 'org'),
            'B': split.split_fields({'门急诊西医诊断编码': 'A01.1'}, 'org'),
            'C': split.split_fields({}, 'org'),
        }
        outcomes = {key: (error, list(pairs)) for key, error, pairs in split.split_contexts(snapshots, 'org')}
        sql, params = cursor.execute.call_args.args
        self.assertIn('adm_tm, dscg_tm', sql)
        self.assertNotIn('unrelated_column', sql)
        self.assertEqual(params, ['org', 'B', 'C'])
        self.assertIsNone(outcomes['B'][0])
        self.assertTrue(outcomes['C'][0])
        self.assertFalse(outcomes['C'][1])
        hainan.assert_not_called()
