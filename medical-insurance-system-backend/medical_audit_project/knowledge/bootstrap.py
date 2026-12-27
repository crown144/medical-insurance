"""Narrow Kingbase DDL for deployments where Django schema_editor is disabled."""
from django.core.management.base import CommandError

from .models import CatalogSeed, KnowledgeRecord


DDL = {
    'knowledge_record': (
        '''CREATE TABLE "public"."knowledge_record" (
            "id" pg_catalog.varchar(40) PRIMARY KEY,
            "kind" pg_catalog.varchar(16) NOT NULL,
            "identity" pg_catalog.varchar(160) NOT NULL,
            "source" pg_catalog.varchar(64) NOT NULL,
            "payload" pg_catalog.text NOT NULL,
            "search_text" pg_catalog.text NOT NULL,
            "updated_at" pg_catalog.timestamp NOT NULL,
            CONSTRAINT "kb_kind_identity_uniq" UNIQUE ("kind", "identity")
        )''',
        '''CREATE INDEX "kb_kind_page_idx"
           ON "public"."knowledge_record" ("kind", "updated_at", "id")''',
    ),
    'knowledge_seed': (
        '''CREATE TABLE "public"."knowledge_seed" (
            "kind" pg_catalog.varchar(16) PRIMARY KEY,
            "total" pg_catalog.int4 NOT NULL
        )''',
    ),
}


def _validate_columns(cursor):
    cursor.execute('''SELECT c.relname, a.attname, t.typname, a.atttypmod, a.attnotnull, a.attnum
        FROM pg_catalog.pg_class c
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
        JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
          AND c.relname IN ('knowledge_record', 'knowledge_seed')
          AND a.attnum > 0 AND NOT a.attisdropped''')
    columns = {}
    names = {}
    for table, name, physical, width, required, position in cursor.fetchall():
        columns[table, name] = (physical, width, required)
        names[table, position] = name
    types = {
        'CharField': 'varchar', 'IntegerField': 'int4',
        'TextField': 'text', 'DateTimeField': 'timestamp',
    }
    for model in (KnowledgeRecord, CatalogSeed):
        table = model._meta.db_table
        for field in model._meta.local_fields:
            physical, width, required = columns.get((table, field.column), (None, None, False))
            # The catalog length for varchar includes a four-byte header.
            if (not required or physical != types[field.get_internal_type()]
                    or (physical == 'varchar' and width != -1 and width < field.max_length + 4)):
                raise CommandError(f'金仓知识库字段 {table}.{field.column} 与程序不兼容，请核对原表。')
    return names


def _validate_indexes(cursor, names):
    # pg_index.indkey is a zero-based int2vector. Resolve the attribute numbers
    # independently of the order in which existing columns were created.
    cursor.execute('''SELECT c.relname, i.indisprimary, i.indisunique, i.indnatts,
                             i.indkey[0], i.indkey[1], i.indkey[2]
        FROM pg_catalog.pg_index i
        JOIN pg_catalog.pg_class c ON c.oid = i.indrelid
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relname IN ('knowledge_record', 'knowledge_seed')
          AND i.indisvalid AND i.indpred IS NULL AND i.indexprs IS NULL''')
    indexes = set()
    for table, primary, unique, count, *positions in cursor.fetchall():
        if count <= len(positions):
            fields = tuple(names.get((table, i)) for i in positions[:count])
            indexes.add((table, primary, unique, fields))
    expected = {
        ('knowledge_record', True, True, ('id',)),
        ('knowledge_record', False, True, ('kind', 'identity')),
        ('knowledge_record', False, False, ('kind', 'updated_at', 'id')),
        ('knowledge_seed', True, True, ('kind',)),
    }
    if not expected <= indexes:
        raise CommandError('金仓知识库表缺少主键、编码唯一约束或分页索引，请核对原表。')


def prepare_kingbase(cursor, tables):
    for name, statements in DDL.items():
        if name not in tables:
            for sql in statements:
                cursor.execute(sql)
    names = _validate_columns(cursor)
    _validate_indexes(cursor, names)
    # Serialize simultaneous upgrades without locking any business source table.
    cursor.execute('LOCK TABLE "public"."knowledge_seed" IN SHARE ROW EXCLUSIVE MODE')
