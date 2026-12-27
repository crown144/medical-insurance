"""Locate rule inputs in the configured patient sources without querying them."""

import re

from cases.hainan_rule_fields import (
    CHARGE_FIELDS,
    DIAGNOSIS_FIELDS,
    DOCUMENT_FIELDS,
    DOCUMENT_MODULES,
    ENCOUNTER_FIELDS,
    IMAGING_FIELDS,
    PATHOLOGY_FIELDS,
    PROCEDURE_FIELDS,
)
from data_adapter.medical_configs import build_converter_config, build_module_queries


HAINAN_EXPORT_TABLE = 'record_store_medicalrecordexport'
LEGACY_MODULES = {'收费报告': '收费', '医保信息': '医保', '检验报告': '检验',
                  '检查报告': '检查', '病理报告': '病理'}
PROJECTIONS = {
    'diagnoses': ('诊断信息', DIAGNOSIS_FIELDS),
    'charges': ('收费报告', CHARGE_FIELDS),
    'imaging_reports': ('检查报告', IMAGING_FIELDS),
    'pathology_reports': ('病理报告', PATHOLOGY_FIELDS),
    'procedures': ('手术记录', PROCEDURE_FIELDS),
    'record_summary': ('病案首页', {'rescue_count': '抢救次数'}),
}
ALIASES = {
    '入院记录.性别': ['医保信息.性别'],
    '患者信息.性别': ['医保信息.性别'],
    '诊断信息.ICD 编码': ['诊断信息.ICD编码'],
    '用药信息.药品名称': ['用药信息.药品名', '用药信息.药物名称', '用药信息.CHRG_ITM_NM'],
    '用药信息.药品通用名': ['用药信息.DRG_CMN_NM', '用药信息.药物通用名', '用药信息.药品通用名称',
                      '用药信息.药品国家编码', '用药信息.MDCR_DRG_CD_CTRY'],
    '医嘱.ORDER_NO': ['医嘱.医嘱号', '医嘱.ODR_NO'],
    '医嘱.医嘱项目名称': ['医嘱.ODR_ITM_NM'],
    '收费报告.ORDER_NO': ['收费报告.医嘱号', '收费报告.ODR_NO'],
    '收费报告.费用类别': ['收费报告.FEE_CGY_NM'],
    '检查报告.检查时间': ['检查报告.EXAM_DT'],
    '检查报告.检查部位': ['检查报告.EXAM_PRT_NM'],
    '检查报告.检查项目类型': ['检查报告.EXAM_ITM_TP_NM'],
    '检验报告.院内检验子项目名称': ['检验报告.TEST_CHD_ITM_NM'],
    '检验报告.检测值': ['检验报告.TEST_RSLT_VLU'],
    '检验报告.单位': ['检验报告.TEST_RSLT_VLU_UNT'],
    '检验报告.正常值上限': ['检验报告.NML_VLU_MAX'],
    '收费报告.收费日期': ['收费报告.CHRG_DT'],
    '收费报告.收费项目名称': ['收费报告.CHRG_ITM_NM'],
}
PROJECTION_FALLBACKS = {
    'encounter.sex_code': ['基本信息.性别代码'],
    'encounter.primary_icd10': ['基本信息.主要ICD10编码'],
    'encounter.medical_type': ['基本信息.住院流水号', '基本信息.入院日期'],
    'diagnoses.diagnosis_code': ['诊断.ICD10编码'],
    'diagnoses.diagnosis_name': ['诊断.诊断名称'],
    'procedures.procedure_name': ['病案首页手术信息.手术操作名称'],
}
UPSTREAM_MODULES = {
    '基本信息': '住院就诊登记与病案首页',
    '主要ICD10编码': '住院诊断与病案首页诊断',
    '医保信息': '医保结算或参保信息',
    '收费报告': 'HIS 费用明细与结算明细',
    '医嘱': 'HIS 医嘱和执行记录',
    '用药信息': 'HIS 药品与处方、给药记录',
    '检验报告': 'LIS 检验子项目、结果与单位',
    '检查报告': '检查系统报告',
    '病理报告': '病理系统报告',
    '诊断': '住院诊断',
    '诊断信息': '病案首页诊断或住院诊断',
    '病案首页': '病案首页',
    '病案首页诊断信息': '病案首页诊断明细',
    '病案首页手术信息': '病案首页手术明细',
    '手术记录': '手术操作和手术文书',
    '护理记录': '护理文书与执行记录',
    **dict.fromkeys((*DOCUMENT_MODULES, '病历文书'), '电子病历文书'),
}
UPSTREAM_FIELDS = {
    '收费报告.手术ID': '费用明细与手术操作的关联键，需核对关联是否唯一',
    '收费报告.医保属性': '结算明细中的医保支付属性及值域',
    '收费报告.开单科室': 'HIS 开单科室名称，需核对导出字段别名',
    '收费报告.开单科室代码': 'HIS 开单科室代码',
    '检查报告.检查结果正文': '检查报告所见、结论或原始正文，需先确认结果正文的字段口径',
    '基本信息.医疗机构级别': '医疗机构字典',
    '基本信息.BMI': '身高体重或已登记的 BMI，需确认计算口径',
    '用药信息.药品通用名': '药品字典与用药记录，核对通用名和国家编码',
    '用药信息.药品国家编码': '医保药品目录与院内药品字典',
}


def _projected_paths(path, section, field):
    if section == 'encounter' and field in ENCOUNTER_FIELDS:
        return ['.'.join(ENCOUNTER_FIELDS[field]), *PROJECTION_FALLBACKS.get(path, [])]
    if section in PROJECTIONS:
        module, fields = PROJECTIONS[section]
        if not field:
            return [module]
        if field in fields:
            return [f'{module}.{fields[field]}', *PROJECTION_FALLBACKS.get(path, [])]
    if section == 'documents':
        modules = (*DOCUMENT_MODULES, '病历文书')
        if not field:
            return list(modules)
        if field == 'document_type':
            return [*DOCUMENT_MODULES, '病历文书.文书名']
        if field == 'document_text':
            return [*(f'{module}.文档内容' for module in DOCUMENT_MODULES[:-1]),
                    '日常病程记录.文本', '病历文书.内容']
        if field in DOCUMENT_FIELDS:
            return [f'{module}.{DOCUMENT_FIELDS[field]}' for module in modules]
    return []


def _hainan_paths(path):
    section, _, field = path.partition('.')
    if section in ('检查项目', '检验项目'):
        report = section[:2] + '报告'
        return [f'{report}.{field or section}'], 'projection'
    projected = _projected_paths(path, section, field)
    if section == 'encounter' and not field:
        projected = list(dict.fromkeys(module for module, _ in ENCOUNTER_FIELDS.values()))
    if projected:
        return projected, 'projection'
    if path in ALIASES:
        return [path, *ALIASES[path]], 'alias'
    if section == '检验报告' and field in {'@AST结果', '@ALT结果'}:
        return ['检验报告.院内检验子项目名称', '检验报告.检验项目', '检验报告.检测值',
                '检验报告.检验结果', '检验报告.单位'], 'analyte_lookup'
    return [path], 'raw_path'


_LEGACY_CONFIG = build_converter_config()
_LEGACY_QUERIES = build_module_queries('', '')
_LEGACY_TABLES = {
    module: sorted(set(re.findall(r'\b(?:FROM|JOIN)\s+([A-Za-z_][\w.]*)', query, re.I)))
    for module, query in _LEGACY_QUERIES.items()
}


def _legacy_source(path):
    section, _, field = path.partition('.')
    module = LEGACY_MODULES.get(section, section)
    tables = _LEGACY_TABLES.get(module, [])
    if not tables:
        return None
    key = field.split('.')[-1]
    column = _LEGACY_CONFIG['module_mappings'].get(module, {}).get(key)
    if module == '检验' and key in {'检验结果', '检验详情'}:
        column = _LEGACY_CONFIG['fields_with_units']['检验'][key]['field']
    return {'data_source': 'legacy_ods', 'kind': 'module_query', 'tables': tables,
            'columns': [column] if column else [], 'path': path}


def case_dependency_source(path, evidence):
    raw_paths, kind = _hainan_paths(path)
    section, _, field = path.partition('.')
    notes = []
    if kind == 'raw_path' and section in {*PROJECTIONS, 'encounter', 'documents'}:
        notes.append('当前海南规则适配未配置此投影字段，需核对规则路径。')
    if kind == 'alias':
        notes.append('别名仅在满足当前海南适配条件时补齐，需检查源路径是否有有效值。')
    if path == '用药信息.药品通用名':
        notes.append('通用名无值时以国家编码精确查询 rules_medicalcode，保留目录名称来源。')
    if path == '医嘱.ORDER_NO':
        notes.append('医嘱号不一定与收费报告.ORDER_NO 同编码体系，需核验实际关联。')
    if kind == 'analyte_lookup':
        notes.append(f'需按检验子项目名称或编码识别 {field[1:-2]}，同时核对数值和单位。')
    if kind == 'projection' and path in PROJECTION_FALLBACKS:
        notes.append('列出的原始路径包括适配条件满足时采用的备选路径。')

    hainan = {
        'data_source': 'hainan_emr',
        'kind': kind,
        'tables': [HAINAN_EXPORT_TABLE],
        'columns': ['json_content'],
        'json_paths': raw_paths,
    }
    sources = [hainan]
    for raw_path in raw_paths:
        legacy = _legacy_source(raw_path)
        if legacy:
            sources.append(legacy)
    clues = list(dict.fromkeys(
        clue for raw_path in raw_paths
        if (clue := UPSTREAM_FIELDS.get(raw_path) or UPSTREAM_MODULES.get(raw_path.split('.')[0]))
    ))
    return {'path': path, 'evidence': evidence, 'sources': sources, 'upstream_clues': clues, 'notes': notes}
