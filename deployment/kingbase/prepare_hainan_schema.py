"""Prepare the audit task fields on an existing Kingbase database."""
import os


TASK_COLUMNS = {
    'data_source': (20, 'legacy'),
    'dss_nm': (255, ''),
}


def prepare(cursor):
    # The SQL rule module already exists in the migrated application schema.
    cursor.execute('SELECT id, rule_name, rule_type, description, sql_content, remark, '
                   'created_at, updated_at FROM "public"."sql_analysis_sqlrule" WHERE 1 = 0')
    cursor.execute('SELECT id, sql_rule_id FROM "public"."sql_analysis_sqlexecution" WHERE 1 = 0')
    cursor.execute('''SELECT a.attname, t.typname, a.atttypmod, a.attnotnull, a.atthasdef
        FROM pg_catalog.pg_attribute a
        JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
        WHERE n.nspname = 'public' AND c.relname = 'tasks_task'
          AND a.attname IN ('data_source', 'dss_nm', 'mdc_org_cd')
          AND a.attnum > 0 AND NOT a.attisdropped''')
    existing = {name: (kind, width, not_null, has_default)
                for name, kind, width, not_null, has_default in cursor.fetchall()}
    org_column = existing.get('mdc_org_cd')
    if org_column is None or org_column[0] != 'varchar':
        raise RuntimeError('现有 tasks_task.mdc_org_cd 需要是 varchar。')
    # PostgreSQL-compatible catalog lengths for varchar include the four-byte header.
    org_width = org_column[1]
    if org_width != -1 and org_width < 64 + 4:
        cursor.execute('ALTER TABLE "public"."tasks_task" ALTER COLUMN "mdc_org_cd" TYPE varchar(64)')
    for name, (size, default) in TASK_COLUMNS.items():
        if name in existing:
            kind, width, not_null, has_default = existing[name]
            if kind != 'varchar' or (width != -1 and width < size + 4) or not not_null or not has_default:
                raise RuntimeError(f'现有 tasks_task.{name} 与审核任务字段不兼容。')
            continue
        cursor.execute(f'ALTER TABLE "public"."tasks_task" ADD COLUMN IF NOT EXISTS "{name}" '
                       f"varchar({size}) NOT NULL DEFAULT '{default}'")


def main():
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'kingbase_settings')
    import django
    from django.db import connection, transaction

    django.setup()
    if connection.settings_dict['ENGINE'] != 'yibao_kingbase':
        raise RuntimeError('海南审核字段准备需要金仓适配器。')
    with transaction.atomic(), connection.cursor() as cursor:
        prepare(cursor)
    print('HAINAN_AUDIT_SCHEMA_READY', flush=True)


if __name__ == '__main__':
    main()
