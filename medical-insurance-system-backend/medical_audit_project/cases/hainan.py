"""Load the same Hainan case snapshot for audit, preview and download."""

import hashlib
import json
import logging
from copy import deepcopy

from django.db import DatabaseError, transaction
from django.db.models import Exists
from django.utils.crypto import salted_hmac

from data_adapter.emr_db import InvalidEmrRecordError, get_hainan_emr_record
from rules.models import MedicalCode

from .hainan_rule_fields import project_hainan_rule_fields, rule_value
from .models import Case


_HAINAN_CACHE_PREFIX = 'hainan-emr:'


def is_hainan_cache_key(key):
    return str(key).strip().casefold().startswith(_HAINAN_CACHE_PREFIX)


def hainan_case_cache_key(task, hospitalization_id):
    identity = json.dumps([task.pk, task.mdc_org_cd, hospitalization_id, task.dss_nm], ensure_ascii=False)
    return _HAINAN_CACHE_PREFIX + hashlib.sha256(identity.encode('utf-8')).hexdigest()


def _history_cache_key(task, hospitalization_id):
    identity = json.dumps([task.pk, task.mdc_org_cd, hospitalization_id, task.dss_nm], ensure_ascii=False)
    digest = salted_hmac('cases.hainan.split-history', identity, algorithm='sha256').hexdigest()
    return _HAINAN_CACHE_PREFIX + 'history:' + digest


def save_hainan_history_case(task, hospitalization_id, record):
    """Save the raw prior visit in the same transaction as its split result."""
    # History can contain only a 病案首页, without the ordinary audit modules.
    if not isinstance(record, dict) or not record or record.get('error'):
        raise InvalidEmrRecordError('海南三医历史病历导出数据包含错误。')
    Case.objects.update_or_create(
        pk=_history_cache_key(task, hospitalization_id), defaults={'json_content': record},
    )


def get_hainan_history_case(task, hospitalization_id):
    """Read only a saved prior visit still linked to a selected visit by a split finding."""
    from engine.split_admission import SPLIT_TYPE

    if task.data_source != task.DataSource.HAINAN_EMR:
        return None
    matches = task.results.filter(
        rule__type=SPLIT_TYPE,
        previous_hospitalization_id=hospitalization_id,
        hospitalization_id__in=task.hospitalization_ids,
    )
    # Check the finding and read the snapshot in one statement. Never fetch
    # a missing historical visit from a live source or the ordinary case cache.
    return Case.objects.filter(
        Exists(matches), pk=_history_cache_key(task, hospitalization_id),
    ).values_list('json_content', flat=True).first()


def get_hainan_task_case(task, hospitalization_id, *, for_audit=False):
    cache_key = hainan_case_cache_key(task, hospitalization_id)
    if not for_audit:
        try:
            return Case.objects.get(pk=cache_key).json_content
        except Case.DoesNotExist:
            pass
    record = get_hainan_emr_record(task.mdc_org_cd, hospitalization_id, dss_nm=task.dss_nm or None)
    if record is None:
        return None
    if for_audit:
        validate_hainan_audit_case(record)
        case, _ = Case.objects.update_or_create(pk=cache_key, defaults={'json_content': record})
    else:
        case, _ = Case.objects.get_or_create(pk=cache_key, defaults={'json_content': record})
    return case.json_content


def _record_list(value):
    return isinstance(value, list) and all(isinstance(item, dict) for item in value)


def _medication_records(value):
    if isinstance(value, dict):
        return all(_record_list(group) for group in value.values())
    return _record_list(value)


class HainanRuleContext(dict):
    """Distinguish this export from the old source's 药物名称 convention."""


def _fill_alias(row, target, *sources):
    if rule_value(row.get(target)) is not None:
        return
    for key in sources:
        value = rule_value(row.get(key))
        if value is not None:
            row[target] = value
            return


def _medication_names(medications):
    groups = medications.values() if isinstance(medications, dict) else (medications,)
    missing = {}
    for group in groups:
        for row in group:
            _fill_alias(row, '药品名', 'CHRG_ITM_NM')
            _fill_alias(row, '药品名称', '药品名', '药物名称')
            _fill_alias(row, '药品通用名', 'DRG_CMN_NM', '药物通用名', '药品通用名称')
            _fill_alias(row, '药品国家编码', 'MDCR_DRG_CD_CTRY')
            code = rule_value(row.get('药品国家编码'))
            if (rule_value(row.get('药品通用名')) is None
                    and isinstance(code, str) and len(code) <= 100):
                missing.setdefault(code, []).append(row)
    if not missing:
        return
    # Only the immutable reference catalog, never a fuzzy name or a charge code.
    # A database error must not abort the other rules or poison a caller's transaction.
    try:
        with transaction.atomic():
            names = MedicalCode.objects.in_bulk(missing)
    except DatabaseError:
        logging.getLogger(__name__).warning('医保药品代码表查询失败，保留原始用药字段。')
        return
    for code, rows in missing.items():
        name = rule_value(names[code].name) if code in names else None
        if not name or '不在国家医保药品目录' in name:
            continue
        for row in rows:
            row['药品通用名'] = name
            row['药品通用名来源'] = '药品国家编码精确匹配国家医保药品名称'


def prepare_hainan_rule_context(record):
    """Expose equivalent source fields at the paths used by existing rules."""
    context = HainanRuleContext(deepcopy(record))
    # Keep the original snapshot for preview. A malformed section must not
    # prevent rules using the other sections from running.
    for name, validator in MODULES.items():
        if name in context and not validator(context[name]):
            del context[name]
    for row in context.get('医保信息', []):
        _fill_alias(row, '性别', 'GDR_NM')
    sexes = {rule_value(row.get('性别')) for row in context.get('医保信息', [])}
    sexes.discard(None)
    if len(sexes) == 1:
        sex = sexes.pop()
        for key in ('入院记录', '患者信息'):
            if context.get(key) is None:
                context[key] = {}
            section = context[key]
            if isinstance(section, dict) and rule_value(section.get('性别')) is None:
                section['性别'] = sex

    for row in context.get('诊断信息', []):
        icd_code = rule_value(row.get('ICD编码'))
        legacy_code = rule_value(row.get('ICD 编码'))
        if icd_code is not None and legacy_code is None:
            row['ICD 编码'] = icd_code
        elif legacy_code is not None and icd_code is None:
            row['ICD编码'] = legacy_code

    _medication_names(context.get('用药信息', []))
    for row in context.get('医嘱', []):
        _fill_alias(row, 'ORDER_NO', '医嘱号', 'ODR_NO')
        _fill_alias(row, '医嘱项目名称', 'ODR_ITM_NM')
        _fill_alias(row, 'APL_NO', '电子申请单编号')
    # Pairs from data_adapter.medical_configs. Keep fee rows in their
    # original form for the evidence snapshots whenever canonical keys exist.
    for row in context.get('收费报告', []):
        _fill_alias(row, 'ORDER_NO', '医嘱号', 'ODR_NO')
        _fill_alias(row, '费用类别', 'FEE_CGY_NM')
        for name, column in (('收费项目名称', 'CHRG_ITM_NM'), ('收费项目代码', 'CHRG_ITM_CD'),
                             ('收费日期', 'CHRG_DT'), ('项目数量', 'ITM_QTY')):
            _fill_alias(row, name, column)
    # The legacy rule iterates rows and reads fields on each row. Keep their
    # report ID, time and project together. Never invent an absent module.
    for section, alias, column in (('检查报告', '检查项目', 'EXAM_ITM_NM'),
                                   ('检验报告', '检验项目', 'TEST_ITM_NM')):
        if section in context:
            for row in context[section]:
                _fill_alias(row, alias, column)
                if section == '检验报告':
                    for name, raw in (('院内检验子项目名称', 'TEST_CHD_ITM_NM'), ('检测值', 'TEST_RSLT_VLU'),
                                      ('单位', 'TEST_RSLT_VLU_UNT'), ('正常值上限', 'NML_VLU_MAX')):
                        _fill_alias(row, name, raw)
                else:
                    for name, raw in (('检查时间', 'EXAM_DT'), ('检查部位', 'EXAM_PRT_NM'),
                                      ('检查项目类型', 'EXAM_ITM_TP_NM')):
                        _fill_alias(row, name, raw)
            if not _record_list(context.get(alias)) or not context[alias]:
                context[alias] = context[section]

    for key, value in project_hainan_rule_fields(context).items():
        context.setdefault(key, value)

    return context


MODULES = {
    '基本信息': lambda value: isinstance(value, dict) or _record_list(value),
    '入院记录': lambda value: isinstance(value, dict),
    '出院记录': lambda value: isinstance(value, dict),
    '首次病程记录': lambda value: isinstance(value, dict),
    '日常病程记录': _record_list,
    '诊断': _record_list,
    '诊断信息': _record_list,
    '手术记录': _record_list,
    '医嘱': _record_list,
    '护理记录': _record_list,
    '检查报告': _record_list,
    '病理报告': _record_list,
    '检验报告': _record_list,
    '医保信息': _record_list,
    '用药信息': _medication_records,
    '收费报告': _record_list,
}



def validate_hainan_audit_case(record):
    if not isinstance(record, dict) or record.get('error'):
        raise InvalidEmrRecordError('海南三医病历导出数据包含错误。')
    if not record.keys() & MODULES.keys():
        raise InvalidEmrRecordError('海南三医病历 JSON 缺少现有审核引擎支持的病历模块。')
