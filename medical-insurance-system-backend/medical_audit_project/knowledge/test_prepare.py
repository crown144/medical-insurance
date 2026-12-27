from io import StringIO
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from pricings.models import StandardChargeItem
from rules.models import MedicalCode

from .bootstrap import prepare_kingbase
from .catalog import NOT_LISTED, make_record, serialize
from .models import CatalogSeed, KnowledgeRecord


def prepare():
    output = StringIO()
    call_command('prepare_knowledge', stdout=output)
    return output.getvalue()


class DirectoryTests(TestCase):
    @patch('knowledge.management.commands.prepare_knowledge.BATCH_SIZE', 1)
    def test_copy_is_paginated_and_preserves_source_semantics(self):
        for code in ('001', '002'):
            StandardChargeItem.objects.create(
                charge_code=code, insurance_code='YB001', item_name='检查',
                price_2024=100, description_2024='项目说明', unit='次',
            )
        MedicalCode.objects.create(code='A', name='葡萄糖')
        MedicalCode.objects.create(code='B', name=NOT_LISTED)
        self.assertIn('KNOWLEDGE_READY', prepare())
        self.assertEqual(dict(CatalogSeed.objects.values_list('kind', 'total')), {'items': 2, 'drugs': 2})
        rows = KnowledgeRecord.objects.filter(kind='items').order_by('identity')
        first, second = map(serialize, rows)
        self.assertEqual((first['code'], second['code']), ('YB001', 'YB001'))
        self.assertEqual((first['chargeCode'], second['chargeCode']), ('001', '002'))
        self.assertEqual(first['source'], '标准收费项目')
        self.assertEqual((first['unit'], first['description']), ('次', '项目说明'))
        self.assertEqual((first['price1'], first['price2'], first['price3']), ('', '', ''))
        drugs = KnowledgeRecord.objects.filter(kind='drugs').order_by('identity')
        listed, unlisted = map(serialize, drugs)
        self.assertEqual(listed['insuranceName'], '葡萄糖')
        self.assertEqual(listed['regName'], '')
        self.assertEqual(unlisted['insuranceName'], '')
        self.assertEqual(unlisted['insuranceRemark'], NOT_LISTED)

    def test_empty_source_retried_then_edits_and_deletions_preserved(self):
        prepare()
        self.assertFalse(CatalogSeed.objects.exists())
        MedicalCode.objects.create(code='A', name='葡萄糖')
        MedicalCode.objects.create(code='B', name='氯化钠')
        prepare()
        self.assertEqual(KnowledgeRecord.objects.count(), 2)
        KnowledgeRecord.objects.filter(identity='A').delete()
        KnowledgeRecord.objects.filter(identity='B').update(source='管理员修改')
        prepare()
        self.assertEqual(KnowledgeRecord.objects.get().source, '管理员修改')
        KnowledgeRecord.objects.all().delete()
        prepare()
        self.assertFalse(KnowledgeRecord.objects.exists())
        self.assertEqual(MedicalCode.objects.count(), 2)

    def test_preexisting_knowledge_and_invalid_rows(self):
        make_record('drugs', {'drugCode': 'A', 'regName': '自定义'}, '手工录入').save()
        MedicalCode.objects.create(code='A', name='目录名称')
        MedicalCode.objects.create(code='B', name='  ')
        MedicalCode.objects.create(code='C', name='氯化钠')
        self.assertIn('跳过无效数据 1 条', prepare())
        self.assertEqual(CatalogSeed.objects.get().total, 1)
        self.assertEqual(KnowledgeRecord.objects.count(), 2)
        self.assertEqual(serialize(KnowledgeRecord.objects.get(identity='A'))['regName'], '自定义')

    def test_failed_copy_rolls_back_data_and_markers(self):
        StandardChargeItem.objects.create(charge_code='001', item_name='检查')
        MedicalCode.objects.create(code='A', name='葡萄糖')
        with patch('knowledge.management.commands.prepare_knowledge.make_record',
                   side_effect=[make_record('items', {'chargeCode': '001', 'name': '检查'}, '测试'),
                                RuntimeError('测试中断')]):
            with self.assertRaises(RuntimeError):
                prepare()
        self.assertFalse(KnowledgeRecord.objects.exists())
        self.assertFalse(CatalogSeed.objects.exists())
        self.assertEqual(StandardChargeItem.objects.count(), 1)
        self.assertEqual(MedicalCode.objects.count(), 1)


class KingbaseSchemaTests(SimpleTestCase):
    columns = [
        ('knowledge_record', 'id', 'varchar', 44, True, 1),
        ('knowledge_record', 'kind', 'varchar', 20, True, 2),
        ('knowledge_record', 'identity', 'varchar', 164, True, 3),
        ('knowledge_record', 'source', 'varchar', 68, True, 4),
        ('knowledge_record', 'payload', 'text', -1, True, 5),
        ('knowledge_record', 'search_text', 'text', -1, True, 6),
        ('knowledge_record', 'updated_at', 'timestamp', -1, True, 7),
        ('knowledge_seed', 'kind', 'varchar', 20, True, 1),
        ('knowledge_seed', 'total', 'int4', -1, True, 2),
    ]
    indexes = [
        ('knowledge_record', True, True, 1, 1, None, None),
        ('knowledge_record', False, True, 2, 2, 3, None),
        ('knowledge_record', False, False, 3, 2, 7, 1),
        ('knowledge_seed', True, True, 1, 1, None, None),
    ]

    def test_ddl_is_limited_to_missing_knowledge_tables(self):
        for present, expected in [
            (set(), 3),
            ({'knowledge_record'}, 1),
            ({'knowledge_record', 'knowledge_seed'}, 0),
        ]:
            cursor = Mock()
            cursor.fetchall.side_effect = [self.columns, self.indexes]
            prepare_kingbase(cursor, present)
            statements = [call.args[0] for call in cursor.execute.call_args_list]
            self.assertEqual(sum(s.startswith('CREATE ') for s in statements), expected)
            for sql in statements:
                self.assertTrue(sql.startswith(('CREATE ', 'SELECT ', 'LOCK TABLE ')))
                self.assertIn('knowledge_', sql)

    def test_incompatible_column_or_missing_unique_index_aborts(self):
        for columns, indexes in [
            (self.columns[1:], self.indexes),
            (self.columns, self.indexes[:1] + self.indexes[2:]),
        ]:
            cursor = Mock()
            cursor.fetchall.side_effect = [columns, indexes]
            with self.assertRaises(CommandError):
                prepare_kingbase(cursor, {'knowledge_record', 'knowledge_seed'})
