"""Task-local code, with a signed proposal bound to one version of one result."""
import hashlib
import json

from django.core import signing
from django.utils.crypto import constant_time_compare
from engine.rule_compat import effective_code

from engine.split_admission import (
    HAINAN_BASIS, HAINAN_SPLIT_DESCRIPTION, SPLIT_RULE_ID, hainan_split_code,
)
from rules.services.agenta_service import RuleCompilationError
from .models import Task, TaskRule


TOKEN_SALT = 'medical-audit.rule-feedback.v1'
TOKEN_TTL = 15 * 60


def effective_task_rule(task, link):
    """Apply the source-specific template in memory. Keep all database versions intact."""
    rule = link.rule
    if link.feedback_code:
        rule.rule_code = link.feedback_code
        rule.uses_feedback = True
    else:
        code = effective_code(rule)
        if code != rule.rule_code:
            rule.runtime_source = '运行时兼容代码'
        rule.rule_code = code
    if task.data_source == Task.DataSource.HAINAN_EMR and rule.rule_id == SPLIT_RULE_ID:
        if hainan_split_code(rule.rule_code) != rule.rule_code:
            rule.runtime_source = '三医分解住院模板'
        rule.rule_code = hainan_split_code(rule.rule_code)
        rule.description = HAINAN_SPLIT_DESCRIPTION
    return rule


def task_rules_with_code(task):
    links = TaskRule.objects.filter(task=task).select_related('rule').order_by('rule_id')
    for link in links:
        yield effective_task_rule(task, link)


def revision_key(task, link):
    rule = link.rule
    data = [task.pk, task.data_source, task.mdc_org_cd, task.dss_nm, task.hospitalization_ids,
            task.selected_schemas, link.pk, rule.pk, rule.rule_id, rule.type, rule.is_deleted,
            rule.status, rule.description, rule.drug_name, rule.rule_code, link.feedback_code]
    if task.data_source == Task.DataSource.HAINAN_EMR and rule.rule_id == SPLIT_RULE_ID:
        data.extend([HAINAN_BASIS, 'same-facility-history-v1'])
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()


def read_proposal(token, *, for_worker=False):
    if not isinstance(token, str) or not token or len(token) > 128_000:
        raise RuleCompilationError('缺少有效的修改预览。', 400)
    try:
        # The queue may wait longer than the interactive confirmation period.
        return signing.loads(token, salt=TOKEN_SALT, max_age=None if for_worker else TOKEN_TTL)
    except signing.BadSignature:
        raise RuleCompilationError('修改预览已过期或无效，请重新生成。', 409) from None


def check_proposal(task, proposal, *, lock=False):
    links = TaskRule.objects.select_related('rule')
    if lock:
        links = links.select_for_update()
    link = links.filter(task=task, rule_id=proposal['rule']).first()
    if (task.pk != proposal['task'] or not link
            or not constant_time_compare(proposal['version'], revision_key(task, link))
            or not task.results.filter(pk=proposal['result'], rule_id=link.rule_id).exists()):
        raise RuleCompilationError('任务、结果或规则已变化，请刷新后重新生成。', 409)
    return link
