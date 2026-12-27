"""Run inside the isolated adapter image. Read-only by default."""
import argparse
import datetime
import os
import sys
import traceback

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'kingbase_settings')
import django
django.setup()
from django.apps import apps
from django.db import connection, models, transaction
from django.utils import timezone


def source_table_status(table):
    """Read original business MySQL using KB_BASE_SETTINGS, never KB_* credentials."""
    try:
        from migration_source import connect_source
        source = connect_source()
        try:
            with source.cursor() as cursor:
                cursor.execute('SELECT COUNT(*) FROM information_schema.tables '
                               'WHERE table_schema=DATABASE() AND table_name=%s', [table])
                exists = bool(cursor.fetchone()[0])
                if exists:
                    cursor.execute('SELECT COUNT(*) FROM `' + table.replace('`', '``') + '`')
                    print('SOURCE_TABLE', table, 'PRESENT', 'rows='+str(cursor.fetchone()[0]), flush=True)
                else:
                    print('SOURCE_TABLE', table, 'ABSENT', flush=True)
        finally:
            source.close()
    except Exception as exc:
        # Error text might expose connection details; print class only.
        print('SOURCE_TABLE', table, 'UNKNOWN', type(exc).__name__, flush=True)


def read_test():
    failures = []
    with connection.cursor() as cursor:
        cursor.execute('SET default_transaction_read_only = on')
        cursor.execute('SELECT version(),current_database()')
        print('Database:', cursor.fetchone(), flush=True)
        cursor.execute("SELECT CAST('true' AS pg_catalog.jsonb)")
        cursor.fetchone()
    try:
        with connection.cursor() as cursor:
            tables = {t.name for t in connection.introspection.get_table_list(cursor)}
        for model in apps.get_models():
            if model._meta.proxy or not model._meta.managed:
                continue
            table = model._meta.db_table
            if table not in tables:
                failures.append(table + ': missing table; schema upgrade needs review')
                source_table_status(table)
                continue
            stage = 'first-row'
            try:
                row = model._default_manager.using('default').first()
                print('READ_OK', table, 'empty' if row is None else 'row decoded', flush=True)
                for field in model._meta.local_fields:
                    kind = field.get_internal_type()
                    if kind == 'BooleanField':
                        stage = 'boolean-filter:' + field.name
                        model._default_manager.filter(**{field.name: True}).exists()
                        model._default_manager.filter(**{field.name: False}).exists()
                        if row is not None:
                            value = getattr(row, field.attname)
                            assert value is None or type(value) is bool, field.name
                    elif row is not None and kind == 'DateTimeField':
                        value = getattr(row, field.attname)
                        from django.conf import settings
                        if value is not None and settings.USE_TZ:
                            assert timezone.is_aware(value), field.name
            except Exception as exc:
                print('MODEL_ERROR', table, stage, flush=True)
                traceback.print_exc(file=sys.stdout)
                failures.append(table + ': ' + stage + ': ' + type(exc).__name__ + ': ' + str(exc))
        if failures:
            print('\n'.join('FAIL '+f for f in failures), flush=True)
            raise RuntimeError('%d model checks failed' % len(failures))
    finally:
        with connection.cursor() as cursor:
            cursor.execute('SET default_transaction_read_only = off')
    print('READ_ONLY_ORM_CHECKS_PASSED', flush=True)


def rollback_write_test():
    # A private TEMP table inside an explicitly rolled-back transaction. No
    # business rows or business sequences are touched, even if assertions fail.
    from yibao_kingbase.apps import MigratedBooleanField

    class Probe(models.Model):
        id = models.IntegerField(primary_key=True)
        enabled = MigratedBooleanField(null=True)
        payload = models.JSONField()
        happened = models.DateTimeField()
        day = models.DateField()
        name = models.CharField(max_length=100)

        class Meta:
            app_label = 'yibao_kingbase'
            db_table = 'yibao_adapter_probe'
            managed = False

    key = ('yibao_adapter_probe', 'enabled')
    connection.ensure_connection()
    old = connection.column_types.get(key)
    connection.column_types[key] = 'int2'
    stage = 'create-temp-table'
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute('''CREATE TEMP TABLE yibao_adapter_probe (
                    id pg_catalog.int4 PRIMARY KEY, enabled pg_catalog.int2,
                    payload pg_catalog.json NOT NULL,
                    happened pg_catalog.timestamp NOT NULL,
                    day pg_catalog.date NOT NULL,
                    name varchar(100) NOT NULL) ON COMMIT DROP''')
            from django.conf import settings
            instant = datetime.datetime(2026, 11, 3, 1, 2, 3, 123456)
            if settings.USE_TZ:
                instant = timezone.make_aware(instant, connection.timezone)
            stage = 'insert-datetime-date-json-boolean'
            Probe.objects.create(id=1, enabled=True, payload={'text': '中文', 'n': 7},
                                 happened=instant, day=instant.date(), name='测试')
            stage = 'read-and-filter'
            row = Probe.objects.get(enabled=True)
            assert row.enabled is True
            assert row.payload == {'text': '中文', 'n': 7}
            assert row.happened == instant
            assert row.day == instant.date()
            assert Probe.objects.filter(day=instant.date()).count() == 1
            assert Probe.objects.filter(payload__n=7).count() == 1
            assert Probe.objects.filter(name__icontains='测试').exists()
            Probe.objects.filter(pk=1).update(enabled=False)
            assert Probe.objects.get(enabled=False).pk == 1
            assert Probe.objects.filter(enabled__in=[False]).count() == 1
            stage = 'expression-and-bulk-update'
            Probe.objects.filter(pk=1).update(enabled=~models.F('enabled'))
            assert Probe.objects.get(enabled=True).pk == 1
            row = Probe.objects.get(pk=1)
            row.enabled = False
            Probe.objects.bulk_update([row], ['enabled'])
            assert Probe.objects.get(enabled=False).pk == 1
            Probe.objects.filter(pk=1).update(enabled=None)
            assert Probe.objects.get(enabled__isnull=True).pk == 1
            transaction.set_rollback(True)
    except Exception:
        print('WRITE_ERROR', stage, flush=True)
        raise
    finally:
        if old is None:
            connection.column_types.pop(key, None)
        else:
            connection.column_types[key] = old
    print('TEMP_TABLE_WRITE_ROLLBACK_CHECKS_PASSED', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--write-test', action='store_true')
    args = parser.parse_args()
    try:
        read_test()
        if args.write_test:
            rollback_write_test()
    except Exception:
        traceback.print_exc()
        sys.exit(2)
    finally:
        connection.close()
