"""Executable counterparts of the 13 blank imp_8 rows in rules_rule.

Only match a known ID *and* the corresponding name and original restriction.
Do not infer a newer policy from other, similarly named drugs.
"""
import math
import re
import unicodedata

from cases.hainan_rule_fields import rule_value
from engine.rule_diagnostics import RuleExecutionError


_ENZYMES = '限 AST 或 ALT 大于 120U/L 的患者'
_SCOPE = '限胃肠镜检查和腹部影像学检查'
RESTRICTIONS = {
    'imp_8_2': ('艾普拉唑', '限有十二指肠溃疡、反流性食管炎诊断患者的二线用药'),
    'imp_8_3': ('奥美拉唑碳酸氢钠干混悬剂 (Ⅰ)', '限活动性十二指肠溃疡或胃食管反流病。'),
    'imp_8_5': ('二甲硅油', _SCOPE),
    'imp_8_6': ('西甲硅油', _SCOPE),
    'imp_8_7': ('促肝细胞生长素', _ENZYMES),
    'imp_8_8': ('多烯磷脂酰胆碱', _ENZYMES),
    'imp_8_9': ('复方甘草甜素 (复方甘草酸苷)', _ENZYMES),
    'imp_8_10': ('甘草酸二铵', _ENZYMES),
    'imp_8_11': ('谷胱甘肽', '限肝功能异常患者'),
    'imp_8_12': ('还原型谷胱甘肽 (谷胱甘肽)', _ENZYMES),
    'imp_8_13': ('门冬氨酸鸟氨酸', '限血氨升高或肝性脑病的患者'),
    'imp_8_14': ('异甘草酸镁', 'AST 或 ALT 大于 120U/L'),
    'imp_8_15': ('甘草酸单铵半胱氨酸氯化钠注射液', '肝功能衰竭或无法使用甘草酸口服制剂'),
}


def normalized(value):
    value = rule_value(value)
    return ''.join(unicodedata.normalize('NFKC', str(value)).split()) if value is not None else ''


def template(rule):
    entry = RESTRICTIONS.get(rule.rule_id)
    if not entry or rule.type != '超限定用药':
        return ''
    name, condition = entry
    if (normalized(rule.drug_name) != normalized(name)
            or normalized(rule.description).rstrip('。') != normalized(condition).rstrip('。')):
        return ''
    # The helper returns verified evidence only. Unknown evidence raises an
    # incomplete check rather than a fabricated pass or violation.
    predicate = 'facts["符合条件"]'
    if condition in (_ENZYMES, 'AST 或 ALT 大于 120U/L'):
        predicate = 'facts["最高转氨酶值_U_L"] > 120'
    return f'''def execute_rule(ctx):
    # {name}。{condition.rstrip("。")}。证据不足时保留未完成原因。
    facts = imported_drug_evidence(ctx, "{rule.rule_id}")
    if not facts:
        return submit_result(False)
    compliant = {predicate}
    return submit_result(True, compliant, "疑似超限定用药，需复核。{name}，{condition.rstrip("。")}。", facts)
'''


def _rows(ctx, key):
    value = ctx.get(key)
    if isinstance(value, dict):
        return [value]
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def _drug_match(ctx, key, name):
    target = normalized(name)
    aliases = {target}
    if key in ('imp_8_9', 'imp_8_12'):
        aliases.update(target.rstrip(')').split('('))
    meds = _rows(ctx, '用药信息')
    unknown = False
    for i, row in enumerate(meds):
        fields = ['药品通用名', '药品名称', '药品名']
        values = [(field, normalized(row.get(field))) for field in fields]
        if not any(v for _, v in values):
            unknown = True
        for field, value in values:
            if not value:
                continue
            # Retain salts, release forms and (I)/(II). Do not match an
            # unrelated compound just because its name contains the same text.
            base = re.sub(r'^(?:注射用)', '', value)
            base = re.sub(r'(?:注射液|胶囊|颗粒|片|散|乳剂|口服液)$', '', base)
            if value in aliases or base in aliases:
                source = '药品国家编码' if field == '药品通用名' and row.get('药品通用名来源') else field
                if source == '药品名称' and row.get('药品名') == row[field]:
                    source = '药品名'
                return row, {'field_path': f'$.用药信息[{i}].{source}', 'highlighted_text': str(row[source])}
    if unknown or not isinstance(ctx.get('用药信息'), list):
        raise RuleExecutionError('缺少可核实的用药信息或药品名称。')
    return None, None


def _number(raw):
    text = normalized(raw)
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _lab_values(ctx, ammonia=False):
    enzymes = {
        'AST': ('AST', '谷草转氨酶', '天门冬氨酸氨基转移酶', '天冬氨酸氨基转移酶', '谷草转氨酶(AST)'),
        'ALT': ('ALT', '谷丙转氨酶', '丙氨酸氨基转移酶', '谷丙转氨酶(ALT)'),
    }
    targets = {'血氨': ('血氨', '血氨测定', 'NH3')} if ammonia else enzymes
    values = {}
    incomplete = passed = False
    for row in _rows(ctx, '检验报告'):
        item = normalized(row.get('院内检验子项目名称')) or normalized(row.get('检验项目'))
        # A ratio, panel name or unrelated test result is not an enzyme value.
        marker = next((k for k, names in targets.items() if item.upper() in names), None)
        if not marker:
            continue
        result = _number(row.get('检测值'))
        if result is None:
            result = _number(row.get('检验结果'))
        limit = _number(row.get('正常值上限')) if ammonia else 120
        unit = normalized(row.get('单位')).upper()
        if result is None or limit is None or (not ammonia and unit not in ('U/L', 'IU/L')):
            incomplete = True
            continue
        passed |= result > limit
        values[marker] = max(values.get(marker, 0), result)
    if not passed and (incomplete or values.keys() != targets.keys()):
        label = '血氨检测值和正常值上限' if ammonia else 'AST、ALT 检测值和单位（U/L）'
        raise RuleExecutionError('检验报告缺少可核实的' + label + '。')
    return max(values.values()), passed


def _diagnoses(ctx):
    for section in ('诊断信息', '诊断'):
        names = [normalized(row.get('诊断名称')) for row in _rows(ctx, section)]
        if any(names):
            return [name for name in names if name]
    return []


def _condition(ctx, key, facts, medication):
    if key in ('imp_8_5', 'imp_8_6'):
        exams = [normalized(row.get('检查项目')) for row in _rows(ctx, '检查报告')]
        if not any(exams):
            raise RuleExecutionError('缺少可核实的检查报告.检查项目。')
        return any(re.search('胃肠镜|胃镜|肠镜|腹部.*(?:影像|超声|彩超|CT|磁共振|MRI|X线)', e, re.I)
                   for e in exams)
    if key in ('imp_8_7', 'imp_8_8', 'imp_8_9', 'imp_8_10', 'imp_8_12', 'imp_8_14'):
        result, passed = _lab_values(ctx)
        facts['最高转氨酶值_U_L'] = result
        return passed
    names = _diagnoses(ctx)

    def diagnosed(*terms):
        return any(term in name for name in names for term in terms)

    if key == 'imp_8_13':
        if diagnosed('肝性脑病', '高氨血症', '血氨升高'):
            return True
        high = _lab_values(ctx, ammonia=True)[1]
        if high or names:
            return high
    if key == 'imp_8_11':
        results = {normalized(row.get('检验结果')) for row in _rows(ctx, '检验报告')
                   if normalized(row.get('检验项目')) in ('肝功能', '肝功能检查')}
        if diagnosed('肝功能异常', '肝功能损害', '肝功能衰竭') or results & {'异常', '肝功能异常'}:
            return True
        if diagnosed('肝功能正常') or results & {'正常', '肝功能正常'}:
            return False
        raise RuleExecutionError('缺少明确的肝功能异常或正常依据。')
    purposes = {normalized(medication.get('给药目的'))}
    purposes.update(normalized(order.get('给药目的')) for order in _rows(medication, '开药信息'))
    if key == 'imp_8_15':
        if diagnosed('肝功能衰竭', '肝衰竭', '无法使用甘草酸口服制剂'):
            return True
        if '无法使用甘草酸口服制剂' in purposes and '可以使用甘草酸口服制剂' not in purposes:
            return True
        if names and '可以使用甘草酸口服制剂' in purposes and '无法使用甘草酸口服制剂' not in purposes:
            return False
        raise RuleExecutionError('缺少可核实的甘草酸口服制剂使用限制依据。')
    if not names:
        raise RuleExecutionError('缺少可核实的诊断名称。')
    if key == 'imp_8_2':
        if not diagnosed('十二指肠溃疡', '反流性食管炎'):
            return False
        if '二线用药' in purposes and '一线用药' not in purposes:
            return True
        if '一线用药' in purposes and '二线用药' not in purposes:
            return False
        raise RuleExecutionError('艾普拉唑已匹配诊断，缺少可核实的二线用药依据。')
    if key == 'imp_8_3':
        if diagnosed('胃食管反流病', '活动性十二指肠溃疡', '十二指肠溃疡活动期'):
            return True
        if diagnosed('十二指肠溃疡'):
            raise RuleExecutionError('缺少可核实的十二指肠溃疡活动期依据。')
        return False
    raise RuleExecutionError('未识别的药品限制条件。')


def imported_drug_evidence(ctx, rule_id):
    name, _ = RESTRICTIONS[rule_id]
    medication, match = _drug_match(ctx, rule_id, name)
    if not match:
        return {}
    facts = {'highlights': [match]}
    facts['符合条件'] = _condition(ctx, rule_id, facts, medication)
    return facts
