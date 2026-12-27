from django.core.management.base import BaseCommand
from django.db import transaction

from sql_analysis.hainan_rules import HAINAN_SQL_RULES
from sql_analysis.models import SQLRule


class Command(BaseCommand):
    help = 'Register the Hainan readmission and unmatched drug sale rules in SQL Rule Management.'

    def handle(self, *args, **options):
        with transaction.atomic():
            created_count = sum(
                SQLRule.objects.get_or_create(rule_name=name, defaults=fields)[1]
                for name, fields in HAINAN_SQL_RULES.items()
            )
        self.stdout.write(f'海南 SQL 规则新增 {created_count} 条，已存在 {len(HAINAN_SQL_RULES) - created_count} 条。')
