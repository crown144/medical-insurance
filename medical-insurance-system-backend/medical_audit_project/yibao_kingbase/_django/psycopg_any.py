from enum import IntEnum
from ksycopg2 import errors, extensions, sql
from ksycopg2.extras import DateRange, DateTimeRange, DateTimeTZRange, Inet
from ksycopg2.extras import Json as Jsonb
from ksycopg2.extras import NumericRange, Range
RANGE_TYPES = (DateRange, DateTimeRange, DateTimeTZRange, NumericRange)
class IsolationLevel(IntEnum):
    READ_UNCOMMITTED = extensions.ISOLATION_LEVEL_READ_UNCOMMITTED
    READ_COMMITTED = extensions.ISOLATION_LEVEL_READ_COMMITTED
    REPEATABLE_READ = extensions.ISOLATION_LEVEL_REPEATABLE_READ
    SERIALIZABLE = extensions.ISOLATION_LEVEL_SERIALIZABLE
def _quote(value, connection=None):
    adapted = extensions.adapt(value)
    if hasattr(adapted, 'encoding'):
        adapted.encoding = 'utf8'
    return adapted.getquoted().decode()
sql.quote = _quote
def mogrify(sql, params, connection):
    with connection.cursor() as cursor:
        return cursor.mogrify(sql, params).decode()
is_psycopg3 = False
