"""Read the original business MySQL; never the external medical source or KB_* config."""
from django.conf import settings


def connect_source():
    import pymysql
    config = settings.KINGBASE_MIGRATION_SOURCE
    if config.get('ENGINE') != 'django.db.backends.mysql':
        raise RuntimeError('KB_BASE_SETTINGS must describe the original business MySQL.')
    options = config.get('OPTIONS', {})
    return pymysql.connect(
        host=config.get('HOST') or '127.0.0.1',
        port=int(config.get('PORT') or 3306),
        user=config.get('USER', ''), password=config.get('PASSWORD', ''),
        database=config.get('NAME', ''), charset=options.get('charset', 'utf8mb4'),
        connect_timeout=10, read_timeout=10,
    )
