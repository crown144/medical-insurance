"""Overlay existing deployment settings without modifying MySQL/source settings."""
import copy
import importlib
import os
from django.core.exceptions import ImproperlyConfigured

_original = importlib.import_module(os.environ.get('KB_BASE_SETTINGS', 'medical_audit_project.settings'))
for _key in dir(_original):
    if _key.isupper():
        globals()[_key] = getattr(_original, _key)

if not os.environ.get('KB_PASSWORD'):
    raise ImproperlyConfigured('KB_PASSWORD must be provided securely.')
DATABASES = copy.deepcopy(DATABASES)
# Keep legacy source_medical_db verbatim: existing data_adapter code reads this
# mysql-connector dictionary directly, so do not rename or delete it.
SOURCE_MEDICAL_DB_CONFIG = copy.deepcopy(DATABASES.get('source_medical_db', {}))
# Retain the real source business database for portal-table diagnostics. Do not
# infer its credentials from KB_* or assume DB_* match the loaded settings.
KINGBASE_MIGRATION_SOURCE = copy.deepcopy(DATABASES['default'])
DATABASES['default'] = {
    'ENGINE': 'yibao_kingbase',
    'NAME': os.environ['KB_NAME'],
    'USER': os.environ.get('KB_USER', 'system'),
    'PASSWORD': os.environ['KB_PASSWORD'],
    'HOST': os.environ.get('KB_HOST', '127.0.0.1'),
    'PORT': os.environ.get('KB_PORT', '55432'),
    'CONN_MAX_AGE': 0,
    'DISABLE_SERVER_SIDE_CURSORS': True,
    # Migrated MySQL DATETIME columns keep the original connection timezone.
    'TIME_ZONE': KINGBASE_MIGRATION_SOURCE.get('TIME_ZONE'),
    'OPTIONS': {'connect_timeout': 10},
}
INSTALLED_APPS = [*INSTALLED_APPS, 'yibao_kingbase.apps.KingbaseAdapterConfig']
# Some existing deploy_settings modules have a fixed list of application names.
if not any(name == 'knowledge' or name.startswith('knowledge.apps.') for name in INSTALLED_APPS):
    INSTALLED_APPS.append('knowledge')
# Enabled only after the release's narrow schema preparation adds/validates the
# flag. Keep legacy portal/account compatibility independent of rule deletion.
RULE_SOFT_DELETE_ENABLED = True
DATABASE_ROUTERS = list(globals().get('DATABASE_ROUTERS', []))
# This dedicated settings overlay does not change DB_* or SOURCE_DB_* env vars.
