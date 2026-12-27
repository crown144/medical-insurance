"""Read-only checks shared by the task export and older management clients."""
from collections import Counter
from dataclasses import dataclass

from cases.hainan import hainan_case_cache_key, prepare_hainan_rule_context
from cases.hainan_rule_fields import rule_value
from cases.models import Case
from engine.over_standard_v2 import _upgrade_legacy_short_order_rule_code
from engine.rule_compat import check_expense_links
from engine.rule_diagnostics import RuleExecutionError
from engine.rule_locations import location, static_diagnostics
from rules.models import Rule
from rules.services.rule_export import TASK_RULE_TYPES
from .models import Task, TaskRule
from .rule_versions import effective_task_rule


@dataclass
class RuleCheck:
    rule: Rule
    source: str
    repaired: bool
    diagnostics: list
    original_errors: list
    saved_code: str
    execution_code: str

    @property
    def failed(self):
        return any(d['error_type'] for d in self.diagnostics)


def rule_checks(task):
    schemas = set(task.selected_schemas or [])
    if '其他类型' in schemas:
        schemas.add('其他')
    links = TaskRule.objects.filter(task=task, rule__type__in=schemas & TASK_RULE_TYPES)
    for link in links.select_related('rule').order_by('rule_id'):
        if link.rule.is_deleted:
            continue
        feedback = bool(link.feedback_code)
        saved = link.feedback_code or link.rule.rule_code or ''
        source = '任务反馈' if feedback else '规则库'
        rule = effective_task_rule(task, link)
        code = _upgrade_legacy_short_order_rule_code(rule.rule_code or '')
        repaired = code != saved
        original_errors = static_diagnostics(saved, source, feedback) if repaired else []
        if repaired:
            source = getattr(rule, 'runtime_source', '运行时兼容代码')
            if feedback:
                source = '任务反馈 · ' + source
        diagnostics = static_diagnostics(code, source, feedback)
        if not diagnostics:
            diagnostics = [location(code, '', '', source=source, basis='静态检查')]
        yield RuleCheck(rule, source, repaired, diagnostics, original_errors, saved, code)


FIELDS = (
    ('检查项目', '检查项目'), ('检验项目', '检验项目'), ('医嘱', 'ORDER_NO'),
    ('用药信息', '药品通用名'), ('用药信息', '药品名称'),
    ('收费报告', '收费日期'), ('收费报告', '收费项目名称'), ('收费报告', 'ORDER_NO'),
)
FIELD_NAMES = [key if module == key else f'{module}.{key}' for module, key in FIELDS] + ['其中含目录补名']
LINK_PROBLEM = '虚记费用关联或报告待核对'


def _coverage(record):
    ctx = prepare_hainan_rule_context(record)
    flags = {}
    for (module, field), name in zip(FIELDS, FIELD_NAMES):
        rows = ctx.get(module, [])
        if isinstance(rows, dict):
            rows = [r for group in rows.values() if isinstance(group, list) for r in group]
        valid = [r for r in rows if isinstance(r, dict) and rule_value(r.get(field)) is not None]
        flags[name] = bool(valid)
        if field == '药品通用名':
            flags['其中含目录补名'] = any(r.get('药品通用名来源') for r in valid)
    try:
        check_expense_links(ctx)
    except RuleExecutionError as exc:
        return flags, str(exc)
    return flags, ''


def case_checks(task, stats: Counter):
    """Bound working memory and never fetch a missing case from the live source."""
    visits = task.hospitalization_ids or []
    if task.data_source != Task.DataSource.HAINAN_EMR:
        for visit in visits:
            yield visit, '不适用（非三医任务）', {}, ''
        return
    for start in range(0, len(visits), 16):
        keys = [(v, hainan_case_cache_key(task, v)) for v in visits[start:start + 16]]
        records = dict(Case.objects.filter(pk__in=[k for _, k in keys]).values_list('pk', 'json_content'))
        for visit, key in keys:
            record = records.get(key)
            if not isinstance(record, dict) or not record or record.get('error'):
                yield visit, '无缓存' if key not in records else '缓存无效', {}, ''
                continue
            try:
                flags, problem = _coverage(record)
            except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
                yield visit, '缓存格式异常', {}, ''
                continue
            stats['缓存可读'] += 1
            stats.update(flags)
            stats[LINK_PROBLEM] += int(bool(problem))
            yield visit, '缓存可读', flags, problem
