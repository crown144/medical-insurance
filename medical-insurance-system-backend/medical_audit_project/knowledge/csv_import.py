"""Strict, insert-only CSV import. Validate the whole upload before any writes."""
import csv
import io

from django.db import transaction
from django.http import HttpResponse

from .catalog import FIELDS, make_record
from .models import KnowledgeRecord

MAX_FILE = 5 * 1024 * 1024
MAX_ROWS = 5000


def template_csv(kind):
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="knowledge-{kind}.csv"'
    response.write('\ufeff')
    csv.writer(response).writerow(FIELDS[kind].values())
    return response


def _read_rows(kind, upload):
    if not upload:
        raise ValueError('请选择 CSV 文件')
    if upload.size > MAX_FILE:
        raise ValueError('CSV 文件不能超过 5 MiB')
    try:
        content = upload.read(MAX_FILE + 1).decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ValueError('请使用 UTF-8 编码的 CSV 文件') from None
    reader = csv.reader(io.StringIO(content, newline=''), strict=True)
    keys = {label: key for key, label in FIELDS[kind].items()}
    try:
        headers = [s.strip() for s in next(reader, [])]
        columns = [keys.get(s, s) for s in headers]
        if not columns or len(set(columns)) != len(columns) or set(columns) - FIELDS[kind].keys():
            raise ValueError('列名缺失、重复或无法识别，请使用当前知识库的 CSV 模板')
        records = {}
        for row in reader:
            line = reader.line_num
            if not any(s.strip() for s in row):
                continue
            if len(row) != len(columns):
                raise ValueError(f'第 {line} 行的列数与表头不一致')
            if len(records) >= MAX_ROWS:
                raise ValueError('每次最多导入 5000 条记录')
            try:
                record = make_record(kind, dict(zip(columns, row)), 'CSV 导入')
            except ValueError as exc:
                raise ValueError(f'第 {line} 行，{exc}') from None
            if record.identity in records:
                raise ValueError(f'第 {line} 行与第 {records[record.identity][0]} 行的记录重复')
            records[record.identity] = (line, record)
    except csv.Error:
        raise ValueError(f'第 {reader.line_num} 行 CSV 格式错误或字段超长') from None
    if not records:
        raise ValueError('CSV 文件中没有数据行')
    return records


def import_csv(kind, upload):
    records = _read_rows(kind, upload)
    identifiers = list(records)
    with transaction.atomic():
        for start in range(0, len(identifiers), 500):
            existing = KnowledgeRecord.objects.filter(
                kind=kind, identity__in=identifiers[start:start + 500],
            ).values_list('identity', flat=True)
            duplicate = min((records[key][0] for key in existing if key in records), default=None)
            if duplicate is not None:
                raise ValueError(f'第 {duplicate} 行的记录已存在，请编辑原记录。整批未导入')
        KnowledgeRecord.objects.bulk_create([r for _, r in records.values()], batch_size=250)
    return len(records)
