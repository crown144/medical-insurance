from ._django.features import DatabaseFeatures as UpstreamFeatures


class DatabaseFeatures(UpstreamFeatures):
    minimum_database_version = (9,)
    supports_update_conflicts = False
    supports_update_conflicts_with_target = False
    supports_ignore_conflicts = False
    can_clone_databases = False
