from ._django.introspection import DatabaseIntrospection as UpstreamIntrospection, TableInfo


class DatabaseIntrospection(UpstreamIntrospection):
    data_types_reverse = {**UpstreamIntrospection.data_types_reverse, 114: 'JSONField'}

    def get_table_list(self, cursor):
        cursor.execute('''SELECT c.relname,
            CASE WHEN c.relkind IN ('m','v') THEN 'v' ELSE 't' END
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f')''')
        return [TableInfo(name, kind, None) for name, kind in cursor.fetchall()]
