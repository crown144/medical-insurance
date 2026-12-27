"""Build a portable snapshot of saved rules and the data paths they reference."""

from collections import Counter, defaultdict
from copy import copy
from engine.rule_locations import issues_with_locations, static_diagnostics

from django.utils import timezone

from rules.serializers import RuleSerializer
from tasks.models import Task, TaskRule
from sql_analysis.models import SQLRule

from .dependency_analysis import inspect_case_rule
from .dependency_sources import HAINAN_EXPORT_TABLE, case_dependency_source
from .sql_dependencies import inspect_sql_dependencies


TASK_RULE_TYPES = {'超限定用药', '超标准收费', '重复收费', '其他类型', '其他', '挂床住院', '分解住院'}


def _export_case_rule(rule):
    data = dict(RuleSerializer(rule).data)
    feedback = getattr(rule, 'uses_feedback', False)
    source = '任务反馈' if feedback else '规则库'
    diagnostics = static_diagnostics(rule.rule_code or '', source, feedback)
    if data.get('code_source') == 'runtime_compatibility':
        data['original_code_diagnostics'] = diagnostics
        rule = copy(rule)
        rule.rule_code = data['rule_code']
        diagnostics = static_diagnostics(rule.rule_code, '运行时兼容代码')
    analysis = inspect_case_rule(rule)
    paths = analysis.pop('dependency_paths')
    return {
        **data,
        'match_field': rule.match_field,
        'match_value': rule.match_value,
        **analysis,
        'code_diagnostics': diagnostics,
        'dependencies': [case_dependency_source(path, basis) for path, basis in paths.items()],
    }


def _export_sql_rule(rule):
    return {
        'id': rule.id,
        'rule_name': rule.rule_name,
        'rule_type': rule.rule_type,
        'description': rule.description,
        'remark': rule.remark,
        'sql_content': rule.sql_content,
        'created_at': rule.created_at,
        'updated_at': rule.updated_at,
        **inspect_sql_dependencies(rule.sql_content),
    }


def build_rule_export(queryset, task=None):
    scope = {'kind': 'all_rules'}
    overrides = {}
    task_errors = defaultdict(list)
    if task is not None:
        overrides = dict(TaskRule.objects.filter(task_id=task['id'], feedback_code__isnull=False)
                         .values_list('rule_id', 'feedback_code'))
        snapshot = Task.objects.only('rule_issues').filter(pk=task['id']).first()
        if snapshot:
            for issue in issues_with_locations(snapshot):
                if issue.get('diagnostic'):
                    task_errors[issue['rule_id']].append({
                        **issue['diagnostic'], 'affected_count': len(issue.get('hospitalization_ids', [])),
                    })
    rows = []
    for rule in queryset.iterator():
        if overrides.get(rule.pk):
            rule.rule_code = overrides[rule.pk]
            rule.uses_feedback = True
        row = _export_case_rule(rule)
        if task is not None:
            row['task_diagnostics'] = task_errors[rule.rule_id]
        if overrides.get(rule.pk):
            row['code_source'] = 'task_feedback'
        rows.append(row)
    sql_rows = []
    if task is None:
        sql_rows = [_export_sql_rule(rule) for rule in SQLRule.objects.order_by('id').iterator()]
    else:
        selected_schemas = task['selected_schemas'] or []
        selected = set(selected_schemas)
        if '其他类型' in selected:
            selected.add('其他')
        selected &= TASK_RULE_TYPES
        for row in rows:
            row['selected_for_task'] = row['type'] in selected
        scope = {
            'kind': 'task_rules',
            'task_id': task['id'],
            'selected_schemas': selected_schemas,
            'data_source': task['data_source'],
        }
    summary = {
        'audit_rules': len(rows),
        'enabled': sum(row['enabled'] for row in rows),
        'disabled': sum(not row['enabled'] for row in rows),
        'execution_status_counts': dict(Counter(row['execution_status'] for row in rows)),
        'enabled_without_code': sum(row['enabled'] and row['execution_status'] == 'no_code' for row in rows),
        'rules_with_code_diagnostics': sum(bool(row['code_diagnostics']) for row in rows),
        'sql_rules': len(sql_rows),
    }
    if task is not None:
        summary['selected_for_task'] = sum(row['selected_for_task'] for row in rows)

    return {
        'schema_version': 1,
        'exported_at': timezone.now().isoformat(),
        'scope': scope,
        'summary': summary,
        'source_notes': {
            'audit_rules': '任务导出优先使用已确认的反馈代码，其他规则使用规则库当前定义。',
            'sql_rules': 'SQL 分析规则库 sql_analysis_sqlrule，各规则在原 ODS 源库独立执行。',
            'hainan_emr': f'海南病历库 {HAINAN_EXPORT_TABLE}.json_content，按机构代码和住院号定位，可用病种名称区分同号记录。',
            'legacy_ods': '原 ODS 数据源，按现有适配器查询或 SQL 定义核对表和列。',
            'dependencies': '静态识别的字段、配置和推定线索。是否必需、可替代或有有效值需按规则及源数据核验。',
            'execution_status': '代码存在和入口检查是静态结果，实际执行与取值需另行验证。',
            'code_diagnostics': '按当前执行代码静态检查，行号从 1 开始。运行时修复前的错误见 original_code_diagnostics。',
            'task_diagnostics': '指定任务导出时附上已记录的报错位置和影响例数，旧记录的当前代码仅供参考。',
        },
        'rules': rows,
        'sql_rules': sql_rows,
    }
