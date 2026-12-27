import re
import django
from contextlib import contextmanager

import ksycopg2
from ksycopg2 import extras
from django.core.exceptions import ImproperlyConfigured
from django.db.backends.base.base import BaseDatabaseWrapper
from django.utils.asyncio import async_unsafe
from django.utils.functional import cached_property

from ._django.base import DatabaseWrapper as UpstreamWrapper
from .features import DatabaseFeatures
from .operations import DatabaseOperations
from .introspection import DatabaseIntrospection

if django.VERSION[:3] != (4, 2, 23):
    raise ImproperlyConfigured('Kingbase adapter requires the reviewed Django 4.2.23 backend.')


class DatabaseWrapper(UpstreamWrapper):
    display_name = 'KingbaseES V9 (yibao adapter)'
    features_class = DatabaseFeatures
    ops_class = DatabaseOperations
    introspection_class = DatabaseIntrospection
    data_types = {
        **UpstreamWrapper.data_types,
        'BooleanField': 'pg_catalog.bool',
        'DateField': 'pg_catalog.date',
        'DateTimeField': 'pg_catalog.timestamp',
        'TimeField': 'pg_catalog.time',
        'JSONField': 'pg_catalog.json',
    }

    @cached_property
    def pg_version(self):
        # No fictitious PostgreSQL 12 version; optional PG13/14 features disabled.
        return 0

    def get_database_version(self):
        with self.connection.cursor() as cursor:
            cursor.execute('SELECT version()')
            version = cursor.fetchone()[0]
        match = re.search(r'KingbaseES\s+V(\d+)R(\d+)C(\d+)', version, re.I)
        if not match:
            raise ImproperlyConfigured('Expected KingbaseES version string.')
        return tuple(map(int, match.groups()))

    @async_unsafe
    def get_new_connection(self, conn_params):
        connection = ksycopg2.connect(**conn_params)
        # Both migrated json and future jsonb must be delivered as text to
        # Django JSONField, not pre-decoded dict/list objects.
        extras.register_default_json(connection, loads=lambda x: x)
        extras.register_default_jsonb(connection, loads=lambda x: x)
        return connection

    def init_connection_state(self):
        BaseDatabaseWrapper.init_connection_state(self)
        with self.connection.cursor() as cursor:
            cursor.execute("SELECT pg_catalog.set_config('search_path', 'public,pg_catalog', false)")
            if self.timezone_name:
                cursor.execute("SELECT pg_catalog.set_config('TimeZone', %s, false)",
                               [self.timezone_name])
            cursor.execute('''SELECT c.relname,a.attname,t.typname
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
                JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
                JOIN pg_catalog.pg_type t ON t.oid=a.atttypid
                WHERE n.nspname='public' AND c.relkind IN ('r','p')
                AND a.attnum>0 AND NOT a.attisdropped''')
            self.column_types = {(table, col): typ for table, col, typ in cursor.fetchall()}
        if not self.get_autocommit():
            self.connection.commit()

    def column_type(self, field):
        self.ensure_connection()
        return self.column_types.get((field.model._meta.db_table, field.column or field.attname))

    def schema_editor(self, *args, **kwargs):
        raise ImproperlyConfigured(
            'Automatic DDL is disabled for the migrated database. '
            'Do not run migrate/flush against the migration snapshot.')

    @contextmanager
    def _nodb_cursor(self):
        raise ImproperlyConfigured('Automatic database create/drop is disabled.')
        yield
