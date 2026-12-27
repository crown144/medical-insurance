"""Build same-patient visit pairs. Only selected admissions can be the later visit."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import logging
import re
import unicodedata
from typing import Callable

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from cases.hainan_rule_fields import rule_value
from sql_analysis.services import source_medical_cursor


logger = logging.getLogger(__name__)

SPLIT_TYPE = '分解住院'
SPLIT_RULE_ID = 'SPLIT_ADMISSION_001'

# Python equivalent of sql_analysis.hainan_rules.READMISSION_RULE_NAME.
# The selected task visits replace the SQL date range. Identity never enters
# the rule's execution context or its result.
SPLIT_RULE_CODE = '''def execute_rule(ctx):
    first = get_val(ctx, "前次住院")
    second = get_val(ctx, "本次住院")
    days = get_val(ctx, "入院相隔天数")
    if get_val(first, "有效标志") != "0" or get_val(second, "有效标志") != "0":
        return submit_result(False)
    if not get_val(ctx, "前次已出院") or days >= 15:
        return submit_result(False)
    if get_val(second, "入院方式") == "2":
        return submit_result(False)
    diagnosis = get_val(first, "诊断")
    code = get_val(first, "ICD编码")
    if diagnosis != get_val(second, "诊断") or code[:3] != get_val(second, "ICD编码")[:3]:
        return submit_result(False)
    if code[:1] == "C" or code[:3] == "N18":
        return submit_result(False)
    if "肿瘤" in diagnosis or "白血病" in diagnosis or "新生儿" in diagnosis or "高危儿" in diagnosis:
        return submit_result(False)
    return submit_result(True, False, f"疑似分解住院。同院同诊断（{diagnosis}），两次入院相隔{days}天。")
'''

HAINAN_BASIS = '三医出院主诊断口径'
HAINAN_SPLIT_DESCRIPTION = (
    '疑似分解住院（三医出院主诊断口径）。以所选住院为本次，在三医库回查同院同一人的前次住院。'
    '后次入院晚于前次出院，比较出院主诊断名称和 ICD10 编码前三位。'
    '入院途径文字仅供复核。有效标志和入院方式代码仅在病历明确提供时参与判断。'
)

# Distinct from the installed ODS rule. Missing optional codes are not evidence
# for an exclusion and must not be manufactured from the admission route label.
HAINAN_SPLIT_RULE_CODE = '''def execute_rule(ctx):
    first = get_val(ctx, "前次住院")
    second = get_val(ctx, "本次住院")
    days = get_val(ctx, "入院相隔天数")
    if not get_val(ctx, "前次已出院") or days >= 15:
        return submit_result(False)
    if first.get("有效标志") not in (None, "", "0") or second.get("有效标志") not in (None, "", "0"):
        return submit_result(False)
    if second.get("入院方式") == "2":
        return submit_result(False)
    diagnosis = get_val(first, "诊断")
    code = get_val(first, "ICD编码").upper()
    if diagnosis != get_val(second, "诊断") or code[:3] != get_val(second, "ICD编码").upper()[:3]:
        return submit_result(False)
    if code[:1] == "C" or code[:3] == "N18":
        return submit_result(False)
    if "肿瘤" in diagnosis or "白血病" in diagnosis or "新生儿" in diagnosis or "高危儿" in diagnosis:
        return submit_result(False)
    return submit_result(True, False, f"疑似分解住院（三医出院主诊断口径）。出院主诊断相同（{diagnosis}），两次入院相隔{days}天，需人工复核。")
'''


def hainan_split_code(code):
    """Adapt the installed template without overwriting locally edited rules."""
    return HAINAN_SPLIT_RULE_CODE if (code or '').replace('\r\n', '\n').strip() == SPLIT_RULE_CODE.strip() else code


def show_hainan_rule(data):
    if data.get('ruleId') != SPLIT_RULE_ID:
        return
    if 'rule_code' in data:
        data['rule_code'] = hainan_split_code(data['rule_code'])
    data['description'] = HAINAN_SPLIT_DESCRIPTION


# Only accept equivalent visit-level fields. A discharge diagnosis or an
# identically spelled patient name is not evidence of an outpatient diagnosis
# or patient identity.
_FIELDS = {
    'certno': ('证件号码', '证件号', '身份证号', '身份证号码', '患者证件号码', '患者身份证号'),
    'fixmedins_code': ('定点医药机构编号', '定点医疗机构编码', '医疗机构代码', '定点医药机构编码',
                      'MDC_ORG_CD', 'mdc_org_cd'),
    'adm_time': ('入院时间', '入院日期', '入院日期时间', 'ADMN_DT_TM', 'admn_dt_tm'),
    'dscg_time': ('出院时间', '出院日期', '出院日期时间', 'DSCG_DT_TM', 'dscg_dt_tm'),
    'adm_way_code': ('入院途径代码', '入院方式代码', '入院途径编码', '入院方式编码'),
    'otp_wm_diag': ('门诊西医诊断', '门诊西医诊断名称', '门急诊西医诊断名称', '门急诊西医诊断'),
    'otp_wm_diag_dise_code': ('门诊西医诊断疾病代码', '门诊西医诊断编码', '门急诊西医诊断编码',
                              '门急诊西医诊断疾病代码', '门诊西医诊断疾病编码', '门急诊西医诊断疾病编码'),
    'vali_flag': ('有效标志',),
}

# Only synonymous names. A discharge diagnosis, patient name, admission route
# description or inverse "invalid" flag cannot stand in for these columns.
_COLUMN_ALIASES = {
    'certno': ('cert_no',), 'adm_time': ('adm_tm',), 'dscg_time': ('dscg_tm',),
    'adm_way_code': ('adm_way_cd',), 'otp_wm_diag_dise_code': ('otp_wm_diag_dise_cd',),
    'vali_flag': ('vali_flg',),
}
_DATES = ('adm_time', 'dscg_time')


def _text(value):
    if isinstance(value, datetime):
        return value.isoformat(' ')
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal) and value.is_finite():
        return format(value, '.0f') if value == value.to_integral_value() else str(value)
    value = rule_value(value)
    return '' if value is None else str(value)


def _field_text(column, value):
    value = _text(value)
    if column in ('vali_flag', 'adm_way_code') and value.endswith('.0') and value[:-2].isdigit():
        return value[:-2]
    return value


def _rows(section):
    if isinstance(section, dict):
        return [section]
    if isinstance(section, list):
        return [r for r in section if isinstance(r, dict)]
    return []


def _discharge_diagnosis(record, basic, front):
    # Only explicit primary discharge fields. Do not select the first diagnosis,
    # the first ICD match, the admission diagnosis, or an outpatient diagnosis.
    names, codes = set(), {}

    def add(row, name, code):
        text = unicodedata.normalize('NFKC', _text(row.get(name)))
        icd = ''.join(unicodedata.normalize('NFKC', _text(row.get(code))).split())
        if text:
            names.add(re.sub(r'(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])', '', text))
        if icd:
            # Only a formatting dot after the category can be ignored.
            codes.setdefault(re.sub(r'^([A-Z][0-9][0-9A-Z])\.(?=[A-Z0-9])', r'\1', icd.upper()), icd)

    for row in _rows(record.get('主要ICD10编码')):
        add(row, 'name', 'code')
    for row in [record, *basic, *front, *_rows(record.get('出院记录'))]:
        add(row, '出院主要诊断名称', '出院主要诊断编码')
        if not isinstance(row.get('主要ICD10编码'), (dict, list)):
            add(row, '出院主要诊断名称', '主要ICD10编码')
    for row in _rows(record.get('病案首页诊断信息')):
        if _text(row.get('主诊断标识')) in ('', '1', '1.0', '是'):
            add(row, '出院主要诊断名称', '出院主要诊断编码')
    for row in _rows(record.get('诊断信息')) + _rows(record.get('诊断')):
        primary = {_text(row.get(k)) for k in ('主诊断标志', '主诊断标识')} - {''}
        kinds = {_text(row.get(k)) for k in ('诊断类型名称', '诊断类型')} - {''}
        if (primary and primary <= {'1', '1.0', '是'} and kinds
                and kinds <= {'出院诊断', '出院主要诊断', '出院主诊断'}):
            for key in ('ICD编码', 'ICD 编码', 'ICD10编码'):
                add(row, '诊断名称', key)
    if len(names) > 1 or len(codes) > 1:
        fields = '和'.join(k for k, v in (('名称', names), ('编码', codes)) if len(v) > 1)
        return '', '', f'病历中的出院主诊断{fields}冲突。'
    name, code = next(iter(names), ''), next(iter(codes.values()), '')
    if not name or not re.match(r'^[A-Z][0-9][0-9A-Z]', code.upper()):
        return '', '', ('缺少可核实的出院主诊断名称。' if not name else '缺少可核实的出院主诊断 ICD10 编码。')
    return name, code, ''


def _hainan_fields(record, org):
    """Only the export JSON. Keep patient identifiers out of the rule context."""
    basic = _rows(record.get('基本信息'))
    front = _rows(record.get('病案首页'))
    # The structured sections are second-precision. Narrative document dates
    # may contain just a day or text like YYYY-MM-DDHH:MM.
    core = [record, *basic, *front, *_rows(record.get('就诊信息')), *_rows(record.get('住院信息'))]
    rows = core + _rows(record.get('医保信息')) + _rows(record.get('患者信息'))
    result = {'_hainan': True}
    problems = []

    def unique(label, values):
        values = set(values) - {''}
        if len(values) > 1:
            problems.append(label + '冲突。')
            return ''
        return next(iter(values), '')

    def column(field, sections):
        sql = (field, *_COLUMN_ALIASES.get(field, ()))
        aliases = (*sql, *(k.upper() for k in sql), *_FIELDS[field])
        return [_field_text(field, row.get(k)) for row in sections for k in aliases if k in row]

    result['fixmedins_code'] = unique('机构代码', column('fixmedins_code', rows)) or org
    result['_export_no'] = unique('住院流水号', (
        _text(r.get(k)) for r in core for k in ('住院流水号', 'inhos_no', 'INHOS_NO')
    ))
    ids = [_text(r.get(k)) for r in rows for k in ('患者ID', '患者Id', '患者id', '患者编号')]
    result['_patient_id'] = unique('患者 ID', (v for v in ids if not _unknown_identity(v)
        and not _unknown_identity(_text(v.rsplit('|', 1)[-1]))))
    result['certno'] = unique('证件号码', (v.upper() if re.fullmatch(r'\d{17}x', v) else v
        for v in column('certno', rows)
        if not _unknown_identity(v) and '-' not in v and '未办' not in v))
    for field, label, section in (('adm_time', '入院时间', '入院记录'), ('dscg_time', '出院时间', '出院记录')):
        values = column(field, core)
        if not any(_time(v) for v in values):
            values = column(field, _rows(record.get(section)) + _rows(record.get('出院记录')))
        times = [(v, _time(v)) for v in values if v]
        valid = [(v, dt) for v, dt in times if dt]
        if (len({dt.date() for _, dt in valid}) > 1
                or len({dt.replace(microsecond=0) for v, dt in valid if len(v) > 10}) > 1):
            problems.append(label + '冲突。')
        result[field] = max((v for v, _ in valid), key=len, default='')
    for field in ('adm_way_code', 'vali_flag'):
        result[field] = unique(_FIELDS[field][0], column(field, rows))
    result['_route'] = unique('入院途径', (_text(r.get('入院途径')) for r in front))
    result['_name'], result['_code'], diag_problem = _discharge_diagnosis(record, basic, front)
    if diag_problem:
        problems.append(diag_problem)
    result['_problem'] = ''.join(problems)
    return result


def split_fields(record, org, *, hainan=False):
    """Retain only small visit facts while task cases stream through the worker."""
    if hainan:
        return _hainan_fields(record, org)
    rows = [record]
    for section in ('mdtrt_d', 'MDTRT_D', '就诊信息', '基本信息', '医保信息', '病案首页',
                    '入院记录', '出院记录', '患者信息', '住院信息', '就诊记录'):
        value = record.get(section)
        if isinstance(value, dict):
            rows.append(value)
        elif isinstance(value, list):
            rows.extend(row for row in value if isinstance(row, dict))
    fields = {}
    for column, aliases in _FIELDS.items():
        sql_keys = (column, *_COLUMN_ALIASES.get(column, ()))
        keys = (*sql_keys, *(k.upper() for k in sql_keys), *aliases)
        values = list(dict.fromkeys(
            value for key in keys for row in rows if (value := _field_text(column, row.get(key)))
        ))
        if column == 'certno':
            values = [v for v in values if not _unknown_identity(v)] or values[:1]
        if column in _DATES:
            dates = [(v, _time(v)) for v in values]
            valid = [(v, dt) for v, dt in dates if dt]
            timestamps = {dt.replace(microsecond=0) for v, dt in valid if len(v) > 10}
            if valid and len({dt.date() for _, dt in valid}) == 1 and len(timestamps) <= 1:
                values = [max((v for v, _ in valid), key=len)]
        if len(values) > 1:
            fields['_conflict'] = True
        fields[column] = values[0] if len(values) == 1 else ''
    fields['fixmedins_code'] = fields['fixmedins_code'] or org
    # The export key can be a hospital serial number. Use a different visit
    # number only if the record explicitly provides the insurance key.
    numbers = {_text(r.get(k)) for r in rows for k in ('ipt_otp_no', 'IPT_OTP_NO', '住院门诊号', '住院/门诊号')} - {''}
    if len(numbers) == 1:
        fields['_visit_no'] = numbers.pop()
    elif numbers:
        fields['_conflict'] = True
    serials = {_text(r.get(k)) for r in rows for k in ('INHOS_NO', 'inhos_no', '住院流水号')} - {''}
    if len(serials) == 1:
        fields['_export_no'] = serials.pop()
    elif serials:
        fields['_conflict'] = True
    return fields


class VisitSourceError(Exception):
    """Safe for task issues and the read-only worker diagnostic."""


@dataclass(frozen=True)
class VisitSource:
    label: str
    cursor: Callable
    table: str
    columns: tuple = tuple(_FIELDS)


def _error_code(exc):
    args = getattr(getattr(exc, 'orig', exc), 'args', ())
    return args[0] if args and type(args[0]) is int else None


def _source_problem(label, exc):
    # Driver messages can include credentials, SQL and visit numbers.
    code = _error_code(exc)
    problems = {
        1044: '账号无权访问该库', 1045: '数据库登录失败', 1049: '配置的数据库不存在',
        1054: '表缺少所需字段，请核对就诊表结构', 1130: '数据库拒绝当前主机访问',
        1142: '账号缺少表的 SELECT 权限', 1143: '账号缺少字段的 SELECT 权限',
        1146: '找不到就诊表，请核对任务的数据源和库名',
        2003: '无法连接数据库，请检查地址和端口', 2005: '数据库主机名解析失败',
        2006: '数据库连接中断', 2013: '连接中断或查询超时', 3024: '查询超时',
    }
    if isinstance(exc, ValueError) and label == '原始医疗库':
        return '分解住院无法读取原始医疗库 mdtrt_d，请核对任务的数据源及 Celery 的 SOURCE_DB_* 配置。'
    detail = problems.get(code, '查询失败，请在 Celery 运行 check_split_source 检查就诊数据源')
    if code == 1054:
        # Only expose known column names, never the driver's SQL or parameters.
        message = str(getattr(exc, 'orig', exc)).lower()
        for column in ('ipt_otp_no', *_FIELDS):
            if f"'{column}'" in message:
                detail = f'表缺少所需字段 {column}'
                break
    number = f'（MySQL {code}）' if code is not None else ''
    return f'分解住院无法读取{label} mdtrt_d，{detail}{number}。'


def _compatible_columns(cursor, table):
    # Only interpolate identifiers from the allow-list, never from driver
    # errors or configuration. Keep both exact lookup keys mandatory.
    cursor.execute(f'SHOW COLUMNS FROM {table}')
    available = {str(row[0]).lower() for row in cursor.fetchall()}
    if not {'ipt_otp_no', 'fixmedins_code'} <= available:
        return None
    columns = tuple(next((key for key in (field, *_COLUMN_ALIASES.get(field, ()))
                          if key in available), 'NULL') for field in _FIELDS)
    if all(key in ('NULL', 'fixmedins_code') for key in columns):
        return None
    cursor.execute(f'SELECT ipt_otp_no, {", ".join(columns)} FROM {table} LIMIT 0')
    return columns


def visit_source():
    """Probe exactly one configured connection without reading patient data."""
    label = '原始医疗库'
    factory = source_medical_cursor
    try:
        with factory() as cursor:
            # Check columns without reading patient data. Some MySQL servers
            # have case-sensitive table names.
            for table in ('mdtrt_d', 'MDTRT_D'):
                try:
                    cursor.execute(f'SELECT ipt_otp_no, {", ".join(_FIELDS)} FROM {table} LIMIT 0')
                except Exception as exc:
                    if table == 'mdtrt_d' and _error_code(exc) == 1146:
                        continue
                    if _error_code(exc) == 1054:
                        columns = _compatible_columns(cursor, table)
                        if columns:
                            return VisitSource(label, factory, table, columns)
                    raise
                return VisitSource(label, factory, table)
    except Exception as exc:
        raise VisitSourceError(_source_problem(label, exc)) from None


def load_visits(source, org, ids, *, ids_only=False):
    """Fetch only selected visits. A failed query cannot discard other batches."""
    rows = defaultdict(list)
    errors = {}
    columns = 'DISTINCT ipt_otp_no' if ids_only else 'ipt_otp_no, ' + ', '.join(source.columns)
    for start in range(0, len(ids), 300):
        batch = ids[start:start + 300]
        placeholders = ','.join(['%s'] * len(batch))
        query = (f'SELECT {columns} FROM {source.table} '
                 f'WHERE fixmedins_code = %s AND ipt_otp_no IN ({placeholders})')
        for attempt in range(2):
            try:
                with source.cursor() as cursor:
                    cursor.execute(query, [org, *batch])
                    records = cursor.fetchall()
                break
            except Exception as exc:
                if attempt == 0 and _error_code(exc) in (2006, 2013):
                    continue
                problem = _source_problem(source.label, exc)
                logger.warning('分解住院补读失败，涉及 %d 条。%s', len(batch), problem)
                errors.update(dict.fromkeys(batch, problem))
                records = ()
                break
        requested = set(batch)
        for visit_id, *values in records:
            key = str(visit_id).strip()
            if key in requested:
                rows[key].append({name: _field_text(name, value) for name, value in zip(_FIELDS, values)})
    return rows, errors


def _time(value):
    if not value:
        return None
    try:
        if value.isdigit() and len(value) in (8, 14):
            return datetime.strptime(value, '%Y%m%d' if len(value) == 8 else '%Y%m%d%H%M%S')
        parsed = parse_datetime(value.replace('/', '-'))
    except (ValueError, OverflowError):
        return None
    if parsed and timezone.is_aware(parsed):
        return timezone.make_naive(parsed)
    return parsed


def _unknown_identity(certno):
    return (
        not certno or '*' in certno or '×' in certno or 'xxx' in certno.casefold()
        or certno in {'无', '已脱敏', '未提供', '无证件', '无身份证', '未采集', '未登记', '未填写',
                      '身份证不详', '身份证号不详', '证件号不详', '身份证未知', '无身份证号', '未办理'}
        or bool(re.fullmatch(r'(\d)\1{14,17}[Xx]?', certno))
        or not certno.strip('0') or bool(re.fullmatch(r'\d+\.\d+|\d+(?:\.\d+)?[Ee][+-]?\d+', certno))
    )


def _absent(row):
    absent = {name for name in _FIELDS if not row[name]}
    if _unknown_identity(row['certno']):
        absent.add('certno')
    absent.update(name for name in _DATES if not _time(row[name]))
    return absent


def _corroborated(record, visit=None):
    """Before lookup require independent evidence. After lookup verify it."""
    identity = record['certno']
    if not _unknown_identity(identity) and (visit is None or visit['certno'] == identity):
        return True
    start, end = (_time(record[k]) for k in _DATES)
    if not start or not end or end < start:
        return False
    if visit is None:
        return True
    return all((dt := _time(visit[k])) and dt.date() == expected.date()
               for k, expected in zip(_DATES, (start, end)))


def _merge_visit(row, matches, *, evidence=None):
    """A conflict is terminal. Do not silently replace a conflicting visit."""
    active = [item for item in matches if item['vali_flag'] == '0'] or matches
    match = active[0]
    if any(item != match for item in active):
        return None, '分解住院在 mdtrt_d 匹配到多个不同就诊记录，请核对住院号。'
    if (row['fixmedins_code'] != match['fixmedins_code'] or
            (not _unknown_identity(row['certno']) and not _unknown_identity(match['certno'])
             and row['certno'] != match['certno'])):
        return None, '病历与 mdtrt_d 就诊身份不一致，无法核实分解住院。'
    for column in _DATES:
        original, actual = _time(row[column]), _time(match[column])
        if original and actual:
            precise = len(row[column]) > 10 and len(match[column]) > 10
            if original.date() != actual.date() or (
                    precise and original.replace(microsecond=0) != actual.replace(microsecond=0)):
                return None, '病历与 mdtrt_d 入院或出院时间不一致，无法核实分解住院。'
    if evidence is not None and not _corroborated(evidence, match):
        return None, '补查记录缺少可核对的证件号或完整入出院日期，未采用。'
    for column in ('otp_wm_diag', 'otp_wm_diag_dise_code', 'vali_flag', 'adm_way_code'):
        if row[column] and match[column] and row[column] != match[column]:
            return None, '病历与 mdtrt_d 的就诊字段不一致，请核对 ' + column + '。'
    merged = row.copy()
    for column in _absent(row):
        if match[column]:
            merged[column] = match[column]
    # Prefer actual times to date-only exports on the same calendar day.
    for column in _DATES:
        if _time(match[column]) and len(row[column]) <= 10 and len(match[column]) > 10:
            merged[column] = match[column]
    return merged, None


def _read_batch(org, lookup):
    """Keep failures attached to the requested keys, including probe errors."""
    try:
        source = visit_source()
    except VisitSourceError as exc:
        logger.warning('%s', exc)
        return {}, dict.fromkeys(lookup, str(exc))
    return load_visits(source, org, lookup)


def _resolve_fields(snapshots, org):
    """Original-source tasks alone retain their own ODS visit lookup."""
    numbers = {key: row.get('_visit_no', key) for key, row in snapshots.items()}
    counts = Counter(numbers.values())
    problems, pending = {}, []
    for key, row in snapshots.items():
        if '未办' in row['certno'] or '-' in row['certno']:
            continue
        if row.get('_conflict') or counts[numbers[key]] > 1 or row.get('_export_no', key) != key:
            problems[key] = '病历就诊字段冲突或住院标识不唯一，无法核实住院记录。'
        elif org and row['fixmedins_code'] != org:
            problems[key] = '病历与任务的机构代码不一致，未跨机构查询。'
        elif _absent(row):
            if org:
                pending.append(key)
            elif _absent(row) != {'adm_way_code'}:
                problems[key] = '分解住院缺少就诊字段，请指定医疗机构代码以便从 mdtrt_d 读取。'

    resolved = dict(snapshots)
    if pending:
        records, errors = _read_batch(org, [numbers[k] for k in pending])
        for key in pending:
            row, number = resolved[key], numbers[key]
            matches = records.get(number, [])
            if matches:
                combined, conflict = _merge_visit(row, matches, evidence=row if number != key else None)
                if conflict:
                    problems[key] = conflict
                    continue
                resolved[key] = row = combined
                reason = '原始医疗库 mdtrt_d 与病历合并后仍缺少 ' + '、'.join(sorted(_absent(row))) + '。'
            else:
                reason = errors.get(number) or '原始医疗库 mdtrt_d 未找到该机构和住院号，请核对 fixmedins_code 与 ipt_otp_no。'
            if _absent(row) - {'adm_way_code'}:
                problems[key] = reason
    for key, row in resolved.items():
        yield key, row if key not in problems else None, problems.get(key)


def _resolve_hainan(snapshots, org):
    by_patient = defaultdict(set)
    problems = {}
    for key, row in snapshots.items():
        if not row.get('_hainan'):
            problems[key] = '未按三医出院主诊断口径提取病历。'
        elif not org or row['fixmedins_code'] != org:
            problems[key] = '病历机构代码与任务不一致或缺失。'
        elif row['_export_no'] and row['_export_no'] != key:
            problems[key] = '病历住院流水号与任务不一致。'
        elif row['_problem']:
            problems[key] = row['_problem']
        elif not row['_patient_id'] and not row['certno']:
            problems[key] = '三医病历缺少可用患者 ID 和证件号，无法跨住院配对。'
        elif row['_patient_id'] == key and not row['certno']:
            problems[key] = '患者 ID 与住院流水号相同，无法确认跨次住院身份。'
        elif row['_patient_id'] and row['certno'] and row['_patient_id'] != key:
            by_patient[row['_patient_id']].add(row['certno'])

    for key, row in snapshots.items():
        if key in problems:
            yield key, None, problems[key]
            continue
        patient = row['_patient_id'] if row['_patient_id'] != key else ''
        cert = row['certno']
        if len(by_patient[patient]) > 1:
            yield key, None, '同一机构的患者 ID 与证件号关联冲突，未配对。'
            continue
        # One certificate may span multiple encounter-specific patient IDs.
        # A patient ID can bridge a missing certificate only if unambiguous.
        cert = cert or next(iter(by_patient[patient]), '')
        identity = ('cert', cert) if cert else ('patient', patient)
        yield key, dict(row, _identity=identity), None


def _pairs(history, current):
    for previous in history:
        yield {
            '前次住院': previous.copy(),
            '本次住院': current.copy(),
            '入院相隔天数': (current['入院时间'].date() - previous['入院时间'].date()).days,
            '前次已出院': current['入院时间'] > previous['出院时间'],
        }


def split_contexts(snapshots, org, *, hainan=False, anchors=None, patient_keys=None):
    """Yield one outcome per anchor visit, with all earlier same-person visits."""
    if len(snapshots) < 2 and anchors is None:
        for key in snapshots:
            yield key, '分解住院需要同一任务内至少两个不同且可读取的住院号。', ()
        return
    groups = defaultdict(list)
    date_only_ends = set()
    date_only_starts = set()
    visits_by_source = _resolve_hainan(snapshots, org) if hainan else _resolve_fields(snapshots, org)
    for key, row, error in visits_by_source:
        if error:
            yield key, error, ()
            continue
        if hainan:
            identity = row['_identity']
            diagnosis, code = row['_name'], row['_code']
        else:
            identity = row['certno']
            if '未办' in identity or '-' in identity:
                yield key, None, ()
                continue
            if _unknown_identity(identity) or not row['fixmedins_code'] or (org and row['fixmedins_code'] != org):
                yield key, '未获取到可靠的就诊身份或机构信息，无法核实分解住院。', ()
                continue
            diagnosis, code = row['otp_wm_diag'], row['otp_wm_diag_dise_code']
            if not all((row['vali_flag'], diagnosis, code)):
                yield key, '分解住院缺少有效标志、门诊西医诊断或疾病编码。', ()
                continue
        start, end = _time(row['adm_time']), _time(row['dscg_time'])
        if not start or not end or end < start:
            yield key, '分解住院缺少有效的入院、出院时间。', ()
            continue
        if len(row['dscg_time']) <= 10:
            date_only_ends.add(key)
        if len(row['adm_time']) <= 10:
            date_only_starts.add(key)
        visit = {
            '住院号': key, '入院时间': start, '出院时间': end,
            '诊断': diagnosis, 'ICD编码': code,
            '入院方式': row['adm_way_code'], '有效标志': row['vali_flag'],
        }
        if hainan:
            visit.update({'诊断口径': HAINAN_BASIS, '入院途径': row['_route']})
            if patient_keys is not None:
                patient_keys[key] = identity
        groups[(row['fixmedins_code'], identity)].append(visit)

    for visits in groups.values():
        visits.sort(key=lambda visit: (visit['入院时间'], visit['住院号']))
        for index, current in enumerate(visits):
            if anchors is not None and current['住院号'] not in anchors:
                continue
            if not hainan and index and not current['入院方式']:
                yield current['住院号'], '分解住院缺少本次入院方式代码。', ()
            else:
                # Date-only discharges are not known to have occurred at midnight.
                history = [v for v in visits[:index] if not (
                    (v['住院号'] in date_only_ends or current['住院号'] in date_only_starts)
                    and v['出院时间'].date() == current['入院时间'].date()
                )]
                problem = ('出院或入院时间只有日期，无法确定同日再次入院的先后顺序。'
                           if len(history) < index else None)
                yield current['住院号'], problem, _pairs(history, current)
