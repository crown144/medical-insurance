import sqlite3
from contextlib import closing
from datetime import date
from io import StringIO

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from .hainan_rules import (
    HAINAN_SQL_RULES,
    READMISSION_RULE_NAME,
    UNMATCHED_DRUG_SALE_RULE_NAME,
)
from .models import SQLRule
from .services import render_query_sql


class HainanSQLRuleSeedTests(TestCase):
    def test_seed_is_idempotent_and_preserves_existing_edits(self):
        call_command('seed_hainan_sql_rules', stdout=StringIO())

        self.assertEqual(SQLRule.objects.count(), 2)
        for name, fields in HAINAN_SQL_RULES.items():
            self.assertEqual(SQLRule.objects.get(rule_name=name).sql_content, fields['sql_content'])

        rule = SQLRule.objects.get(rule_name=READMISSION_RULE_NAME)
        rule.remark = '手工备注'
        rule.save(update_fields=['remark'])
        call_command('seed_hainan_sql_rules', stdout=StringIO())

        self.assertEqual(SQLRule.objects.count(), 2)
        rule.refresh_from_db()
        self.assertEqual(rule.remark, '手工备注')


class HainanSQLRuleQueryTests(SimpleTestCase):
    def test_readmission_uses_calendar_days_and_exclusive_end_date(self):
        def datediff(later, earlier):
            return (date.fromisoformat(later[:10]) - date.fromisoformat(earlier[:10])).days

        query = HAINAN_SQL_RULES[READMISSION_RULE_NAME]['sql_content']
        with closing(sqlite3.connect(':memory:')) as db:
            db.row_factory = sqlite3.Row
            db.create_function('DATEDIFF', 2, datediff)
            db.execute(
                'CREATE TABLE mdtrt_d (ipt_otp_no, certno, adm_time, dscg_time, '
                'adm_way_code, fixmedins_code, fixmedins_name, otp_wm_diag, '
                'otp_wm_diag_dise_code, vali_flag)'
            )
            db.executemany(
                'INSERT INTO mdtrt_d VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [
                    ('A', 'id1', '2026-11-01 23:59:00', '2026-11-08 10:00:00', '1',
                     'h1', '医院', '诊断', 'A01.1', '0'),
                    ('B', 'id1', '2026-11-15 00:00:00', '2026-11-18 10:00:00', '1',
                     'h1', '医院', '诊断', 'A01.2', '0'),
                    ('C', 'id1', '2026-11-16 00:00:00', '2026-11-18 10:00:00', '1',
                     'h1', '医院', '诊断', 'A01.3', '0'),
                    ('D', 'id1', '2026-11-13 00:00:00', '2026-11-18 10:00:00', '2',
                     'h1', '医院', '诊断', 'A01.4', '0'),
                ],
            )
            records = db.execute(render_query_sql(query, '2026-11-15', '2026-11-17')).fetchall()
            self.assertEqual(
                [(row['FIRST_INHOS_NO'], row['SECOND_INHOS_NO'], row['DAYS']) for row in records],
                [('A', 'B', 14)],
            )
            self.assertEqual(
                db.execute(render_query_sql(query, '2026-11-12', '2026-11-15')).fetchall(),
                [],
            )

    def test_unmatched_sales_compare_net_quantity_and_keep_empty_sale_columns(self):
        query = HAINAN_SQL_RULES[UNMATCHED_DRUG_SALE_RULE_NAME]['sql_content']
        with closing(sqlite3.connect(':memory:')) as db:
            db.row_factory = sqlite3.Row
            db.execute(
                'CREATE TABLE fee_list_d (setl_id, psn_no, rx_drord_no, med_list_codg, '
                'hilist_code, hilist_name, medins_list_name, spec, cnt, pric, vali_flag, list_type)'
            )
            db.execute(
                'CREATE TABLE trns_sell (setl_id, psn_no, rxno, prod_code, sell_type, '
                'sel_retn_cnt, finl_trns_pric, invd_flag, trns_data_souc)'
            )
            db.executemany(
                'INSERT INTO fee_list_d VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [
                    ('bill', 'person', 'rx', code, code, '药品', '院内药名', '规格', cnt, price, '1', flag)
                    for code, cnt, price, flag in [
                        ('matched', 1, 12, '1'),
                        ('returned', 1, 10, '1'),
                        ('returned', 3, 14, '1'),
                        ('missing', 1, 12, '1'),
                        ('not_drug', 1, 12, '2'),
                    ]
                ],
            )
            db.executemany(
                'INSERT INTO trns_sell VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [
                    ('bill', 'person', 'rx', 'matched', '1', 2, 12, '0', '1'),
                    ('bill', 'person', 'rx', 'matched', '2', 1, 12, '0', '1'),
                    ('bill', 'person', 'rx', 'returned', '1', 1, 12, '0', '1'),
                    ('bill', 'person', 'rx', 'returned', '2', 1, 12, '0', '1'),
                    ('bill', 'person', 'rx', 'missing', '1', 1, 12, '1', '1'),
                    ('bill', 'person', 'other_rx', 'missing', '1', 1, 12, '0', '1'),
                ],
            )
            records = db.execute(render_query_sql(query, '2026-11-15', '2026-11-17')).fetchall()

        rows_by_code = {row['hilist_code']: row for row in records}
        self.assertEqual(set(rows_by_code), {'returned', 'missing'})
        self.assertEqual(rows_by_code['returned']['settle_cnt'], 4)
        self.assertEqual(rows_by_code['returned']['settle_price'], 12)
        for row in records:
            self.assertIsNone(row['actual_prod_code'])
            self.assertIsNone(row['actual_cnt'])
            self.assertIsNone(row['actual_price'])
            self.assertEqual(row['abnormal_reason'], '医保结算药品未在销售记录中找到对应记录')
