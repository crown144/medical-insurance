"""Per-value adapters for temporal parameters in Kingbase MySQL mode.

The driver's default datetime adapter appends ::timestamp, which can resolve to
the unavailable sys.timestamp. Use the catalog type explicitly without changing
the driver's global adapters. See the ISQLQuote protocol:
https://www.psycopg.org/docs/advanced.html#adapting-new-python-types-to-sql-syntax
"""
import datetime

from ksycopg2.extensions import ISQLQuote, QuotedString


class CatalogTemporal:
    def __init__(self, value, kind):
        if kind not in {'timestamp', 'date', 'time'}:
            raise ValueError('Unsupported temporal catalog type.')
        self.value = value
        self.kind = kind
        text = value.isoformat(sep=' ') if isinstance(value, datetime.datetime) else value.isoformat()
        self.quoted = QuotedString(text)

    def __conform__(self, protocol):
        if protocol is ISQLQuote:
            return self

    def prepare(self, connection):
        self.quoted.prepare(connection)

    def getquoted(self):
        return b'CAST(' + self.quoted.getquoted() + b' AS pg_catalog.' + self.kind.encode('ascii') + b')'
