"""Explicit, narrow target schema upgrade; no Django migration history edits."""
import argparse
import hashlib
import os
import sys
import traceback

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'kingbase_settings')
import django
django.setup()
from django.apps import apps
from django.db import connection, transaction

TABLES = {
    'portal_integration_portaluserbinding',
    'portal_integration_portalactionlog',
    'portal_integration_portallogincode',
}


def source_absent(table):
    from migration_source import connect_source
    source = connect_source()
    try:
        with source.cursor() as cur:
            cur.execute('SELECT COUNT(*) FROM information_schema.tables '
                        'WHERE table_schema=DATABASE() AND table_name=%s', [table])
            if cur.fetchone()[0]:
                raise RuntimeError('Source table exists; migrate its data instead: '+table)
    finally:
        source.close()


def build_plan(models, column_types):
    """Pure plan generation, before opening a write transaction."""
    qn = connection.ops.quote_name
    qual = lambda name: qn('public') + '.' + qn(name)
    sql = []
    for model in models:
        table = model._meta.db_table
        columns, references, sequences, indexes = [], [], [], []
        if model._meta.constraints or model._meta.unique_together:
            raise RuntimeError('Unexpected model constraints; manual review needed: '+table)
        for field in model._meta.local_fields:
            if not field.column:
                raise RuntimeError('Unexpected virtual portal field: '+field.name)
            kind = field.get_internal_type()
            if field.is_relation:
                target = field.target_field
                key = (target.model._meta.db_table, target.column)
                physical = column_types.get(key)
                if physical not in ('int2', 'int4', 'int8'):
                    raise RuntimeError('Unsupported referenced key type: '+str(key))
                typ = 'pg_catalog.' + physical
                references.append('FOREIGN KEY (%s) REFERENCES %s (%s)' % (
                    qn(field.column), qual(key[0]), qn(key[1])))
            elif kind in ('AutoField', 'BigAutoField', 'SmallAutoField'):
                typ = 'pg_catalog.' + {'AutoField': 'int4', 'BigAutoField': 'int8',
                                       'SmallAutoField': 'int2'}[kind]
                seq = table + '_' + field.column + '_seq'
                sql.append('CREATE SEQUENCE '+qual(seq))
                default = " DEFAULT pg_catalog.nextval('%s')" % qual(seq).replace("'", "''")
                sequences.append('ALTER SEQUENCE %s OWNED BY %s.%s' %
                                 (qual(seq), qual(table), qn(field.column)))
            elif kind == 'CharField' and field.max_length:
                typ = 'pg_catalog.varchar(%d)' % field.max_length
            else:
                types = {'BooleanField': 'bool', 'IntegerField': 'int4',
                         'BigIntegerField': 'int8', 'SmallIntegerField': 'int2',
                         'JSONField': 'json', 'DateTimeField': 'timestamp',
                         'TextField': 'text'}
                if kind not in types:
                    raise RuntimeError('Unsupported portal field type: '+kind)
                typ = 'pg_catalog.' + types[kind]
            definition = qn(field.column) + ' ' + typ
            if kind in ('AutoField', 'BigAutoField', 'SmallAutoField'):
                definition += default
            if not field.null:
                definition += ' NOT NULL'
            if field.primary_key:
                definition += ' PRIMARY KEY'
            elif field.unique:
                definition += ' UNIQUE'
            elif field.db_index:
                indexes.append([field.column])
            columns.append(definition)
        sql.append('CREATE TABLE %s (%s)' % (qual(table), ', '.join(columns + references)))
        sql.extend(sequences)
        for index in model._meta.indexes:
            if index.expressions or index.condition or index.include or index.opclasses:
                raise RuntimeError('Unsupported custom portal index.')
            if any(name.startswith('-') for name in index.fields):
                raise RuntimeError('Descending index requires review.')
            indexes.append([model._meta.get_field(name).column for name in index.fields])
        for fields in indexes:
            raw = table + '_' + '_'.join(fields)
            name = raw[:44] + '_' + hashlib.sha256(raw.encode()).hexdigest()[:8] + '_idx'
            sql.append('CREATE INDEX %s ON %s (%s)' %
                       (qn(name), qual(table), ','.join(qn(f) for f in fields)))
    return sql


def main(apply):
    if connection.settings_dict['ENGINE'] != 'yibao_kingbase':
        raise RuntimeError('Target must be Kingbase adapter.')
    selected = sorted((m for m in apps.get_models() if m._meta.db_table in TABLES),
                      key=lambda m: m._meta.db_table)
    if {m._meta.db_table for m in selected} != TABLES:
        raise RuntimeError('Expected exactly three known portal models.')
    with connection.cursor() as cursor:
        existing = {t.name for t in connection.introspection.get_table_list(cursor)}
    missing = [m for m in selected if m._meta.db_table not in existing]
    if not missing:
        print('PORTAL_TABLES_ALREADY_PRESENT; no changes')
        return
    for model in missing:
        source_absent(model._meta.db_table)
    plan = build_plan(missing, connection.column_types)
    for statement in plan:
        print(statement+';', flush=True)
    if not apply:
        print('PLAN_ONLY: no target schema changes. Use --apply after review.')
        return
    with transaction.atomic():
        with connection.cursor() as cursor:
            # Concurrent/existing objects cause an error and transaction rollback;
            # never use IF NOT EXISTS to conceal a partial incompatible schema.
            for statement in plan:
                cursor.execute(statement)
    print('PORTAL_SCHEMA_CREATED:', ','.join(m._meta.db_table for m in missing))
    print('No source changes; no existing rows modified; no migration history faked.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    try:
        main(args.apply)
    except Exception:
        traceback.print_exc()
        sys.exit(2)
    finally:
        connection.close()
