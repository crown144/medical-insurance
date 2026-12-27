"""Project Hainan export fields into the rule document's English paths."""


ENCOUNTER_FIELDS = {
    'sex': ('医保信息', '性别'),
    'sex_code': ('医保信息', '性别代码'),
    'age': ('医保信息', '年龄'),
    'age_unit': ('医保信息', '年龄单位'),
    'insurance_type_code': ('医保信息', '医疗保险类别代码'),
    'insurance_type_name': ('医保信息', '医疗保险类别名称'),
    'disease_code': ('基本信息', '病种代码'),
    'disease_name': ('基本信息', '病种名称'),
    'primary_icd10': ('主要ICD10编码', 'code'),
    'primary_icd10_name': ('主要ICD10编码', 'name'),
    'primary_icd9': ('基本信息', '主要ICD9编码'),
    'org_level': ('基本信息', '医疗机构级别'),
    'insurance_fund_type': ('医保信息', '医保基金类型'),
    'medical_type_code': ('基本信息', '医疗类型代码'),
    'medical_type': ('基本信息', '医疗类型'),
    'bmi': ('基本信息', 'BMI'),
}
DIAGNOSIS_FIELDS = {'diagnosis_code': 'ICD编码', 'diagnosis_name': '诊断名称'}
CHARGE_FIELDS = {
    'item_name': '收费项目名称',
    'charge_time': '收费日期',
    'quantity': '项目数量',
    'unit_price': '项目单价',
    'amount': '项目费用',
    'unit': '项目单位',
    'procedure_id': '手术ID',
    'insurance_attribute': '医保属性',
    'ordering_department': '开单科室',
    'ordering_department_code': '开单科室代码',
}
IMAGING_FIELDS = {
    'item_name': '检查项目', 'finding': '检查所见',
    'conclusion': '检查结论', 'result_text': '检查结果正文',
}
PATHOLOGY_FIELDS = {'pathology_result': '病理诊断结果', 'stage': '病理分期'}
PROCEDURE_FIELDS = {
    'procedure_name': '手术名称', 'operation_type_code': '手术类型代码',
    'operation_type': '手术类型', 'incision_type': '切口类别',
}
DOCUMENT_FIELDS = {
    'document_text': '文档内容', 'present_illness': '现病史',
    'history': '既往史', 'clinical_course': '诊疗经过', 'chief_complaint': '主诉',
}
DOCUMENT_MODULES = (
    '入院记录', '出院记录', '首次病程记录', '主治医师首次查房记录',
    '主任医师首次查房记录', '日常病程记录',
)


def rule_value(value):
    if type(value) in (int, float):
        return value
    text = value.strip() if isinstance(value, str) else ''
    if text.casefold() in {'', 'xxx', 'null', 'none', 'nan', 'n/a', '-', '--', '/', '未知', '不详',
                           '未提及', '无记录', '文本中未提及该内容'}:
        return None
    return text


def _rows(section):
    if isinstance(section, dict):
        return [section]
    if isinstance(section, list):
        return [row for row in section if isinstance(row, dict)]
    return []


def _single_value(rows, key):
    values = {rule_value(row.get(key)) for row in rows} - {None}
    return values.pop() if len(values) == 1 else None


def _nonnegative_int(value):
    if isinstance(value, str) and value.isdecimal():
        return int(value)
    if type(value) in (int, float) and value >= 0 and value % 1 == 0:
        return int(value)
    return None


def _project(row, fields):
    return {target: rule_value(row.get(source)) for target, source in fields.items()}


def _project_rows(section, fields):
    rows = [_project(row, fields) for row in _rows(section)]
    return [row for row in rows if any(value is not None for value in row.values())]


def _encounter(record):
    basic = _rows(record.get('基本信息'))
    fields = {
        name: _single_value(_rows(record.get(module)), field)
        for name, (module, field) in ENCOUNTER_FIELDS.items()
    }
    if fields['medical_type'] is None and all(
        _single_value(basic, key) is not None for key in ('住院流水号', '入院日期')
    ):
        fields['medical_type'] = '住院'
    if fields['sex_code'] is None:
        fields['sex_code'] = _single_value(basic, '性别代码')
    fields['age'] = _nonnegative_int(fields['age'])
    fields['primary_icd10'] = fields['primary_icd10'] or _single_value(basic, '主要ICD10编码')
    return fields


def _procedures(record):
    details = _project_rows(record.get('手术记录'), PROCEDURE_FIELDS)
    if details:
        return details
    return _project_rows(record.get('病案首页手术信息'), {**PROCEDURE_FIELDS, 'procedure_name': '手术操作名称'})


def _documents(record):
    documents = []
    for module in DOCUMENT_MODULES:
        text_key = '文本' if module == '日常病程记录' else '文档内容'
        for row in _rows(record.get(module)):
            document = _project(row, {**DOCUMENT_FIELDS, 'document_text': text_key})
            if (any(value is not None for value in document.values()) or
                    rule_value(row.get('创建时间')) is not None or
                    rule_value(row.get('记录时间')) is not None):
                documents.append({'document_type': module, **document})
    for row in _rows(record.get('病历文书')):
        document = _project(row, {**DOCUMENT_FIELDS, 'document_text': '内容'})
        if any(value is not None for value in document.values()) or rule_value(row.get('时间')) is not None:
            documents.append({'document_type': rule_value(row.get('文书名')), **document})
    return documents


def project_hainan_rule_fields(record):
    diagnoses = _project_rows(record.get('诊断信息'), DIAGNOSIS_FIELDS)
    if not diagnoses:
        diagnoses = _project_rows(record.get('诊断'), {
            'diagnosis_code': 'ICD10编码',
            'diagnosis_name': '诊断名称',
        })
    return {
        'encounter': _encounter(record),
        'diagnoses': diagnoses,
        'charges': _project_rows(record.get('收费报告'), CHARGE_FIELDS),
        'imaging_reports': _project_rows(record.get('检查报告'), IMAGING_FIELDS),
        'pathology_reports': _project_rows(record.get('病理报告'), PATHOLOGY_FIELDS),
        'procedures': _procedures(record),
        'documents': _documents(record),
        'record_summary': {
            'rescue_count': _nonnegative_int(_single_value(_rows(record.get('病案首页')), '抢救次数')),
        },
    }
