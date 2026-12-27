"""Controlled preparation of rules_rule.is_deleted; no migration history edits."""
import argparse
import os
import sys
import traceback

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'kingbase_settings')
import django
django.setup()
from django.db import connection, transaction


def build_plan(column):
    if column is not None:
        physical, not_null = column
        if physical not in {'bool', 'int2', 'int4', 'int8'} or not not_null:
            raise RuntimeError('Existing rules_rule.is_deleted has an unsupported type or permits NULL; review it before deployment.')
        return []
    return [
        'ALTER TABLE "public"."rules_rule" ADD COLUMN "is_deleted" pg_catalog.int2 NOT NULL DEFAULT 0 CHECK ("is_deleted" IN (0,1))',
        'CREATE INDEX "rules_rule_is_deleted_kb_idx" ON "public"."rules_rule" ("is_deleted")',
    ]


def main(apply):
    if connection.settings_dict['ENGINE'] != 'yibao_kingbase':
        raise RuntimeError('Rule schema preparation requires the Kingbase adapter.')
    with connection.cursor() as cursor:
        cursor.execute('''SELECT c.oid FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relname='rules_rule' AND c.relkind IN ('r','p')''')
        row = cursor.fetchone()
        if row is None:
            raise RuntimeError('Existing public.rules_rule table is required.')
        cursor.execute('''SELECT t.typname, a.attnotnull
            FROM pg_catalog.pg_attribute a
            JOIN pg_catalog.pg_type t ON t.oid=a.atttypid
            WHERE a.attrelid=%s AND a.attname='is_deleted'
              AND a.attnum>0 AND NOT a.attisdropped''', [row[0]])
        column = cursor.fetchone()
        plan = build_plan(column)
        if column is not None and column[0] != 'bool':
            cursor.execute('''SELECT COUNT(*) FROM "public"."rules_rule"
                WHERE "is_deleted" NOT IN (0,1)''')
            if cursor.fetchone()[0]:
                raise RuntimeError('Existing is_deleted values are not all 0/1; review before deployment.')
    if not plan:
        print('RULE_SOFT_DELETE_SCHEMA_READY: existing column preserved', flush=True)
        return
    for statement in plan:
        print(statement + ';', flush=True)
    if not apply:
        print('PLAN_ONLY: use --apply to add the rule soft-delete flag.', flush=True)
        return
    with transaction.atomic():
        with connection.cursor() as cursor:
            for statement in plan:
                cursor.execute(statement)
    print('RULE_SOFT_DELETE_SCHEMA_READY: added is_deleted; existing rules retained', flush=True)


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
