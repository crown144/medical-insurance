import logging
import json
import os
import re
from datetime import datetime
from copy import copy
from tempfile import SpooledTemporaryFile
from celery import shared_task
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.db import transaction, close_old_connections
from django.conf import settings
from cases.models import Case
from cases.hainan import get_hainan_task_case, prepare_hainan_rule_context, save_hainan_history_case

from data_adapter.emr_db import HainanEmrError
from data_adapter.medical_api import MedicalAPI
from data_adapter.source_db import get_source_db_config

from .models import Task
from .rule_versions import check_proposal, read_proposal, task_rules_with_code
from rules.services.agenta_service import RuleCompilationError
from results.models import Result, Highlight
from engine.over_standard_v2 import execute_db_rules
from engine.rule_locations import code_version, export_source
from engine.split_admission import HAINAN_BASIS, SPLIT_TYPE, split_contexts, split_fields
from engine.split_history import HistoryReview
logger = logging.getLogger(__name__)
QUEUED_SUMMARY = '任务已加入队列，等待执行...'


def queue_audit(task):
    """Reserve the task once. Keep its original state for broker failure recovery."""
    if task.status == Task.Status.RUNNING or (
            task.status == Task.Status.PENDING and task.summary == QUEUED_SUMMARY):
        raise RuleCompilationError('任务正在执行或已排队，请勿重复提交。', 409)
    updated = Task.objects.filter(pk=task.pk, status=task.status, summary=task.summary).update(
        status=Task.Status.PENDING, summary=QUEUED_SUMMARY, self_reflection='', rule_issues=[],
    )
    if not updated:
        raise RuleCompilationError('任务状态已变化，请刷新后重试。', 409)


def dispatch_audit(task, **kwargs):
    try:
        run_audit_task.delay(task.pk, **kwargs)
    except Exception:
        Task.objects.filter(pk=task.pk, status=Task.Status.PENDING, summary=QUEUED_SUMMARY).update(
            status=task.status, summary=task.summary, self_reflection=task.self_reflection,
            rule_issues=task.rule_issues,
        )
        raise RuleCompilationError('任务队列暂时不可用，请重试。', 503) from None


def _normalize_discharge_date(patient_json):
    """返回可写入 Result.discharge_date 的标准时间；无法识别时返回空值。"""
    if not isinstance(patient_json, dict):
        return None

    discharge_record = patient_json.get('出院记录') or {}
    basic_info = patient_json.get('基本信息') or {}
    raw_value = (
        discharge_record.get('出院日期')
        if isinstance(discharge_record, dict) else None
    ) or (
        basic_info.get('出院日期')
        if isinstance(basic_info, dict) else None
    )
    if not raw_value:
        return None

    if isinstance(raw_value, datetime):
        parsed = raw_value
    else:
        text = str(raw_value).strip()
        if not text or text.lower() in {'xxx', 'none', 'null', '文本中未提及该内容'}:
            return None

        parsed = parse_datetime(text)
        if parsed is None:
            parsed_date = parse_date(text)
            if parsed_date is not None:
                parsed = datetime.combine(parsed_date, datetime.min.time())

        if parsed is None:
            chinese_match = re.fullmatch(
                r'(\d{4})年(\d{1,2})月(\d{1,2})日'
                r'(?:\s*(\d{1,2})时(?:(\d{1,2})分)?(?:(\d{1,2})秒)?)?',
                text,
            )
            if chinese_match:
                year, month, day, hour, minute, second = chinese_match.groups()
                try:
                    parsed = datetime(
                        int(year), int(month), int(day),
                        int(hour or 0), int(minute or 0), int(second or 0),
                    )
                except ValueError:
                    parsed = None

        if parsed is None:
            logger.warning('病历出院日期格式无法识别，结果将不写入出院日期：%r', raw_value)
            return None

    if timezone.is_naive(parsed):
        return timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def _fallback_task_self_reflection(requested_count, processed_count, rule_count, total_violation_count):
    """模型输出不合规或不可用时，按任务统计生成固定格式的中文自检结果。"""
    needs_attention = requested_count != processed_count or rule_count <= 0
    conclusion = '提示关注。' if needs_attention else '通过。'
    verification = (
        f'计划处理{requested_count}例，实际处理{processed_count}例，'
        f'关联规则{rule_count}条，已固化违规{total_violation_count}条。'
    )
    suggestion = '请人工确认任务配置与执行结果。' if needs_attention else '无需额外处理。'
    return f'结论：{conclusion}\n核验：{verification}\n建议：{suggestion}'


def _normalize_task_self_reflection(raw_text, requested_count, processed_count, rule_count, total_violation_count):
    """只接受三行中文自检结论，屏蔽模型可能返回的推理过程或英文内容。"""
    fallback = _fallback_task_self_reflection(
        requested_count, processed_count, rule_count, total_violation_count
    )
    if not raw_text:
        return fallback

    labels = {}
    for raw_line in str(raw_text).replace('\r', '').split('\n'):
        line = raw_line.strip().replace('**', '')
        matched = re.match(r'^(?:[-*]\s*)?(结论|核验|建议)\s*[：:]\s*(.+)$', line)
        if not matched:
            continue
        label, value = matched.groups()
        value = value.strip()
        # 跳过模型复述提示词时常见的“通过 或 提示关注”“说明已核验”等说明性行。
        if not value or len(value) > 180 or re.search(r'[A-Za-z]', value):
            continue
        if label == '结论' and value not in ('通过', '通过。', '提示关注', '提示关注。'):
            continue
        labels[label] = value

    if set(labels) != {'结论', '核验', '建议'}:
        return fallback

    result = f"结论：{labels['结论']}\n核验：{labels['核验']}\n建议：{labels['建议']}"
    if len(result) > 300 or re.search(r'[A-Za-z]', result):
        return fallback
    return result


def build_task_self_reflection(task, processed_count, total_violation_count, rule_count):
    """生成任务级轻量计算自检文本；仅保存三行中文结果，不保存模型推理过程。"""
    requested_count = len(task.hospitalization_ids or [])
    prompt = f"""你是医保审查任务的计算自检助手。仅依据以下任务统计进行辅助核验，不得重算病历、不得判断新增违规、不得修改既有结论。

任务ID：{task.id}
审查方案：{', '.join(task.selected_schemas or []) or '未选择'}
关联规则数：{rule_count}
计划处理病例数：{requested_count}
实际处理病例数：{processed_count}
已固化违规数：{total_violation_count}

【严格输出限制】
只输出中文最终结果，且必须恰好三行。不得输出英文、分析、推理过程、思考过程、草稿、标题、Markdown 或任何额外文字。
结论：通过。或 提示关注。
核验：写明计划与实际病例数、关联规则数的核验结果。
建议：无异常写“无需额外处理。”；病例数不一致或规则数为零时写“请人工确认任务配置与执行结果。”
"""
    try:
        from openai import OpenAI

        client = OpenAI(
            api_key=getattr(settings, 'RULE_IMPORT_LLM_API_KEY', '') or 'EMPTY',
            base_url=getattr(settings, 'RULE_IMPORT_LLM_BASE_URL', ''),
            timeout=20,
        )
        response = client.chat.completions.create(
            model=getattr(settings, 'RULE_IMPORT_LLM_MODEL_EXTRACT', 'qwen'),
            messages=[
                {
                    'role': 'system',
                    'content': '你只输出最终三行中文结论，绝不输出分析、推理、思考过程或英文。',
                },
                {'role': 'user', 'content': prompt},
            ],
            temperature=0,
            max_tokens=180,
        )
        reflection = (response.choices[0].message.content or '').strip()
        return _normalize_task_self_reflection(
            reflection, requested_count, processed_count, rule_count, total_violation_count
        )
    except Exception as exc:  # noqa: BLE001 - 自检是辅助能力，必须隔离模型故障
        logger.warning('任务 %s 计算自检未生成: %s', task.id, exc)
        return _fallback_task_self_reflection(
            requested_count, processed_count, rule_count, total_violation_count
        )


def get_patient_data(hospitalization_id: str, mdc_org_cd: str = None):
    """
    数据获取辅助函数，增加了缓存逻辑，并通过“猴子补丁”注入配置。
    """
    # --- 1. 尝试从缓存读取 ---
    cache_key = f"{mdc_org_cd}:{hospitalization_id}" if mdc_org_cd else hospitalization_id
    try:
        case = Case.objects.get(pk=cache_key)
        logger.info(f"成功从缓存表 (cases_case) 中命中病历: {hospitalization_id}")
        return case.json_content
    except Case.DoesNotExist:
        logger.info(f"缓存未命中，需要从数据源获取病历: {hospitalization_id}")
        pass

    # --- 2. 从数据源获取 ---
    patient_json = None
    is_local_dev = getattr(settings, 'LOCAL_DEV_MODE', False)

    try:
        if is_local_dev:
            # 本地开发模式：从本地文件读取
            logger.info(f"本地模式: 尝试从文件加载 {hospitalization_id}.json")
            base_dir = settings.BASE_DIR
            file_path = os.path.join(base_dir, "mock_patient_data", f"{hospitalization_id}.json")
            if os.path.exists(file_path):
                with open(file_path, 'r', encoding='utf-8') as f:
                    patient_json = json.load(f)
                    logger.info(f"成功加载模拟文件: {hospitalization_id}.json")
            else:
                raise FileNotFoundError(f"本地模拟数据文件 {hospitalization_id}.json 不存在。")
        
        else:
            logger.info(f"生产模式: 从统一源库配置获取住院号 {hospitalization_id} 的病历")
            medical_api = MedicalAPI(db_config=get_source_db_config())
            result = medical_api.get_patient_final_json_data(hospitalization_id, mdc_org_cd)

            if result.get('success'):
                patient_json = result['json_data']
            else:
                raise ConnectionError(f"获取数据失败: {result.get('error')}")

    except Exception as e:
        logger.error(f"从数据源获取 {hospitalization_id} 失败: {e}")
        raise e
    # --- 3. 获取到新数据后，更新或创建缓存 ---
    if patient_json:
        try:
            Case.objects.update_or_create(
                hospitalization_id=cache_key,
                defaults={'json_content': patient_json}
            )
            logger.info(f"已将病历 {hospitalization_id} 写入/更新到缓存表 (cases_case)。")
        except Exception as cache_error:
            logger.error(f"写入病历缓存 {hospitalization_id} 失败: {cache_error}")
    
    return patient_json


def _save_violation(task, rule, hos_id, result, discharge_date, history=None):
    with transaction.atomic():
        if history is not None and rule.type == SPLIT_TYPE:
            previous = result['item']['hospitalization_ids'][0]
            if previous not in history.anchors:
                save_hainan_history_case(task, previous, history.document(previous))
        saved = Result.objects.create(
            task=task, rule=rule, hospitalization_id=hos_id,
            previous_hospitalization_id=(
                result['item']['hospitalization_ids'][0] if rule.type == SPLIT_TYPE else None
            ),
            reason=str(result.get('reason', result.get('problem', 'N/A'))),
            violation_item=json.dumps(result.get('item', {}), ensure_ascii=False, default=str),
            discharge_date=discharge_date,
        )
        for highlight in result.get('highlights', []):
            Highlight.objects.create(
                result=saved, field_path=highlight.get('field_path', 'N/A'),
                highlighted_text=str(highlight.get('highlighted_text', '')),
            )


@shared_task
def run_audit_task(task_id, *, feedback_token=None):
    close_old_connections()
    task = None
    issues = {}
    pending = proposal = history = None
    try:
        with transaction.atomic():
            task = Task.objects.select_for_update().get(id=task_id)
            if task.status == Task.Status.RUNNING:
                logger.warning(f"任务 {task_id} 已在运行，本次调度跳过。")
                task = None
                return
            if feedback_token and (task.status != Task.Status.PENDING or task.summary != QUEUED_SUMMARY):
                return
            task.status = Task.Status.RUNNING
            task.started_at = timezone.now()
            task.completed_at = None
            task.summary = "任务开始执行..."
            task.self_reflection = ''
            task.rule_issues = []
            task.save()
            if not feedback_token:
                task.results.all().delete()

        if feedback_token:
            proposal = read_proposal(feedback_token, for_worker=True)
            check_proposal(task, proposal)
            # Keep the previous result set available while running. Spill large
            # batches to a private, automatically removed temporary file.
            pending = SpooledTemporaryFile(max_size=4 * 1024 * 1024, mode='w+t', encoding='utf-8')

        logger.info(f"开始执行任务 ID: {task.id}, 名称: {task.name}")
        schemas = set(task.selected_schemas)
        if '其他类型' in schemas:
            schemas.add('其他')
        kinds = ('超限定用药', '超标准收费', '重复收费', '其他类型', '其他', '挂床住院', SPLIT_TYPE)
        groups = {kind: [] for kind in kinds if kind in schemas}
        rules = {}
        previous_split_rules = []
        for rule in task_rules_with_code(task):
            if rule.type in groups and not rule.is_deleted:
                if proposal and proposal['rule'] == rule.pk:
                    if rule.type == SPLIT_TYPE:
                        previous_split_rules.append(copy(rule))
                    rule.rule_code = proposal['code']
                    rule.uses_feedback = True
                groups[rule.type].append(rule)
                rules[rule.rule_id] = rule
        if not task.hospitalization_ids:
            raise ValueError('任务没有可审核的住院号。')
        if not rules:
            raise ValueError('任务没有与所选审核方案匹配的规则。')
        if proposal and not any(rule.pk == proposal['rule'] for rule in rules.values()):
            raise ValueError('修改的规则已不在本次审核范围内。')

        processed_count = 0
        total_violation_count = 0
        successful_checks = 0
        case_failures = 0
        mdc_org_cd = (task.mdc_org_cd or getattr(settings, 'SOURCE_MDC_ORG_CD', '') or '').strip()
        uses_hainan = task.data_source == Task.DataSource.HAINAN_EMR

        split_rules = groups.pop(SPLIT_TYPE, [])
        snapshots = {}
        pending_pairs = set()
        if uses_hainan and split_rules and proposal:
            pending_pairs = set(task.results.filter(rule__type=SPLIT_TYPE).exclude(
                previous_hospitalization_id__isnull=True,
            ).values_list('previous_hospitalization_id', 'hospitalization_id'))

        captured_versions = set()

        def record_issue(hos_id, failed_rules, rule, reason):
            # One failed check per rule/anchor, even if several pairs fail.
            if rule.rule_id in failed_rules:
                return
            failed_rules.add(rule.rule_id)
            detail = getattr(reason, 'diagnostic', None)
            key = (rule.rule_id, str(reason), json.dumps(detail, ensure_ascii=False, sort_keys=True))
            issue = issues.setdefault(key, {
                'rule_id': rule.rule_id, 'name': rule.drug_name or rule.description,
                'type': rule.type, 'reason': str(reason), 'hospitalization_ids': [],
                **({'diagnostic': detail} if detail else {}),
            })
            # Keep one snapshot per failing version, regardless of the number of
            # visits or failure sites. Never capture the patient context or traceback.
            code = getattr(reason, 'code', rule.rule_code or '')
            version = code_version(code)
            if (rule.rule_id, version) not in captured_versions:
                issue['code_snapshot'] = {
                    'code': export_source(code), 'version': version,
                    'description': rule.description,
                    'source': (detail or {}).get('source') or (
                        '任务反馈' if getattr(rule, 'uses_feedback', False)
                        else getattr(rule, 'runtime_source', '规则库')),
                }
                captured_versions.add((rule.rule_id, version))
            if not detail:
                issue['snapshot_version'] = version
            issue['hospitalization_ids'].append(str(hos_id))

        def audit(hos_id, context, discharge_date, kind, selected, failed_rules):
            nonlocal total_violation_count

            def on_error(rule, reason):
                record_issue(hos_id, failed_rules, rule, reason)

            violations = execute_db_rules(
                context, rule_type=kind, target_rules=selected, on_error=on_error,
            )
            for violation in violations:
                rule = rules[violation['ruleId']]
                if uses_hainan and kind == SPLIT_TYPE:
                    violation['item']['诊断口径'] = HAINAN_BASIS
                    previous = violation['item']['hospitalization_ids'][0]
                    violation['item']['前次来源'] = '本任务' if previous in snapshots else '三医历史住院'
                    if HAINAN_BASIS not in violation['reason']:
                        violation['reason'] = f'疑似分解住院（{HAINAN_BASIS}）。' + violation['reason']
                try:
                    if pending is None:
                        _save_violation(task, rule, hos_id, violation, discharge_date, history)
                    else:
                        pending.write(json.dumps([hos_id, violation, discharge_date], ensure_ascii=False,
                                                 default=str) + '\n')
                except Exception:
                    logger.exception('任务 %s 规则 %s 的结果保存失败', task.id, rule.rule_id)
                    on_error(rule, '审核结果保存失败。')
                else:
                    total_violation_count += 1
                    if history is not None and kind == SPLIT_TYPE:
                        history.hit_pairs.add((previous, hos_id))

        # --- 2. 循环处理每个住院号 ---
        for hos_id in task.hospitalization_ids:
            failed_rules = set()
            finished_rules = set()

            try:
                logger.info(f"--- 正在处理住院号: {hos_id} ---")
                if uses_hainan:
                    patient_json = get_hainan_task_case(task, hos_id, for_audit=True)
                    if patient_json is None:
                        raise HainanEmrError('海南三医病历未找到。')
                else:
                    patient_json = get_patient_data(hos_id, mdc_org_cd)
                    if not patient_json or patient_json.get('error'):
                        raise HainanEmrError('原始医疗库未返回有效病历。')

                # Capture the original visit, before list-only section validation
                # or an unrelated editable rule can remove or modify its fields.
                visit = split_fields(patient_json, mdc_org_cd, hainan=uses_hainan) if split_rules else None
                if uses_hainan:
                    patient_json = prepare_hainan_rule_context(patient_json)
                discharge_date = _normalize_discharge_date(patient_json)
                for kind, selected in groups.items():
                    if not selected:
                        continue
                    audit(hos_id, patient_json, discharge_date, kind, selected, failed_rules)
                    finished_rules.update(rule.rule_id for rule in selected if rule.rule_id not in failed_rules)
                if split_rules:
                    snapshots[str(hos_id)] = visit
                processed_count += 1

            except Exception as exc:
                reason = str(exc) if isinstance(exc, HainanEmrError) else '病历读取或处理失败。'
                case_failures += 1
                logger.warning('任务 %s 病历处理失败 (%s)', task.id, type(exc).__name__)
                for rule in rules.values():
                    if rule.rule_id not in failed_rules and rule.rule_id not in finished_rules:
                        record_issue(hos_id, failed_rules, rule, reason)
            successful_checks += len(finished_rules)

        # Cross-admission checks run after all requested cases have been read.
        # No full medical record needs to be kept in memory between visits.
        if uses_hainan and split_rules:
            history = HistoryReview(snapshots, mdc_org_cd, task.hospitalization_ids,
                                    split_rules + previous_split_rules)
            checks = history.contexts()
        else:
            checks = split_contexts(snapshots, mdc_org_cd)
        for hos_id, problem, contexts in checks:
            failed_rules = set()
            if problem:
                for rule in split_rules:
                    record_issue(hos_id, failed_rules, rule, problem)
            for context in contexts:
                discharge_date = timezone.make_aware(context['本次住院']['出院时间'])
                audit(hos_id, context, discharge_date, SPLIT_TYPE, split_rules, failed_rules)
                if not failed_rules:
                    pending_pairs.discard((context['前次住院']['住院号'], hos_id))
            successful_checks += len(split_rules) - len(failed_rules)

        failed_checks = sum(len(row['hospitalization_ids']) for row in issues.values())
        if failed_checks:
            self_reflection = (
                f'结论：提示关注。\n核验：完成 {successful_checks} 次规则审核，'
                f'未完成 {failed_checks} 次，病历处理失败 {case_failures} 例。\n'
                '建议：请核对报告中的未完成项，补齐后重新计算。'
            )
        elif uses_hainan and split_rules and not any(groups.values()):
            self_reflection = '按出院主诊断初筛，疑似线索需要人工复核。'
        else:
            self_reflection = build_task_self_reflection(
                task=task, processed_count=processed_count,
                total_violation_count=total_violation_count, rule_count=len(rules),
            )
        status = Task.Status.COMPLETED if successful_checks else Task.Status.FAILED
        if not successful_checks:
            outcome = '未能完成任何规则审核。'
        elif issues:
            outcome = '审核部分完成。'
        else:
            outcome = '任务完成。'
        summary = (
            f'{outcome}共处理 {processed_count}/{len(task.hospitalization_ids)} 个病例，'
            f'发现 {total_violation_count} 项违规。'
        )
        if uses_hainan and split_rules:
            if not any(groups.values()):
                summary = (f'{outcome}共处理 {processed_count}/{len(task.hospitalization_ids)} 个病例，'
                           f'发现 {total_violation_count} 条疑似分解住院线索。')
            detail = f'分解住院采用{HAINAN_BASIS}。' + history.summary()
            summary += detail
            self_reflection = detail + '\n' + (self_reflection or '')
        if issues:
            first = next(iter(issues.values()))
            summary += (
                f"未完成 {failed_checks} 次规则审核。规则 {first['rule_id']} {first['reason']}"
                "详见下载报告。"
            )
        with transaction.atomic():
            if proposal:
                current = Task.objects.select_for_update().get(pk=task_id)
                link = check_proposal(current, proposal, lock=True)
                if pending_pairs:
                    raise ValueError('原分解住院线索涉及的住院对未完整复核，请核对历史病历。')
                failed_visits = {visit for row in issues.values() if row['rule_id'] == link.rule.rule_id
                                 for visit in row['hospitalization_ids']}
                # Missing unrelated cases already appear in the issue report. They
                # must not prevent correcting a result that was fully reassessed.
                if not successful_checks or (failed_visits and any(
                    primary in failed_visits or previous in failed_visits
                    for primary, previous in task.results.filter(rule_id=link.rule_id).values_list(
                        'hospitalization_id', 'previous_hospitalization_id',
                    ).iterator()
                )):
                    raise ValueError('原违规所涉病历未完成反馈规则审核，请查看病例问题。')
                link.feedback_code = proposal['code']
                link.save(update_fields=['feedback_code'])
                task.results.all().delete()
                pending.seek(0)
                for line in pending:
                    hos_id, violation, discharge_date = json.loads(line)
                    _save_violation(task, rules[violation['ruleId']], hos_id, violation, discharge_date, history)
            Task.objects.filter(pk=task_id).update(
                status=status, summary=summary, rule_issues=list(issues.values()),
                self_reflection=self_reflection, completed_at=timezone.now(),
            )

    except Task.DoesNotExist:
        logger.error(f"任务ID {task_id} 不存在，无法执行。")
        return

    except Exception as exc:
        logger.exception('任务 %s 执行失败', task_id)
        if task:
            message = str(exc) if isinstance(exc, ValueError) else '请检查任务配置和服务日志。'
            if feedback_token:
                message = '已保留原规则和原结果。' + message
            Task.objects.filter(pk=task_id).update(
                status=Task.Status.FAILED, summary=f'任务执行失败: {message}',
                rule_issues=list(issues.values()), completed_at=timezone.now(),
            )
    finally:
        if history is not None:
            history.close()
        if pending is not None:
            pending.close()
        close_old_connections()
