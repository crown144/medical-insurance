"""Editable knowledge is isolated from the reference tables used by audit rules."""
from uuid import uuid4

from django.db import models


def new_id():
    return uuid4().hex


class KnowledgeRecord(models.Model):
    id = models.CharField(primary_key=True, max_length=40, default=new_id, editable=False)
    kind = models.CharField(max_length=16)
    identity = models.CharField(max_length=160)
    source = models.CharField(max_length=64)
    # Store only validated, non-empty strings. No JSON operators/extension needed on Kingbase.
    payload = models.TextField()
    search_text = models.TextField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'knowledge_record'
        constraints = [
            models.UniqueConstraint(fields=['kind', 'identity'], name='kb_kind_identity_uniq'),
        ]
        indexes = [
            models.Index(fields=['kind', 'updated_at', 'id'], name='kb_kind_page_idx'),
        ]


class CatalogSeed(models.Model):
    """One marker per copied directory, independent of subsequent edits and deletes."""
    kind = models.CharField(max_length=16, primary_key=True)
    total = models.IntegerField()

    class Meta:
        db_table = 'knowledge_seed'
