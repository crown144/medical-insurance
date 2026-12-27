from django.apps import AppConfig, apps
from django.db import models


class MigratedBooleanField(models.BooleanField):
    def get_internal_type(self):
        return 'BooleanField'

    def get_db_prep_save(self, value, connection):
        value = super().get_db_prep_save(value, connection)
        if connection.settings_dict['ENGINE'] == 'yibao_kingbase':
            return connection.ops.adapt_booleanfield_value(value, self)
        return value


class KingbaseAdapterConfig(AppConfig):
    name = 'yibao_kingbase'
    verbose_name = 'Kingbase migration adapter'

    def ready(self):
        # Limit changes to this settings module's loaded model fields. MySQL
        # behavior is unchanged and native booleans remain bool parameters.
        for model in apps.get_models(include_auto_created=True):
            for field in model._meta.local_fields:
                if type(field) is models.BooleanField:
                    field.__class__ = MigratedBooleanField
