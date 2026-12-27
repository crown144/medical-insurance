"""One field contract shared by the API, CSV templates and local catalogue copy."""
import hashlib
import json
import math
import re
from datetime import date

from .models import KnowledgeRecord


FIELDS = {
    'items': {
        'chargeCode': '收费编码', 'code': '医保统一编码', 'nationalCode': '国家编码',
        'categoryLarge': '项目大类', 'categoryType': '项目类别', 'categorySub': '项目子类',
        'name': '项目名称', 'connotation': '项目内涵', 'excluded': '除外内容',
        'unit': '计价单位', 'description': '说明', 'price1': '一类价', 'price2': '二类价',
        'price3': '三类价', 'priceType': '价格类型',
    },
    'drugs': {
        'drugCode': '药品代码', 'regName': '注册名称', 'regDosage': '注册剂型',
        'regSpec': '注册规格', 'productName': '商品名称', 'dosage': '剂型', 'spec': '规格',
        'packageMaterial': '包装材质', 'minPackageCount': '最小包装数量',
        'minPrepUnit': '最小制剂单位', 'minPackageUnit': '最小包装单位', 'company': '药品企业',
        'approvalNumber': '批准文号', 'standardCode': '药品本位码', 'insuranceCategory': '甲乙类',
        'insuranceCode': '医保编号', 'insuranceName': '国家医保药品名称',
        'insuranceDosage': '医保剂型', 'insuranceRemark': '医保备注',
    },
    'operations': {
        'code': '操作代码', 'name': '手术名称', 'department': '临床学科',
        'icd10pcs': 'ICD10-PCS', 'category': '操作类别', 'systemCode': '躯体器官系统元码',
        'mainCode': '主操作元码', 'partCode': '躯体器官或部件元码', 'approachCode': '手术与操作入路元码',
        'deviceCode': '装置器材元码', 'qualifierCode': '限定属性元码',
    },
    'icd': {
        'chapter': '章', 'chapterRange': '章代码范围', 'chapterName': '章名称',
        'sectionRange': '节代码范围', 'sectionName': '节名称', 'categoryCode': '类目代码',
        'categoryName': '类目名称', 'subcategoryCode': '亚目代码', 'subcategoryName': '亚目名称',
        'diagnosisCode': '诊断代码', 'diagnosisName': '诊断名称',
    },
    'vectors': {
        'content': '知识内容', 'knowledgeType': '知识类型',
        'effectiveTime': '生效时间', 'vector': '向量数组',
    },
}
REQUIRED = {
    'items': ('name',), 'drugs': ('drugCode',), 'operations': ('code', 'name'),
    'icd': ('diagnosisCode', 'diagnosisName'), 'vectors': ('content', 'knowledgeType'),
}
LIMITS = {
    'code': 128, 'chargeCode': 128, 'drugCode': 128, 'diagnosisCode': 128,
    'content': 16000, 'vector': 120000, 'description': 16000, 'connotation': 16000,
    'excluded': 16000, 'insuranceRemark': 16000,
}
NOT_LISTED = '该药品不在国家医保药品目录'


def clean_text(value, limit, label):
    if value is None:
        return ''
    if not isinstance(value, str):
        raise ValueError(f'{label}应为文本')
    value = value.strip()
    if len(value) > limit:
        raise ValueError(f'{label}不能超过 {limit} 个字符')
    if '\x00' in value or re.search(r'[\ud800-\udfff]', value):
        raise ValueError(f'{label}含有无效字符')
    return value


def _vector_identity(data):
    if data['knowledgeType'] not in ('项目内涵', '医保药品'):
        raise ValueError('知识类型应为项目内涵或医保药品')
    when = data.get('effectiveTime')
    if when:
        try:
            if date.fromisoformat(when).isoformat() != when:
                raise ValueError
        except ValueError:
            raise ValueError('生效时间应为有效日期，格式为 YYYY-MM-DD') from None
    if data.get('vector'):
        try:
            numbers = json.loads(data['vector'])
            if not (isinstance(numbers, list) and 1 <= len(numbers) <= 8192 and all(
                type(n) in (int, float) and math.isfinite(n) for n in numbers
            )):
                raise ValueError
        except (ValueError, OverflowError, RecursionError):
            raise ValueError('向量应为包含 1 至 8192 个有限数字的 JSON 数组') from None
    # A new effective date can coexist with an earlier edition of the same content.
    key = '\0'.join((data['knowledgeType'], when or '', data['content']))
    return hashlib.sha256(key.encode()).hexdigest()


def _identity(kind, data):
    for key in REQUIRED[kind]:
        if not data.get(key):
            raise ValueError(f'{FIELDS[kind][key]}不能为空')
    if kind == 'items':
        if not (data.get('chargeCode') or data.get('code')):
            raise ValueError('请填写收费编码或医保统一编码')
        for key in ('price1', 'price2', 'price3'):
            if data.get(key) and not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', data[key]):
                raise ValueError(f'{FIELDS[kind][key]}应为非负数')
        # Several local charges may share a single insurance code.
        return 'charge:' + data['chargeCode'] if data.get('chargeCode') else 'insurance:' + data['code']
    if kind == 'drugs':
        if not (data.get('regName') or data.get('insuranceName') or data.get('insuranceRemark') == NOT_LISTED):
            raise ValueError('请填写注册名称或国家医保药品名称')
        return data['drugCode']
    if kind == 'vectors':
        return _vector_identity(data)
    return data['diagnosisCode' if kind == 'icd' else 'code']


def make_record(kind, data, source, *, record_id=None):
    fields = FIELDS[kind]
    if not isinstance(data, dict) or data.keys() - fields.keys():
        raise ValueError('请按当前知识库字段提交数据')
    clean = {}
    for key, raw in data.items():
        value = clean_text(raw, LIMITS.get(key, 1024), fields[key])
        if value:
            clean[key] = value
    identity = _identity(kind, clean)
    record = KnowledgeRecord(
        kind=kind, identity=identity, source=source,
        payload=json.dumps(clean, ensure_ascii=False, separators=(',', ':')),
    )
    if record_id:
        record.id = record_id
    elif kind == 'vectors':
        record.id = 'VEC-' + record.id
    searchable = [v for k, v in clean.items() if k != 'vector']
    if kind == 'vectors':
        searchable.append(record.id)
    record.search_text = '\n'.join(searchable).casefold()
    return record


def serialize(record):
    return {
        'id': record.pk, 'source': record.source,
        **dict.fromkeys(FIELDS[record.kind], ''), **json.loads(record.payload),
    }
