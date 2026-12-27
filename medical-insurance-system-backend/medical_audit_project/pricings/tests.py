from io import StringIO
from unittest.mock import patch

import pandas as pd
from django.core.management import call_command
from django.test import TestCase

from .models import StandardChargeItem


class PricingImportCompatibilityTests(TestCase):
    def test_import_without_on_conflict_keeps_first_duplicate(self):
        StandardChargeItem.objects.create(charge_code='old', item_name='旧数据')
        data = pd.DataFrame([
            {'收费编码': '001', '收费名称': '首条收费', '单价': '12.34'},
            {'收费编码': '001', '收费名称': '重复收费', '单价': '99.00'},
            {'收费编码': '002', '收费名称': '另一条收费', '单价': '8.50'},
        ])
        with patch('pricings.management.commands.import_pricings.pd.read_excel', return_value=data), \
                patch('django.db.connection.features.supports_ignore_conflicts', False):
            call_command('import_pricings', 'test-only.xlsx', stdout=StringIO())
        self.assertEqual(StandardChargeItem.objects.count(), 2)
        self.assertEqual(StandardChargeItem.objects.get(pk='001').item_name, '首条收费')
        self.assertFalse(StandardChargeItem.objects.filter(pk='old').exists())
