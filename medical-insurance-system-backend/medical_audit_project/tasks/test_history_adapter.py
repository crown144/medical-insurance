"""Synthetic history lookups. No real EMR connections or patient data."""

from datetime import datetime
import json
import re
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import OperationalError

from data_adapter import emr_db


def _mysql_extract(raw, *paths):
    # SQLite lacks MySQL's array wildcard and omission of unmatched paths.
    doc = json.loads(raw)
    found = []
    for path in paths:
        parts = re.findall(r'"([^"]+)"', path)
        section = doc if len(parts) == 1 else doc.get(parts[0])
        if '[*]' in path:
            rows = section if isinstance(section, list) else []
        else:
            rows = [section]
        found.extend(row[parts[-1]] for row in rows if isinstance(row, dict) and parts[-1] in row)
    return json.dumps(found) if found else None


class HistoryAdapterTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 10, 1)
        self.end = datetime(2026, 11, 1)
        self.org = "site'1"
        self.patient = 'site|P001'
        self.cert = 'certificate-1'
        self.statements = []
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        with engine.begin() as db:
            db.connection.driver_connection.create_function('JSON_EXTRACT', -1, _mysql_extract)
            db.execute(text('CREATE TABLE record_store_medicalrecordexport '
                            '(mdc_org_cd TEXT, inhos_no TEXT, dscg_tm DATETIME, json_content TEXT)'))

        @event.listens_for(engine, 'before_cursor_execute')
        def capture(_conn, _cursor, sql, params, ctx, _many):
            if sql.startswith('SELECT'):
                self.statements.append((sql, params, ctx.execution_options.get('stream_results')))

        self.engine = engine
        stub = patch.object(emr_db, '_emr_connection', side_effect=lambda **_: engine.connect())
        self.connect = stub.start()
        self.addCleanup(stub.stop)

    def insert(self, *visits):
        with self.engine.begin() as db:
            db.execute(
                text('INSERT INTO record_store_medicalrecordexport VALUES (:org, :number, :end, :raw)'),
                [dict(org=org, number=number, end=end, raw=raw if isinstance(raw, str) else json.dumps(raw))
                 for org, number, end, raw in visits],
            )

    def test_exact_scope_separate_namespaces_and_all_matching_versions(self):
        obj = {'基本信息': {'患者ID': self.patient}, '病历文书': [{'内容': '测试'}]}
        self.insert(
            (self.org, "A'1", self.start, obj),
            (self.org, "A'1", self.start, {'患者信息': [{'患者编号': self.patient}]}),
            (self.org, "A'1", self.start, '{broken'),
            (self.org, 'B', self.start, {'医保信息': [{}, {'患者身份证号': self.cert}]}),
            (self.org, 'C', self.start, {'CERT_NO': self.cert}),
            (self.org, 'D', self.start, {'基本信息': [{'患者Id': ' ' + self.patient + ' '}]}),
            (self.org, 'wrong-id', self.start, {'患者ID': self.cert, 'certno': self.patient}),
            (self.org, 'suffix', self.start, {'患者ID': 'P001'}),
            (self.org, 'late', self.end, obj),
            (self.org, 'early', datetime(2026, 9, 30), obj),
            (self.org, 'unknown', None, obj),
            ('other', "A'1", self.start, obj),
        )
        result = list(emr_db.iter_hainan_history(
            self.org, self.start, self.end, [self.patient], [self.cert],
        ))
        self.assertCountEqual([key for key, _ in result], ["A'1"] * 2 + ['B', 'C', 'D'])
        self.assertIn(("A'1", obj), result)
        self.assertNotIn(("A'1", None), result)
        self.assertEqual(len(self.statements), 2)
        self.assertIn('JSON_EXTRACT', self.statements[0][0])
        self.assertIn('inhos_no IN', self.statements[1][0])
        self.assertIn("A'1", self.statements[1][1])
        self.assertNotIn('suffix', self.statements[1][1])
        for sql, params, streaming in self.statements:
            self.assertTrue(streaming)
            self.assertIn(self.org, params)
            self.assertIn(self.start, params)
            self.assertIn(self.end, params)
            for secret in (self.org, "A'1", self.patient, self.cert, 'dss_nm', 'LIMIT'):
                self.assertNotIn(secret, sql)

    def test_open_start_and_undated_keep_the_same_org_scope(self):
        obj = {'病案首页': [{'证件号码': self.cert}]}
        self.insert(
            (self.org, 'A', None, obj), ('elsewhere', 'B', None, obj),
            (self.org, 'C', datetime(2025, 10, 2), obj), (self.org, 'D', self.end, obj),
        )
        rows = emr_db.iter_hainan_history(self.org, None, self.end, [], [self.cert], include_undated=True)
        self.assertCountEqual([key for key, _ in rows], ['A', 'C'])
        self.assertNotIn('dscg_tm >=', self.statements[0][0])

    def test_skip_preloaded_visits_and_normalize_only_certificate_check_digit(self):
        lower = '0' * 17 + 'x'
        self.insert(
            (self.org, 'known', self.start, {'患者ID': self.patient}),
            (self.org, 'cert', self.start, {'医保信息': [{'身份证号': lower}]}),
            (self.org, 'cert-upper', self.start, {'certno': lower.upper()}),
            (self.org, 'patient', self.start, {'患者ID': lower}),
            (self.org, 'suffix', self.start, {'证件号': 'otherx'}),
        )
        for target in (lower, lower.upper()):
            with self.subTest(target=target):
                rows = emr_db.iter_hainan_history(
                    self.org, None, self.end, [self.patient, lower.upper()], [target, 'otherX'],
                    exclude_ids={'known'},
                )
                self.assertCountEqual([key for key, _ in rows], ['cert', 'cert-upper'])
                self.assertNotIn('known', self.statements[-1][1])

    def test_unreadable_visit_not_reported_once_per_broken_copy(self):
        obj = {'患者ID': self.patient, 'error': 'invalid'}
        self.insert((self.org, 'A', self.start, obj), (self.org, 'A', self.start, obj))
        rows = emr_db.iter_hainan_history(self.org, None, self.end, [self.patient], [])
        self.assertEqual(list(rows), [('A', None)])

    def test_no_preview_limit_or_single_visit_queries(self):
        obj = {'就诊信息': {'患者id': self.patient}}
        self.insert(*[(self.org, str(i), self.start, obj) for i in range(503)])
        rows = emr_db.iter_hainan_history(self.org, self.start, self.end, [self.patient], [])
        self.assertEqual(len({key for key, _ in rows}), 503)
        self.assertEqual(len(self.statements), 7)

    def test_no_keys_or_other_people_do_not_load_full_documents(self):
        self.assertEqual(list(emr_db.iter_hainan_history(self.org, None, self.end, [''], [])), [])
        self.connect.assert_not_called()
        self.insert((self.org, 'A', self.start, {'患者ID': 'someone-else'}))
        self.assertEqual(list(emr_db.iter_hainan_history(self.org, None, self.end, [self.patient], [])), [])
        self.assertEqual(len(self.statements), 1)

    def test_connection_and_unsupported_json_fail_closed_without_sensitive_details(self):
        for error in (OSError('private'), OperationalError('private', (), Exception(1305, 'private'))):
            self.connect.side_effect = error
            with self.assertRaises(emr_db.HainanEmrError) as caught:
                list(emr_db.iter_hainan_history(self.org, None, self.end, [self.patient], []))
            self.assertNotIn('private', str(caught.exception))
        self.assertIn('JSON', str(caught.exception))
