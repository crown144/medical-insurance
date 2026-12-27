# results/views.py
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend
from .models import Result
from .serializers import ResultListSerializer, ResultSerializer
from django.db.models import Min, OuterRef, Q, Subquery
from django.http import HttpResponse
from urllib.parse import quote
from django.conf import settings
import ast
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from accounts.auth import get_request_profile
from cases.hainan import hainan_case_cache_key
from cases.models import Case
from tasks.models import Task, TaskRule
from .feedback import rule_feedback
from results.report_generator import report_issues, report_json, report_text


_RULE_TEMPLATE_INFO = {
    '艾普拉唑': ('YBDR0001', '艾普拉唑用药限定'),
    '醋酸钙': ('YBDR0010', '醋酸钙用药限定'),
    '贝前列素': ('YBDR0012', '贝前列素用药限定'),
    '贝前列素钠': ('YBDR0012', '贝前列素用药限定'),
    '西洛他唑': ('YBDR0013', '西洛他唑用药限定'),
    '金水宝': ('YBDR0021', '金水宝用药限定'),
    '金水宝片': ('YBDR0021', '金水宝用药限定'),
}

_SOURCE_SYSTEM = 'THREE_MEDICAL_REG_EVAL'


class CluePagination(PageNumberPagination):
    """线索列表允许开发页面按需加载更多记录。"""
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 500


def _is_developer_request(request) -> bool:
    profile = get_request_profile(request)
    return bool(profile and profile.role == 'developer')


def _parse_violation_item(value):
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        try:
            parsed = ast.literal_eval(value)
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, SyntaxError):
            return {}


def _item_id_part(value, fallback):
    """生成 itemId 段值；空值使用固定占位，避免同一输入重跑时变化。"""
    text = str(value).strip() if value is not None else ''
    return text or fallback


def _build_charge_item_id(
    rule_id,
    org_code,
    hospitalization_id,
    charge_detail_id,
    charge_date,
    item_code,
    detail_index,
    result_id,
):
    """生成可追溯且唯一的收费证据 itemId。

    源收费明细主键在历史数据中可能只有日期粒度，不能单独作为 itemId。
    因此同时携带完整收费时间、收费项目、明细索引和结果主键；每条收费证据
    都能定位，且同一线索内不会因同日多次收费而冲突。
    """
    return '_'.join([
        _item_id_part(rule_id, 'NO_RULE'),
        _item_id_part(org_code, 'NO_ORG'),
        _item_id_part(hospitalization_id, 'NO_HOSPITALIZATION'),
        _item_id_part(charge_detail_id, 'NO_CHARGE_DETAIL_ID'),
        _charge_date_item_id_part(charge_date),
        _item_id_part(item_code, 'NO_ITEM_CODE'),
        _item_id_part(detail_index, 'NO_DETAIL_INDEX'),
        _item_id_part(result_id, 'NO_RESULT_ID'),
    ])


def _charge_date_item_id_part(value):
    """将完整收费时间转为适合 itemId 的数字段。"""
    digits = ''.join(char for char in str(value or '') if char.isdigit())
    return digits or 'NO_CHARGE_DATE'


def _build_external_clue_id(rule_code, org_code, hospitalization_id):
    """构造三医联动监管与评价系统的外部线索唯一编号。"""
    return '_'.join([
        _SOURCE_SYSTEM,
        _item_id_part(rule_code, 'NO_RULE'),
        _item_id_part(org_code, 'NO_ORG'),
        _item_id_part(hospitalization_id, 'NO_HOSPITALIZATION'),
    ])


def _build_clue_prompt(hospitalization_id, reason):
    """在线索提示中前置住院号，便于上报端直接定位病例。"""
    hospitalization = _item_id_part(hospitalization_id, 'NO_HOSPITALIZATION')
    reason_text = str(reason or '').strip()
    return f'{hospitalization}_{reason_text}' if reason_text else hospitalization


def _get_rule_template_info(rule):
    """医保控费药品限定类规则按规则库模板返回上报编码与名称。"""
    rule_drug_name = str(getattr(rule, 'drug_name', '') or '').strip()
    for drug_name, info in _RULE_TEMPLATE_INFO.items():
        if drug_name and drug_name in rule_drug_name:
            return info
    return str(getattr(rule, 'rule_id', '') or ''), rule_drug_name


def _filter_by_clue_rule(queryset, keyword):
    """按线索输出的规则编码或规则名称筛选内部 Result 查询集。"""
    keyword = str(keyword or '').strip()
    if not keyword:
        return queryset

    condition = (
        Q(rule__rule_id__icontains=keyword)
        | Q(rule__drug_name__icontains=keyword)
        | Q(rule__description__icontains=keyword)
    )
    keyword_lower = keyword.lower()
    for drug_name, (rule_code, rule_name) in _RULE_TEMPLATE_INFO.items():
        if (
            keyword_lower in rule_code.lower()
            or keyword_lower in rule_name.lower()
            or keyword_lower in drug_name.lower()
        ):
            condition |= Q(rule__drug_name__icontains=drug_name)
    return queryset.filter(condition)


def _build_diagnosis_list(patient_json, *, use_export_diagnosis=False):
    """将病历中的原始诊断信息转换为上报约定的诊断列表，并去重。"""
    diagnosis_list = []
    seen = set()
    raw_diagnoses = patient_json.get('诊断信息', []) if isinstance(patient_json, dict) else []
    if use_export_diagnosis and isinstance(patient_json, dict) and not raw_diagnoses:
        raw_diagnoses = patient_json.get('诊断', [])
    if not isinstance(raw_diagnoses, list):
        return diagnosis_list

    for diagnosis in raw_diagnoses:
        if not isinstance(diagnosis, dict):
            continue
        diagnosis_code = str(
            diagnosis.get('ICD编码') or diagnosis.get('诊断编码') or ''
        ).strip()
        diagnosis_name = str(diagnosis.get('诊断名称') or '').strip()
        if not diagnosis_code and not diagnosis_name:
            continue
        identity = (diagnosis_code, diagnosis_name)
        if identity in seen:
            continue
        seen.add(identity)
        diagnosis_list.append({
            'diagnosisCode': diagnosis_code,
            'diagnosisName': diagnosis_name,
        })
    return diagnosis_list


def _result_case_cache_key(result):
    hospitalization_id = str(result.hospitalization_id or '').strip()
    if result.task.data_source == Task.DataSource.HAINAN_EMR:
        return hainan_case_cache_key(result.task, hospitalization_id)
    org_code = str(result.task.mdc_org_cd or '').strip()
    return f'{org_code}:{hospitalization_id}' if org_code else hospitalization_id


def _load_diagnosis_lists(results):
    """批量读取结果所对应缓存病历，避免线索导出产生 N+1 次数据库查询。"""
    cache_sources = {
        _result_case_cache_key(result): result.task.data_source for result in results
    }

    cases_by_key = Case.objects.in_bulk(
        cache_sources, field_name='hospitalization_id'
    )
    diagnosis_lists = {}
    for cache_key, source in cache_sources.items():
        case = cases_by_key.get(cache_key)
        diagnosis_lists[cache_key] = _build_diagnosis_list(
            case.json_content if case else {}, use_export_diagnosis=source == Task.DataSource.HAINAN_EMR
        )
    return diagnosis_lists


def _build_clue(result, diagnosis_list=None):
    """将内部违规结果转换为三医监管可预览的违规结果线索结构。"""
    violation_item = _parse_violation_item(result.violation_item)
    details = violation_item.get('收费明细')
    detail_items = [item for item in details if isinstance(item, dict)] if isinstance(details, list) else []
    first_detail = detail_items[0] if detail_items else {}
    item_name = violation_item.get('收费项目名称') or first_detail.get('收费项目名称') or ''
    item_code = violation_item.get('收费项目代码') or first_detail.get('收费项目代码') or ''
    task = result.task
    # 以下值为本批超限定用药线索的已确认上报值。
    # 一条线索对应同一机构、住院号和规则；收费明细在 clueEvidence 中聚合。
    rule_code, rule_name = _get_rule_template_info(result.rule)
    org_code = _item_id_part(getattr(task, 'mdc_org_cd', ''), 'NO_ORG')

    # 没有收费明细时仍返回一条空证据，以便开发页面准确提示缺失字段。
    evidence_sources = detail_items or [{}]
    clue_evidence = []
    for detail_index, detail in enumerate(evidence_sources):
        detail_item_code = detail.get('收费项目代码') or item_code or detail.get('ORDER_ITEM_CODE') or ''
        charge_detail_id = detail.get('收费明细主键') or detail.get('PRM_KEY') or ''
        item_id = _build_charge_item_id(
            result.rule.rule_id,
            task.mdc_org_cd,
            result.hospitalization_id,
            charge_detail_id,
            detail.get('收费日期'),
            detail_item_code,
            detail.get('收费明细索引', detail_index),
            result.id,
        )

        clue_evidence.append({
            'itemId': item_id,
            'hospitalizationId': result.hospitalization_id,
            'dischargeDate': result.discharge_date.strftime('%Y-%m-%d') if result.discharge_date else None,
            'violationItemGenericName': result.rule.drug_name or '',
            'violationItemName': detail.get('收费项目名称') or item_name,
            'violationItemCode': detail_item_code,
            'chargeDate': detail.get('收费日期') or '',
            'quantity': detail.get('项目数量') or detail.get('数量') or '',
            'unitPrice': detail.get('项目单价') or '',
            'amount': detail.get('项目费用') or detail.get('金额') or '',
            'unit': detail.get('项目单位') or '',
            'violationReason': result.reason or '',
            'diagnosisList': diagnosis_list or [],
        })

    return {
        '_internalResultId': result.id,
        'externalClueId': _build_external_clue_id(
            rule_code, org_code, result.hospitalization_id
        ),
        'sourceSystem': _SOURCE_SYSTEM,
        'clueType': 'STRUCTURED',
        'ruleCode': rule_code,
        'ruleName': rule_name,
        'evidenceVersion': 'v20260712',
        'orgCode': org_code,
        'orgName': '海南医科大学第一附属医院',
        'evidenceType': 'SINGLE' if len(clue_evidence) == 1 else 'MULTIPLE',
        'evidenceCount': len(clue_evidence),
        'cluePrompt': _build_clue_prompt(result.hospitalization_id, result.reason),
        'clueEvidence': clue_evidence,
    }


def _merge_clues(clues):
    """同一机构、住院号、规则只输出一条线索，收费明细合并为证据数组。"""
    merged_by_external_id = {}
    for clue in clues:
        external_clue_id = clue['externalClueId']
        existing = merged_by_external_id.get(external_clue_id)
        if existing is None:
            merged_by_external_id[external_clue_id] = clue
            continue
        existing['clueEvidence'].extend(clue['clueEvidence'])

    merged_clues = list(merged_by_external_id.values())
    for clue in merged_clues:
        # 不删除收费证据。对历史数据中仍冲突的 itemId 追加稳定的出现序号，
        # 既满足上报端的唯一性要求，又保留每一笔收费明细以便定位和复核。
        used_item_ids = set()
        for evidence_index, evidence in enumerate(clue['clueEvidence'], start=1):
            base_item_id = _item_id_part(
                evidence.get('itemId') if isinstance(evidence, dict) else None,
                f'NO_ITEM_ID_{evidence_index}',
            )
            item_id = base_item_id
            occurrence = 2
            while item_id in used_item_ids:
                item_id = f'{base_item_id}_{occurrence}'
                occurrence += 1
            evidence['itemId'] = item_id
            used_item_ids.add(item_id)

        evidence_count = len(clue['clueEvidence'])
        clue['evidenceCount'] = evidence_count
        clue['evidenceType'] = 'SINGLE' if evidence_count == 1 else 'MULTIPLE'
    return merged_clues


class ResultPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100


class ResultViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Result.objects.order_by('-created_at', '-id')
    serializer_class = ResultSerializer
    pagination_class = ResultPagination
    filter_backends = [DjangoFilterBackend]
    filterset_fields = {
        'task_id': ['exact'],
        'rule__drug_name': ['icontains'],
        'discharge_date': ['year', 'month'],
    }

    def get_serializer_class(self):
        if self.action == 'list' and self.request.query_params.get('view') == 'summary':
            return ResultListSerializer
        return super().get_serializer_class()

    def get_queryset(self):
        queryset = super().get_queryset().select_related('rule')
        if self.get_serializer_class() is ResultListSerializer:
            return queryset.defer('rule__rule_code', 'rule__logic_expression')
        if self.action in ('feedback', 'apply_feedback'):
            return queryset.select_related('task')
        if self.action in ('list', 'retrieve'):
            link = TaskRule.objects.filter(task_id=OuterRef('task_id'), rule_id=OuterRef('rule_id'))
            queryset = queryset.annotate(feedback_code=Subquery(link.values('feedback_code')[:1]))
        return queryset.prefetch_related('highlights')

    def filter_queryset(self, queryset):
        if self.action in ('feedback', 'apply_feedback'):
            return queryset
        filtered = super().filter_queryset(queryset)
        for suffix in ('', '__icontains'):
            visit = self.request.query_params.get('hospitalization_id' + suffix)
            if visit:
                filtered = filtered.filter(Q(**{'hospitalization_id' + suffix: visit}) |
                                           Q(**{'previous_hospitalization_id' + suffix: visit}))
        # Non-key date filters must still apply to the earliest row in each group.
        params = self.request.query_params
        candidates = queryset if (params.get('discharge_date__year')
                                  or params.get('discharge_date__month')) else filtered
        first_ids = candidates.order_by().values(
            'task_id', 'hospitalization_id', 'previous_hospitalization_id', 'rule_id', 'reason', 'violation_item',
        ).annotate(first_id=Min('id')).values('first_id')
        return filtered.filter(pk__in=Subquery(first_ids))

    @action(detail=True, methods=['post'], url_path='feedback')
    def feedback(self, request, pk=None):
        return rule_feedback(request, self.get_object())

    @action(detail=True, methods=['post'], url_path='apply-feedback')
    def apply_feedback(self, request, pk=None):
        return rule_feedback(request, self.get_object(), apply=True)

    @action(detail=False, methods=['post'], url_path='push-clues')
    def push_clues(self, request):
        if not _is_developer_request(request):
            return Response({'detail': '仅开发用户可推送线索。'}, status=status.HTTP_403_FORBIDDEN)
        base = str(getattr(settings, 'CLUE_PUSH_BASE_URL', '') or '').rstrip('/')
        key = str(getattr(settings, 'CLUE_PUSH_API_KEY', '') or '')
        data = request.data.get('data') if isinstance(request.data, dict) else None
        if not base or not key:
            return Response({'ok': False, 'steps': [{'name': '配置检查', 'ok': False, 'message': '未配置推送地址或授权 key'}]}, status=503)
        if not isinstance(data, list) or not data or len(data) > 1000:
            return Response({'ok': False, 'steps': [{'name': '请求校验', 'ok': False, 'message': 'data 必须为1-1000条数组'}]}, status=400)
        steps=[]
        try:
            with urlopen(Request(f'{base}/zt/api/auth/token?{urlencode({"key": key})}'), timeout=15) as resp:
                raw=resp.read().decode(); payload=json.loads(raw) if raw.lstrip().startswith('{') else raw.strip()
            token=payload.get('token') if isinstance(payload,dict) else payload
            if isinstance(payload,dict) and not token and isinstance(payload.get('data'),dict): token=payload['data'].get('token')
            if not token: raise ValueError('Token 响应中没有 token')
            steps.append({'name':'获取Token','ok':True,'message':'获取成功（Token 未返回前端）'})
            steps.append({'name':'组装请求','ok':True,'message':f'已组装 {len(data)} 条线索'})
            body=json.dumps({'data':data},ensure_ascii=False).encode()
            req=Request(f'{base}/zt/api/dataservice/v1/receiveClue?{urlencode({"token":token})}',data=body,method='POST',headers={'Content-Type':'application/json; charset=utf-8','Accept':'application/json'})
            with urlopen(req,timeout=30) as resp: result=json.loads(resp.read().decode())
            ok=bool(result.get('result')) if isinstance(result,dict) else False
            steps.append({'name':'推送线索','ok':ok,'message':result.get('message','平台已返回') if isinstance(result,dict) else '返回格式异常'})
            return Response({'ok':ok,'steps':steps,'result':result})
        except Exception as exc:
            steps.append({'name':'推送线索','ok':False,'message':f'{type(exc).__name__}: {exc}'})
            return Response({'ok':False,'steps':steps},status=502)

    @action(detail=False, methods=['get'], url_path='clues')
    def clues(self, request):
        """开发用户查看内部结果转换后的结构化违规线索。"""
        if not _is_developer_request(request):
            return Response({'detail': '仅开发用户可查看违规结果线索。'}, status=status.HTTP_403_FORBIDDEN)

        queryset = self.filter_queryset(self.get_queryset()).select_related('task', 'rule').defer(
            'task__rule_issues', 'task__hospitalization_ids', 'rule__rule_code', 'rule__logic_expression',
        )
        queryset = _filter_by_clue_rule(queryset, request.query_params.get('rule_keyword'))
        results = list(queryset)
        diagnosis_lists = _load_diagnosis_lists(results)
        clues = _merge_clues([
            _build_clue(
                result,
                diagnosis_lists.get(_result_case_cache_key(result), []),
            )
            for result in results
        ])
        # 不使用全局分页器（其 PAGE_SIZE 固定为 10，且不接受 page_size），
        # 否则前端选择 50/100/200 条仍会始终只收到 10 条。
        paginator = CluePagination()
        page = paginator.paginate_queryset(clues, request, view=self)
        if page is not None:
            return paginator.get_paginated_response(page)
        return Response(clues)

    
    @action(detail=False, methods=['get'], url_path='download-json-report')
    def download_json_report(self, request):
        """下载指定任务和住院号的 JSON 格式违规报告。"""
        task_id = request.query_params.get('task_id')
        hospitalization_id = request.query_params.get('hospitalization_id')
        
        if not hospitalization_id:
            return Response({'error': '缺少hospitalization_id参数'}, status=status.HTTP_400_BAD_REQUEST)
        
        # 构建查询条件 - 必须同时指定task_id和hospitalization_id以确保数据准确性
        if not task_id:
            return Response({'error': '缺少task_id参数'}, status=status.HTTP_400_BAD_REQUEST)
            
        results = Result.objects.filter(
            Q(hospitalization_id=hospitalization_id) | Q(previous_hospitalization_id=hospitalization_id),
            task_id=task_id,
        ).select_related('rule')
        
        violations_data = []
        for result in results:
            violations_data.append({
                "住院号": result.hospitalization_id,
                **({"关联住院号": result.hospitalization_ids} if result.previous_hospitalization_id else {}),
                "违规项目": result.violation_item,
                "违规原因": result.reason,
                "有关依据": result.rule.description if result.rule else "N/A"
            })
        
        task = Task.objects.only('rule_issues').filter(pk=task_id).first()
        issues = report_issues(task, hospitalization_id) if task else []
        json_string = json.dumps(report_json(violations_data, issues), ensure_ascii=False, indent=2)
        response = HttpResponse(json_string, content_type='application/json; charset=utf-8')
        filename = f"违规报告_任务{task_id}_{hospitalization_id}.json"
        response['Content-Disposition'] = f"attachment; filename*=utf-8''{quote(filename)}"
        return response
    
    @action(detail=False, methods=['get'], url_path='download-txt-report')
    def download_txt_report(self, request):
        """下载指定任务和住院号的 TXT 格式文本报告。"""
        task_id = request.query_params.get('task_id')
        hospitalization_id = request.query_params.get('hospitalization_id')
        
        if not hospitalization_id:
            return Response({'error': '缺少hospitalization_id参数'}, status=status.HTTP_400_BAD_REQUEST)
        
        # 构建查询条件 - 必须同时指定task_id和hospitalization_id以确保数据准确性
        if not task_id:
            return Response({'error': '缺少task_id参数'}, status=status.HTTP_400_BAD_REQUEST)
            
        results = Result.objects.filter(
            Q(hospitalization_id=hospitalization_id) | Q(previous_hospitalization_id=hospitalization_id),
            task_id=task_id,
        ).select_related('rule')
        
        task = Task.objects.only('rule_issues').filter(pk=task_id).first()
        issues = report_issues(task, hospitalization_id) if task else []
        if issues and not results.exists():
            report_content = '本次审核未产生违规记录，部分或全部规则未完成。'
        elif not results.exists():
            report_content = f"住院号 {hospitalization_id} 在任务 {task_id or 'all'} 中未发现违规情况。"
        else:
            report_lines = [f"医保审核报告 - 任务{task_id or 'all'} - 住院号{hospitalization_id}", "=" * 60]
            for index, result in enumerate(results, 1):
                report_lines.append(f"\n--- 违规项 {index} ---")
                report_lines.append(f"项目: {result.violation_item}")
                report_lines.append(f"规则: {result.rule.description if result.rule else 'N/A'}")
                report_lines.append(f"违规原因: {result.reason}")
            report_lines.append("\n" + "=" * 60)
            report_lines.append(f"总结: 住院号 {hospitalization_id} 共发现 {results.count()} 项违规")
            report_lines.append("=" * 60)
            report_content = "\n".join(report_lines)
        
        report_content = report_text(report_content, issues)
        response = HttpResponse(report_content, content_type='text/plain; charset=utf-8')
        filename = f"审核报告_任务{task_id}_{hospitalization_id}.txt"
        response['Content-Disposition'] = f"attachment; filename*=utf-8''{quote(filename)}"
        return response
