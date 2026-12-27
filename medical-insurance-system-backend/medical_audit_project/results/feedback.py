"""Feedback endpoints only accept an opinion or a server-signed model proposal."""
import logging

from django.core import signing
from django.db import transaction
from rest_framework.response import Response

from accounts.auth import get_request_profile
from rules.services.agenta_service import RuleCompilationError
from rules.services.feedback_code import generate_revision
from tasks.models import Task, TaskRule
from tasks.rule_versions import TOKEN_SALT, check_proposal, effective_task_rule, read_proposal, revision_key
from tasks.tasks import dispatch_audit, queue_audit

logger = logging.getLogger(__name__)


def _idle(task):
    if task.status not in (Task.Status.COMPLETED, Task.Status.FAILED):
        raise RuleCompilationError('任务正在运行或等待执行，请完成后再反馈。', 409)


def _preview(result, user_id, data):
    text = data.get('feedback')
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1000:
        raise RuleCompilationError('请填写 1 至 1000 字的反馈意见。', 400)
    task = result.task
    _idle(task)
    link = TaskRule.objects.select_related('rule').filter(task=task, rule_id=result.rule_id).first()
    if not link or link.rule.is_deleted:
        raise RuleCompilationError('这条规则已删除或不再属于当前任务。', 409)
    version = revision_key(task, link)
    rule = effective_task_rule(task, link)
    schemas = set(task.selected_schemas or [])
    if '其他类型' in schemas:
        schemas.add('其他')
    if rule.type not in schemas:
        raise RuleCompilationError('当前任务已不再启用该审核方案。', 409)
    original = rule.rule_code
    if not original.strip():
        raise RuleCompilationError('当前规则没有可修改的执行代码。')
    try:
        code = generate_revision(rule, original, text.strip())
    except RuleCompilationError:
        raise
    except Exception as exc:
        logger.warning('生成反馈版本失败 (%s)', type(exc).__name__)
        raise RuleCompilationError('模型未返回可用的修改，请稍后重试。', 502) from None

    token = signing.dumps({
        'user': user_id, 'task': task.pk, 'result': result.pk, 'rule': rule.pk,
        'version': version, 'code': code,
    }, salt=TOKEN_SALT, compress=True)
    return {'scope': 'task', 'original_code': original, 'proposed_code': code, 'token': token}


def _apply(result, user_id, data):
    token = data.get('token')
    proposal = read_proposal(token)
    if proposal['user'] != user_id or proposal['result'] != result.pk:
        raise RuleCompilationError('修改预览与当前用户或违规项不匹配。', 403)
    with transaction.atomic():
        task = Task.objects.select_for_update().get(pk=result.task_id)
        _idle(task)
        check_proposal(task, proposal, lock=True)
        queue_audit(task)
    # The worker rechecks the signed code and installs it together with the new
    # results. Broker errors, execution errors and stale previews leave both intact.
    dispatch_audit(task, feedback_token=token)
    logger.info('审核反馈已提交 user=%s task=%s rule=%s', user_id, task.pk, result.rule_id)
    return {'task_id': task.pk, 'status': 'pending'}


def rule_feedback(request, result, *, apply=False):
    profile = getattr(request, 'audit_profile', None) or get_request_profile(request)
    if not profile:
        return Response({'error': '请先登录。'}, status=401)
    data = request.data if isinstance(request.data, dict) else {}
    try:
        payload = (_apply if apply else _preview)(result, profile.user_id, data)
    except RuleCompilationError as exc:
        return Response({'error': str(exc)}, status=exc.status_code)
    except Task.DoesNotExist:
        return Response({'error': '任务已删除。'}, status=404)
    return Response(payload, status=202 if apply else 200, headers={'Cache-Control': 'private, no-store'})
