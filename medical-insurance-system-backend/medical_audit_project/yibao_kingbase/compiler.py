from django.db.models.expressions import Col
from django.db.models.sql import compiler
from django.db.models import IntegerField
from django.db.models.functions import Cast

INTEGER_TYPES = {'int2', 'int4', 'int8', 'smallint', 'integer', 'bigint', 'numeric'}


class TypeAwareCompiler:
    def compile(self, node):
        # Legacy compatibility fields intentionally have column=None. Never
        # send None to quote_name, and never invent a column absent from DB.
        if isinstance(node, Col) and node.target.get_internal_type() == 'BooleanField':
            field = node.target
            if field.column is None:
                typ = self.connection.column_type(field)
                if typ is not None:
                    qn = self.connection.ops.quote_name
                    sql = qn(node.alias or field.model._meta.db_table) + '.' + qn(field.attname)
                    return ((f'({sql} <> 0)' if typ in INTEGER_TYPES else sql), [])
                if field.has_default() and type(field.default) is bool:
                    return ('TRUE' if field.default else 'FALSE'), []
                raise ValueError('Virtual boolean %s.%s has no physical column or literal boolean default.'
                                 % (field.model._meta.db_table, field.name))
        sql, params = super().compile(node)
        if isinstance(node, Col):
            field = node.target
            kind = field.get_internal_type()
            if kind == 'BooleanField' and self.connection.column_type(field) in INTEGER_TYPES:
                # WHERE integer_column is not valid PG boolean SQL; preserve NULL.
                sql = f'({sql} <> 0)'
            elif kind == 'JSONField':
                # Migrated columns are json, but Django's PG lookups require jsonb.
                sql = f'CAST({sql} AS pg_catalog.jsonb)'
        return sql, params


class SQLCompiler(TypeAwareCompiler, compiler.SQLCompiler):
    pass


class SQLInsertCompiler(TypeAwareCompiler, compiler.SQLInsertCompiler):
    pass


class SQLDeleteCompiler(TypeAwareCompiler, compiler.SQLDeleteCompiler):
    pass


class SQLUpdateCompiler(TypeAwareCompiler, compiler.SQLUpdateCompiler):
    def as_sql(self):
        # F(), Case() and bulk_update() produce boolean SQL expressions. Cast
        # their result for a migrated integer destination, without changing
        # boolean lookup parameters (e.g. flag__in=[True, False]).
        original = self.query.values
        try:
            self.query.values = [
                (field, model, Cast(value, IntegerField()))
                if field.get_internal_type() == 'BooleanField'
                and hasattr(value, 'resolve_expression')
                and self.connection.column_type(field) in INTEGER_TYPES
                else (field, model, value)
                for field, model, value in original
            ]
            return super().as_sql()
        finally:
            self.query.values = original


class SQLAggregateCompiler(TypeAwareCompiler, compiler.SQLAggregateCompiler):
    pass
