"""Add only the two nullable audit columns on an existing Kingbase deployment."""
import argparse


# pg_attribute.atttypmod includes four bytes for a varchar length header.
COLUMNS = {
    ('tasks_taskrule', 'feedback_code'): ('text', -1, 'pg_catalog.text'),
    ('results_result', 'previous_hospitalization_id'): ('varchar', 104, 'pg_catalog.varchar(100)'),
}


def missing_columns(cursor):
    cursor.execute('''SELECT c.relname, a.attname, t.typname, a.atttypmod, a.attnotnull
        FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
        JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
          AND ((c.relname = 'tasks_taskrule' AND a.attname = 'feedback_code')
            OR (c.relname = 'results_result' AND a.attname = 'previous_hospitalization_id'))
          AND a.attnum > 0 AND NOT a.attisdropped''')
    missing = dict(COLUMNS)
    for table, column, kind, size, required in cursor.fetchall():
        expected_kind, expected_size, _ = missing.pop((table, column))
        if required or kind != expected_kind or size != expected_size:
            raise RuntimeError(f'现有字段 {table}.{column} 的类型、长度或可空性不兼容，已停止更新。')
    return missing


def prepare(cursor, *, check_only=False):
    # Check the deployed task/rule baseline without initializing unrelated apps.
    cursor.execute('SELECT data_source, dss_nm, rule_issues FROM "public"."tasks_task" WHERE 1=0')
    cursor.execute('SELECT is_deleted, rule_code FROM "public"."rules_rule" WHERE 1=0')
    missing = missing_columns(cursor)
    if missing and not check_only:
        for (table, column), (_, _, sql_type) in missing.items():
            cursor.execute(f'ALTER TABLE "public"."{table}" ADD COLUMN IF NOT EXISTS "{column}" {sql_type}')
        missing = missing_columns(cursor)
    if missing:
        raise RuntimeError('缺少审核字段 ' + '、'.join('.'.join(key) for key in missing))


def main():
    import django
    from django.db import connection, transaction

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    django.setup()
    if connection.settings_dict['ENGINE'] != 'yibao_kingbase':
        raise RuntimeError('审核字段升级需要现有金仓业务库。')
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '10s'")
        prepare(cursor, check_only=not args.apply)
    print('AUDIT_FEEDBACK_SCHEMA_READY', flush=True)


if __name__ == '__main__':
    main()
