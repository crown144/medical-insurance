import json

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.permissions import BasePermission, SAFE_METHODS
from rest_framework.response import Response

from accounts.auth import get_request_profile
from accounts.models import AccountProfile
from .catalog import clean_text, make_record, serialize
from .csv_import import import_csv, template_csv
from .models import KnowledgeRecord


class KnowledgeAccess(BasePermission):
    message = '仅应用管理员可维护知识库'

    def has_permission(self, request, view):
        profile = getattr(request, 'audit_profile', None) or get_request_profile(request)
        view.can_manage = bool(profile and profile.role == AccountProfile.Role.ADMIN)
        return bool(profile) and (request.method in SAFE_METHODS or view.can_manage)


def _number(params, key, default, maximum):
    try:
        value = int(params.get(key, default))
        if 1 <= value <= maximum:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError(f'{key} 应为 1 到 {maximum} 之间的整数')


@method_decorator(never_cache, name='dispatch')
class KnowledgeViewSet(viewsets.ViewSet):
    """The application bearer token is validated independently of Django admin sessions."""
    authentication_classes = []
    permission_classes = [KnowledgeAccess]
    parser_classes = [JSONParser, MultiPartParser]
    lookup_value_regex = r'[a-zA-Z0-9-]{1,40}'

    def handle_exception(self, exc):
        if isinstance(exc, ValueError):
            exc = ValidationError({'detail': str(exc)})
        elif isinstance(exc, IntegrityError):
            return Response({'detail': '编码或同一生效日期的知识内容重复，未保存。'}, status=409)
        return super().handle_exception(exc)

    def list(self, request, kind):
        params = request.query_params
        search = clean_text(params.get('search'), 200, '搜索关键词')
        page = _number(params, 'page', 1, 10000000)
        size = _number(params, 'page_size', 20, 100)
        rows = KnowledgeRecord.objects.filter(kind=kind)
        if search:
            rows = rows.filter(search_text__contains=search.casefold())
        count = rows.count()
        start = (page - 1) * size
        page_rows = rows.order_by('-updated_at', '-id')[start:start + size] if start < count else []
        return Response({'count': count, 'results': [serialize(r) for r in page_rows],
                         'can_manage': self.can_manage})

    def retrieve(self, request, kind, pk):
        return Response(serialize(get_object_or_404(KnowledgeRecord, kind=kind, pk=pk)))

    @staticmethod
    def _fields(request, pk=None):
        if not isinstance(request.data, dict):
            raise ValueError('请提交单条知识库记录')
        data = request.data.copy()
        if data.pop('id', '') not in ('', pk):
            raise ValueError('记录 ID 不可修改')
        data.pop('source', None)
        return data

    def create(self, request, kind):
        row = make_record(kind, self._fields(request), '手工新增')
        with transaction.atomic():
            row.save(force_insert=True)
        return Response(serialize(row), status=201)

    @transaction.atomic
    def update(self, request, kind, pk, partial=False):
        current = get_object_or_404(KnowledgeRecord.objects.select_for_update(), kind=kind, pk=pk)
        original = json.loads(current.payload)
        data = self._fields(request, pk)
        if partial:
            data = {**original, **data}
        row = make_record(kind, data, current.source, record_id=pk)
        if kind == 'vectors' and original.get('vector'):
            change = json.loads(row.payload)
            if change['content'] != original['content'] and change.get('vector') == original['vector']:
                raise ValueError('知识内容已更改，请清空原向量或提供对应的新向量')
        current.identity = row.identity
        current.payload = row.payload
        current.search_text = row.search_text
        current.save(update_fields=['identity', 'payload', 'search_text', 'updated_at'])
        return Response(serialize(current))

    def partial_update(self, request, kind, pk):
        return self.update(request, kind, pk, partial=True)

    def destroy(self, request, kind, pk):
        deleted, _ = KnowledgeRecord.objects.filter(kind=kind, pk=pk).delete()
        if not deleted:
            raise NotFound('记录不存在或已被删除')
        return Response(status=204)

    @action(methods=['post'], detail=False, url_path='bulk-delete')
    @transaction.atomic
    def bulk_delete(self, request, kind):
        ids = request.data.get('ids') if isinstance(request.data, dict) else None
        if not (isinstance(ids, list) and 1 <= len(ids) <= 100
                and all(isinstance(i, str) and 1 <= len(i) <= 40 and '\x00' not in i for i in ids)
                and len(set(ids)) == len(ids)):
            raise ValueError('请选择 1 至 100 条不同的记录')
        rows = KnowledgeRecord.objects.filter(kind=kind, pk__in=ids)
        if len(list(rows.select_for_update().order_by('pk').values_list('pk', flat=True))) != len(ids):
            raise NotFound('部分记录不存在，请刷新后重试。本次没有删除记录')
        rows.delete()
        return Response({'deleted': len(ids)})

    @action(methods=['get'], detail=False)
    def template(self, request, kind):
        return template_csv(kind)

    @action(methods=['post'], detail=False, url_path='import')
    def import_file(self, request, kind):
        if len(request.FILES.getlist('file')) != 1:
            raise ValueError('请选择一个 CSV 文件')
        return Response({'created': import_csv(kind, request.FILES['file'])}, status=201)
