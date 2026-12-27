"""Offline SQL/conversion regression tests; not a substitute for Kingbase tests."""
import datetime
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] /
                       'medical-insurance-system-backend/medical_audit_project'))

from django.conf import settings
settings.configure(
    SECRET_KEY='offline-test-only', USE_TZ=True, TIME_ZONE='UTC',
    INSTALLED_APPS=['django.contrib.contenttypes', 'django.contrib.auth',
                    'rules', 'portal_integration',
                    'yibao_kingbase.apps.KingbaseAdapterConfig'],
    DATABASES={'default': {'ENGINE': 'yibao_kingbase', 'NAME': 'offline',
                          'USER': 'test', 'PASSWORD': 'not-real'}},
)
import django
django.setup()
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django.db import connection, models
from django.db.models.sql import UpdateQuery
from django.db.models.sql.subqueries import InsertQuery
from django.db.models import Case, When, Value, F
from django.db.models.functions import Cast
from django.test import override_settings
from yibao_kingbase.apps import MigratedBooleanField
from rules.fields import OptionalSchemaBooleanField
from ksycopg2.extensions import adapt


class JsonProbe(models.Model):
    payload = models.JSONField()
    class Meta:
        app_label = 'yibao_kingbase'


class TemporalProbe(models.Model):
    moment = models.DateTimeField()
    day = models.DateField()

    class Meta:
        app_label = 'yibao_kingbase'


class VirtualBoolean(models.BooleanField):
    def get_attname_column(self):
        return self.get_attname(), None

    def get_internal_type(self):
        return 'BooleanField'


class LegacyProbe(models.Model):
    is_deleted = OptionalSchemaBooleanField(default=False)

    class Meta:
        app_label = 'yibao_kingbase'


class PortalPlanProbe(models.Model):
    owner = models.ForeignKey(User, on_delete=models.PROTECT)
    active = models.BooleanField(default=False)
    data = models.JSONField(default=dict)
    created = models.DateTimeField(auto_now_add=True)
    code = models.CharField(max_length=64, unique=True)

    class Meta:
        app_label = 'yibao_kingbase'
        indexes = [models.Index(fields=['owner', 'active'])]


with override_settings(LEGACY_DATABASE_COMPATIBILITY=False):
    class UpgradedProbe(models.Model):
        enabled = OptionalSchemaBooleanField(default=False)

        class Meta:
            app_label = 'yibao_kingbase'


with override_settings(LEGACY_DATABASE_COMPATIBILITY=True, RULE_SOFT_DELETE_ENABLED=True):
    class LegacySoftDeleteProbe(models.Model):
        is_deleted = OptionalSchemaBooleanField(default=False)

        class Meta:
            app_label = 'yibao_kingbase'


class AdapterTests(unittest.TestCase):
    def setUp(self):
        connection.column_types = {
            ('auth_user', 'is_active'): 'int2',
            ('auth_user', 'is_staff'): 'int2',
            ('auth_user', 'is_superuser'): 'int2',
            (JsonProbe._meta.db_table, 'payload'): 'json',
        }
        self.ensure = patch.object(connection, 'ensure_connection')
        self.ensure.start()
        self.addCleanup(self.ensure.stop)

    def sql(self, qs):
        return qs.query.get_compiler('default').as_sql()

    def test_boolean_field_internal_type_preserved(self):
        field = User._meta.get_field('is_active')
        self.assertIsInstance(field, MigratedBooleanField)
        self.assertEqual(field.get_internal_type(), 'BooleanField')

    def test_numeric_boolean_where(self):
        sql, params = self.sql(User.objects.filter(is_active=True))
        self.assertIn('("auth_user"."is_active" <> 0)', sql)

    def test_numeric_boolean_false_where(self):
        sql, params = self.sql(User.objects.filter(is_active=False))
        self.assertIn('NOT ("auth_user"."is_active" <> 0)', sql)

    def test_numeric_boolean_write(self):
        field = User._meta.get_field('is_active')
        value = field.get_db_prep_save(True, connection)
        self.assertIs(type(value), int)
        self.assertEqual(value, 1)

    def test_boolean_in_lookup_keeps_boolean_parameters(self):
        sql, params = self.sql(User.objects.filter(is_active__in=[True, False]))
        self.assertIn('"is_active" <> 0) IN', sql)
        self.assertEqual(params, (True, False))
        self.assertTrue(all(type(value) is bool for value in params))

    def test_optional_boolean_integer_write(self):
        field = UpgradedProbe._meta.get_field('enabled')
        connection.column_types[(UpgradedProbe._meta.db_table, 'enabled')] = 'int2'
        self.assertTrue(field.concrete)
        self.assertIs(type(field.get_db_prep_save(True, connection)), int)
        self.assertIs(field.get_db_prep_value(True, connection), True)

    def test_legacy_soft_delete_flag_uses_a_real_column(self):
        field = LegacySoftDeleteProbe._meta.get_field('is_deleted')
        self.assertTrue(field.concrete)
        connection.column_types[(LegacySoftDeleteProbe._meta.db_table, 'is_deleted')] = 'int2'
        self.assertEqual(field.get_db_prep_save(True, connection), 1)
        sql, params = self.sql(LegacySoftDeleteProbe.objects.filter(is_deleted=False))
        self.assertIn('"is_deleted"', sql)
        self.assertNotIn('WHERE NOT (FALSE)', sql)

    def test_rule_schema_plan_only_adds_soft_delete_flag_and_index(self):
        from prepare_rule_schema import build_plan
        sql = '\n'.join(build_plan(None))
        self.assertIn('ALTER TABLE "public"."rules_rule" ADD COLUMN "is_deleted" pg_catalog.int2 NOT NULL DEFAULT 0', sql)
        self.assertIn('CREATE INDEX', sql)
        self.assertNotIn('DROP', sql)
        self.assertNotIn('UPDATE', sql)
        for existing in [('bool', True), ('int2', True), ('int4', True), ('int8', True)]:
            self.assertEqual(build_plan(existing), [])

    def test_rule_schema_plan_rejects_existing_incompatible_column(self):
        from prepare_rule_schema import build_plan
        for existing in [('varchar', True), ('bool', False)]:
            with self.assertRaises(RuntimeError):
                build_plan(existing)

    def test_expression_boolean_update_casts_integer_destination(self):
        query = User.objects.all().query.chain(UpdateQuery)
        query.add_update_values({'is_active': ~F('is_active')})
        sql, params = query.get_compiler('default').as_sql()
        self.assertIn('NOT ("auth_user"."is_active" <> 0)', sql)
        self.assertIn('::integer', sql)

    def test_bulk_update_boolean_case_casts_integer_destination(self):
        field = User._meta.get_field('is_active')
        query = User.objects.all().query.chain(UpdateQuery)
        query.add_update_values({'is_active': Cast(
            Case(When(pk=1, then=Value(False, output_field=field)), output_field=field), field)})
        sql, params = query.get_compiler('default').as_sql()
        self.assertIn('::integer', sql)
        self.assertIn(False, params)

    def test_native_boolean_update_does_not_cast_integer(self):
        connection.column_types[('auth_user', 'is_active')] = 'bool'
        query = User.objects.all().query.chain(UpdateQuery)
        query.add_update_values({'is_active': ~F('is_active')})
        sql, params = query.get_compiler('default').as_sql()
        self.assertNotIn('::integer', sql)

    def test_native_boolean_write(self):
        connection.column_types[('auth_user', 'is_active')] = 'bool'
        value = User._meta.get_field('is_active').get_db_prep_save(True, connection)
        self.assertIs(value, True)

    def test_boolean_null_conversion(self):
        self.assertIsNone(connection.ops.convert_boolean(None, None, connection))
        self.assertIs(connection.ops.convert_boolean(0, None, connection), False)
        with self.assertRaises(ValueError):
            connection.ops.convert_boolean(2, None, connection)

    def test_json_lookup_cast(self):
        sql, params = self.sql(JsonProbe.objects.filter(payload__n=7))
        self.assertIn('AS pg_catalog.jsonb)', sql)
        self.assertIn('->', sql)

    def test_json_write_adapter(self):
        value = connection.ops.adapt_json_value({'x': '中文'}, None)
        self.assertEqual(value.adapted, {'x': '中文'})

    def test_datetime_roundtrip(self):
        value = datetime.datetime(2026, 11, 3, 1, 2, 3, 123456,
                                  tzinfo=datetime.timezone.utc)
        parameter = connection.ops.adapt_datetimefield_value(value)
        naive = parameter.value
        self.assertIsNone(naive.tzinfo)
        self.assertEqual(connection.ops.convert_datetime(naive, None, connection), value)
        self.assertEqual(adapt(parameter).getquoted(),
                         b"CAST('2026-11-03 01:02:03.123456' AS pg_catalog.timestamp)")

    def test_datetime_insert_parameters_never_use_bare_timestamp(self):
        value = datetime.datetime(2026, 11, 4, 1, 2, 3, 123456, tzinfo=datetime.timezone.utc)
        query = InsertQuery(TemporalProbe)
        query.insert_values([TemporalProbe._meta.get_field('moment'), TemporalProbe._meta.get_field('day')],
                            [TemporalProbe(moment=value, day=value.date())])
        sql, params = query.get_compiler('default').as_sql()[0]
        quoted = [adapt(p).getquoted().decode() for p in params]
        self.assertIn('AS pg_catalog.timestamp)', quoted[0])
        self.assertIn('AS pg_catalog.date)', quoted[1])
        self.assertNotIn('::timestamp', ''.join(quoted))
        self.assertNotIn('::date', ''.join(quoted))

    def test_datetime_lookup_uses_catalog_timestamp(self):
        value = datetime.datetime(2026, 11, 4, 1, 2, 3, tzinfo=datetime.timezone.utc)
        sql, params = self.sql(TemporalProbe.objects.filter(moment__gte=value))
        self.assertIn('AS pg_catalog.timestamp)', adapt(params[0]).getquoted().decode())

    def test_datetime_adapter_preserves_original_connection_timezone(self):
        from zoneinfo import ZoneInfo
        value = datetime.datetime(2026, 11, 4, 1, 2, 3, 123456, tzinfo=datetime.timezone.utc)
        with patch.object(connection, 'timezone', ZoneInfo('Asia/Shanghai')):
            parameter = connection.ops.adapt_datetimefield_value(value)
        self.assertEqual(adapt(parameter).getquoted(),
                         b"CAST('2026-11-04 09:02:03.123456' AS pg_catalog.timestamp)")

    def test_temporal_none_and_time_parameter(self):
        for method in ('adapt_datetimefield_value', 'adapt_datefield_value', 'adapt_timefield_value'):
            self.assertIsNone(getattr(connection.ops, method)(None))
        value = datetime.time(1, 2, 3, 123456)
        self.assertEqual(adapt(connection.ops.adapt_timefield_value(value)).getquoted(),
                         b"CAST('01:02:03.123456' AS pg_catalog.time)")

    def test_driver_global_datetime_adapter_is_not_replaced(self):
        value = datetime.datetime(2026, 11, 4, 1, 2, 3)
        before = adapt(value).getquoted()
        parameter = connection.ops.adapt_datetimefield_value(value)
        self.assertEqual(adapt(parameter).getquoted(),
                         b"CAST('2026-11-04 01:02:03' AS pg_catalog.timestamp)")
        self.assertEqual(adapt(value).getquoted(), before)

    def test_date_cast_is_catalog_qualified(self):
        sql, params = connection.ops.datetime_cast_date_sql('x', [], 'UTC')
        self.assertIn('pg_catalog.date', sql)

    def test_schema_changes_blocked(self):
        with self.assertRaises(ImproperlyConfigured):
            connection.schema_editor()

    def test_flush_blocked(self):
        with self.assertRaises(ImproperlyConfigured):
            connection.ops.sql_flush(None, ['auth_user'])

    def test_database_create_drop_blocked(self):
        with self.assertRaises(ImproperlyConfigured):
            with connection._nodb_cursor():
                self.fail('must not open an administrative cursor')

    def test_real_kingbase_version_not_postgres_version(self):
        with patch.object(connection, 'connection') as driver:
            driver.cursor.return_value.__enter__.return_value.fetchone.return_value = (
                'KingbaseES V009R001C010',)
            self.assertEqual(connection.get_database_version(), (9, 1, 10))
            self.assertEqual(connection.pg_version, 0)

    def test_unsupported_upsert_not_advertised(self):
        self.assertFalse(connection.features.supports_update_conflicts)
        self.assertFalse(connection.features.is_postgresql_14)

    def test_absent_virtual_boolean_uses_explicit_default(self):
        sql, params = self.sql(LegacyProbe.objects.filter(is_deleted=True))
        self.assertIn('WHERE FALSE', sql)
        self.assertNotIn('"None"', sql)

    def test_virtual_boolean_does_not_hide_existing_column(self):
        connection.column_types[(LegacyProbe._meta.db_table, 'is_deleted')] = 'int2'
        sql, params = self.sql(LegacyProbe.objects.filter(is_deleted=True))
        self.assertIn('"is_deleted" <> 0', sql)

    def test_virtual_boolean_without_default_rejected(self):
        from django.db.models.expressions import Col
        field = VirtualBoolean()
        field.set_attributes_from_name('absent_flag')
        field.model = LegacyProbe
        comp = LegacyProbe.objects.all().query.get_compiler('default')
        with self.assertRaisesRegex(ValueError, 'no physical column'):
            comp.compile(Col(LegacyProbe._meta.db_table, field))

    def test_schema_plan_uses_catalog_types_and_actual_fk_type(self):
        from prepare_portal_tables import build_plan
        sql = '\n'.join(build_plan([PortalPlanProbe], {('auth_user', 'id'): 'int4'}))
        self.assertIn('CREATE SEQUENCE', sql)
        self.assertIn('pg_catalog.bool', sql)
        self.assertIn('pg_catalog.timestamp', sql)
        self.assertIn('pg_catalog.json', sql)
        self.assertIn('REFERENCES "public"."auth_user" ("id")', sql)
        self.assertIn('"owner_id" pg_catalog.int4', sql)
        self.assertNotIn('DROP ', sql)

    def test_schema_plan_rejects_unknown_fk_type(self):
        from prepare_portal_tables import build_plan
        with self.assertRaisesRegex(RuntimeError, 'referenced key type'):
            build_plan([PortalPlanProbe], {('auth_user', 'id'): 'unexpected'})

    def test_real_portal_models_plan_has_only_three_tables(self):
        from django.apps import apps
        from prepare_portal_tables import build_plan, TABLES
        models = list(apps.get_app_config('portal_integration').get_models())
        plan = build_plan(models, {('auth_user', 'id'): 'int4'})
        creates = [sql for sql in plan if sql.startswith('CREATE TABLE ')]
        self.assertEqual(len(creates), 3)
        self.assertEqual({m._meta.db_table for m in models}, TABLES)
        self.assertFalse(any('django_migrations' in sql for sql in plan))


class SettingsTests(unittest.TestCase):
    def load_overlay(self):
        path = Path(importlib.util.find_spec('kingbase_settings').origin)
        spec = importlib.util.spec_from_file_location('test_kingbase_overlay', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_overlay_preserves_source_database_timezone_and_base_settings(self):
        business = {'ENGINE': 'django.db.backends.mysql', 'NAME': 'original-business',
                    'PASSWORD': 'source-test-only', 'TIME_ZONE': 'Asia/Shanghai'}
        medical = {'host': 'medical-source', 'port': 3306, 'database': 'patient-data'}
        original = SimpleNamespace(DATABASES={'default': business, 'source_medical_db': medical},
                                   INSTALLED_APPS=['rules'], USE_TZ=True, TIME_ZONE='Asia/Shanghai')
        with patch.dict(os.environ, {'KB_PASSWORD': 'test-only', 'KB_NAME': 'accepted-copy'}), \
                patch('importlib.import_module', return_value=original):
            result = self.load_overlay()
        self.assertEqual(result.DATABASES['default']['ENGINE'], 'yibao_kingbase')
        self.assertEqual(result.DATABASES['default']['TIME_ZONE'], 'Asia/Shanghai')
        self.assertEqual(result.SOURCE_MEDICAL_DB_CONFIG, medical)
        self.assertEqual(result.DATABASES['source_medical_db'], medical)
        self.assertEqual(result.KINGBASE_MIGRATION_SOURCE, business)
        self.assertEqual(original.DATABASES['default']['ENGINE'], 'django.db.backends.mysql')
        self.assertEqual(result.TIME_ZONE, 'Asia/Shanghai')
        self.assertTrue(result.RULE_SOFT_DELETE_ENABLED)

    def test_overlay_requires_explicit_password(self):
        with patch.dict(os.environ, {'KB_PASSWORD': ''}), \
                patch('importlib.import_module', return_value=SimpleNamespace()):
            with self.assertRaisesRegex(ImproperlyConfigured, 'KB_PASSWORD'):
                self.load_overlay()

    def test_portal_diagnostic_uses_original_business_database(self):
        from migration_source import connect_source
        business = {'ENGINE': 'django.db.backends.mysql', 'NAME': 'source-business',
                    'USER': 'business-reader', 'HOST': 'business-host', 'PORT': 8070,
                    'PASSWORD': 'test-only'}
        with override_settings(KINGBASE_MIGRATION_SOURCE=business), \
                patch('pymysql.connect') as connect:
            connect_source()
        self.assertEqual(connect.call_args.kwargs['database'], 'source-business')
        self.assertEqual(connect.call_args.kwargs['host'], 'business-host')


if __name__ == '__main__':
    unittest.main(verbosity=2)
