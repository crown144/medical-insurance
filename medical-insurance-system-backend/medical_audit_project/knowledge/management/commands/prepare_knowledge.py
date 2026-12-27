"""Initialize knowledge directories once from this application's reference data."""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from knowledge.bootstrap import DDL, prepare_kingbase
from knowledge.catalog import NOT_LISTED, make_record
from knowledge.models import CatalogSeed, KnowledgeRecord
from pricings.models import StandardChargeItem
from rules.models import MedicalCode


BATCH_SIZE = 500


def _item(charge_code, insurance_code, name, unit, description):
    return {
        'chargeCode': charge_code, 'code': insurance_code, 'name': name,
        'unit': unit, 'description': description,
    }


def _drug(code, name):
    if name and name.strip() == NOT_LISTED:
        return {'drugCode': code, 'insuranceRemark': NOT_LISTED}
    return {'drugCode': code, 'insuranceName': name}


DIRECTORIES = (
    ('items', '标准收费项目', StandardChargeItem,
     ('charge_code', 'insurance_code', 'item_name', 'unit', 'description_2024'), _item),
    ('drugs', '医保药品代码表', MedicalCode, ('code', 'name'), _drug),
)


def _copy_directory(kind, source, model, fields, convert):
    # Kingbase deployments disable server-side cursors. Keyset pagination
    # bounds memory even for the full drug directory and avoids OFFSET scans.
    query = model.objects.order_by('pk').values_list(*fields)
    last_key = None
    processed = created = invalid = 0
    while True:
        page = query if last_key is None else query.filter(pk__gt=last_key)
        rows = list(page[:BATCH_SIZE])
        if not rows:
            break
        last_key = rows[-1][0]
        batch = {}
        for row in rows:
            try:
                record = make_record(kind, convert(*row), source)
            except ValueError:
                invalid += 1
                continue
            batch.setdefault(record.identity, record)

        # An administrator may have entered data before this source existed.
        existing = KnowledgeRecord.objects.filter(kind=kind, identity__in=batch.keys())
        for identity in existing.values_list('identity', flat=True):
            batch.pop(identity, None)
        if batch:
            KnowledgeRecord.objects.bulk_create(list(batch.values()), batch_size=BATCH_SIZE)
        created += len(batch)
        processed += len(rows)
        if len(rows) < BATCH_SIZE:
            break
    return created, invalid, processed - created - invalid


class Command(BaseCommand):
    help = '首次复制本地收费项目和药品编码至独立知识库，保留管理员的后续修改和删除。'

    def handle(self, *args, **options):
        messages = []
        with transaction.atomic():
            tables = set(connection.introspection.table_names())
            if connection.settings_dict['ENGINE'] == 'yibao_kingbase':
                with connection.cursor() as cursor:
                    prepare_kingbase(cursor, tables)
            elif not DDL.keys() <= tables:
                raise CommandError('请先运行 python manage.py migrate knowledge 创建知识库表。')

            for kind, source, model, fields, convert in DIRECTORIES:
                if CatalogSeed.objects.filter(pk=kind).exists():
                    messages.append(f'{source}已初始化，保留现有数据。')
                    continue
                if model._meta.db_table not in tables:
                    messages.append(f'{source}源表不存在，暂未初始化。')
                    continue
                created, invalid, duplicates = _copy_directory(kind, source, model, fields, convert)
                if created or duplicates:
                    CatalogSeed.objects.create(kind=kind, total=created)
                messages.append(f'{source}新增 {created} 条，保留已有或重复编码 {duplicates} 条，'
                                f'跳过无效数据 {invalid} 条。')
        for message in messages:
            self.stdout.write(message)
        self.stdout.write(self.style.SUCCESS('KNOWLEDGE_READY'))
