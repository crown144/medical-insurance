import datetime
from django.conf import settings
from django.utils import timezone
from ksycopg2.extras import Json
from ._django.operations import DatabaseOperations as UpstreamOperations, get_json_dumps
from .compiler import INTEGER_TYPES
from .adapters import CatalogTemporal


class DatabaseOperations(UpstreamOperations):
    compiler_module = 'yibao_kingbase.compiler'

    def adapt_booleanfield_value(self, value, field):
        if value is not None and not hasattr(value, 'as_sql'):
            if self.connection.column_type(field) in INTEGER_TYPES:
                return int(value)
        return value

    def sql_flush(self, *args, **kwargs):
        from django.core.exceptions import ImproperlyConfigured
        raise ImproperlyConfigured('flush is disabled for the migrated database.')

    def adapt_json_value(self, value, encoder):
        return Json(value, dumps=get_json_dumps(encoder))

    def adapt_datetimefield_value(self, value):
        if value is None or hasattr(value, 'resolve_expression'):
            return value
        if timezone.is_aware(value):
            value = timezone.make_naive(value, self.connection.timezone)
        return CatalogTemporal(value, 'timestamp')

    def adapt_datefield_value(self, value):
        if value is None or hasattr(value, 'resolve_expression'):
            return value
        return CatalogTemporal(value, 'date')

    def adapt_timefield_value(self, value):
        if value is None or hasattr(value, 'resolve_expression'):
            return value
        return CatalogTemporal(value, 'time')

    def get_db_converters(self, expression):
        converters = super().get_db_converters(expression)
        kind = expression.output_field.get_internal_type()
        if kind == 'BooleanField':
            converters.append(self.convert_boolean)
        elif kind == 'DateTimeField' and settings.USE_TZ:
            converters.append(self.convert_datetime)
        return converters

    @staticmethod
    def convert_boolean(value, expression, connection):
        if value is None or isinstance(value, bool):
            return value
        if value not in (0, 1):
            raise ValueError('Non-boolean source value; refusing silent conversion.')
        return bool(value)

    @staticmethod
    def convert_datetime(value, expression, connection):
        if value is not None and timezone.is_naive(value):
            return timezone.make_aware(value, connection.timezone)
        return value

    def datetime_cast_date_sql(self, sql, params, tzname):
        # Migrated MySQL datetime is stored as naive connection-timezone time.
        sql, params = self._convert_sql_to_tz(sql, params, tzname)
        return f'CAST({sql} AS pg_catalog.date)', params

    def datetime_cast_time_sql(self, sql, params, tzname):
        sql, params = self._convert_sql_to_tz(sql, params, tzname)
        return f'CAST({sql} AS pg_catalog.time)', params

    def _convert_sql_to_tz(self, sql, params, tzname):
        if tzname and settings.USE_TZ and tzname != self.connection.timezone_name:
            return (f'({sql} AT TIME ZONE %s) AT TIME ZONE %s',
                    (*params, self.connection.timezone_name, self._prepare_tzname_delta(tzname)))
        return sql, params
