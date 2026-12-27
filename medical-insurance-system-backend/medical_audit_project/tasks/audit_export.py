"""One authenticated, read-only workbook for the task's 病例问题 dialog."""
from collections import Counter
from tempfile import SpooledTemporaryFile

from django.http import FileResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from engine.rule_locations import issues_with_locations
from .audit_checks import FIELD_NAMES, LINK_PROBLEM, case_checks, rule_checks
from .audit_sources import complete_sources, index_sources, numbered_sources
from .models import Task


XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
MAX_DATA_ROWS = 1048575
DIAGNOSTIC_COLUMNS = [
    ('错误类型', 21), ('具体错误', 55), ('代码来源', 24), ('函数名', 24),
    ('出错行号', 13), ('出错列号', 13), ('出错代码', 72), ('代码版本', 18), ('定位依据', 44),
]
RULE_COLUMNS = [('规则编号', 32), ('规则名称', 35), ('规则类型', 19)]
CODE_KEY = ('代码索引', 14)
FULL_SOURCE = '错误规则完整代码'
NUMBERED_SOURCE = '代码逐行查看'


def _text(sheet, value):
    if not isinstance(value, str):
        return value
    value = ILLEGAL_CHARACTERS_RE.sub('', value).replace('\uffff', '').replace('\ufffe', '')
    # Explicit text prevents user-controlled names, IDs and snippets becoming formulas or Excel errors.
    if value.startswith(('=', '#')):
        cell = WriteOnlyCell(sheet, value=value)
        cell.data_type = 's'
        return cell
    return value


def _table(book, title, columns, rows, freeze='B2'):
    """Stream grouped issues without retaining a Cartesian product of visits and rules."""
    part = 0
    rows = iter(rows)
    item = next(rows, None)
    while True:
        part += 1
        sheet = book.create_sheet(title if part == 1 else f'{title} {part}')
        sheet.freeze_panes = freeze
        sheet.sheet_view.showGridLines = title != '核查汇总'
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.sheet_properties.tabColor = '137B72' if title == '核查汇总' else '215289'
        sheet.row_dimensions[1].height = 25
        header = []
        for i, (label, width) in enumerate(columns, 1):
            sheet.column_dimensions[get_column_letter(i)].width = width
            cell = WriteOnlyCell(sheet, value=label)
            cell.fill = PatternFill('solid', fgColor='174574')
            cell.font = Font(color='FFFFFF', bold=True)
            cell.alignment = Alignment(vertical='center')
            header.append(cell)
        sheet.append(header)
        count = 0
        while item is not None and count < MAX_DATA_ROWS:
            row = [_text(sheet, v) for v in item]
            if title in (FULL_SOURCE, NUMBERED_SOURCE):
                highlighted = title == NUMBERED_SOURCE and item[4] == '报错行'
                for col, value in enumerate(row):
                    if value is None:
                        continue
                    cell = value if hasattr(value, 'data_type') else WriteOnlyCell(sheet, value=value)
                    if col == len(row) - 1:
                        cell.font = Font(name='Consolas', size=10, color='922B17' if highlighted else '17365D')
                    cell.alignment = Alignment(vertical='top', wrap_text=title == FULL_SOURCE or col == len(row)-1)
                    if highlighted:
                        cell.fill = PatternFill('solid', fgColor='FFDFB8')
                    row[col] = cell
                if title == FULL_SOURCE:
                    sheet.row_dimensions[count + 2].height = min(300, max(60, 15 * (item[-1].count('\n') + 1)))
            sheet.append(row)
            count += 1
            item = next(rows, None)
        if count:
            sheet.auto_filter.ref = f'A1:{get_column_letter(len(columns))}{count + 1}'
        sheet.close()
        if item is None:
            return


def _detail(d, fallback=''):
    return (d.get('error_type'), d.get('message') or fallback, d.get('source'), d.get('function'),
            d.get('line'), d.get('column'), d.get('snippet'), d.get('version'),
            d.get('basis') or '未记录代码位置')


def _errors(task, issues):
    for issue in issues:
        detail = (issue['rule_id'], issue.get('name'), issue.get('type'), issue['reason'],
                  *_detail(issue.get('diagnostic') or {}, issue['reason']), issue['code_key'])
        for visit in issue['hospitalization_ids']:
            yield (task.pk, task.name, str(visit), *detail)


def _rules(checks, failures, sources):
    for check in checks:
        rule = check.rule
        info = (rule.rule_id, rule.drug_name or rule.description, rule.type, failures[rule.rule_id],
                '是' if check.repaired else '否')
        for d in check.diagnostics:
            source = sources.get((rule.rule_id, d['version']))
            yield (*info, '当前执行代码', '需处理' if check.failed else '静态检查通过', *_detail(d),
                   source.key if source else '')
        for d in check.original_errors:
            source = sources.get((rule.rule_id, d['version']))
            yield (*info, '兼容前保存代码', '原问题（供对照）', *_detail(d), source.key if source else '')


def _cases(task, stats, failures):
    for visit, status, flags, problem in case_checks(task, stats):
        values = ['有' if flags[key] else '无' for key in FIELD_NAMES] if flags else [None] * len(FIELD_NAMES)
        yield (str(visit), status, failures[str(visit)], *values,
               ('待核对' if problem else '未触发关联提示') if flags else '无法核查', problem)


def _summary(task, checks, stats, failures):
    total = len(task.hospitalization_ids or [])
    yield '任务编号', task.pk, task.name
    yield '数据源', task.get_data_source_display(), '导出时间 ' + timezone.localtime().strftime('%Y-%m-%d %H:%M:%S %Z')
    yield '已记录报错次数', sum(failures.values()), '按住院号展开，见「报错明细」。' if failures else '未保存逐项报错，不能据此判定全部通过。'
    yield '涉及报错规则数', len(failures), '旧任务的当前代码仅供参考，无法确认的行列留空。'
    yield '查看完整代码', FULL_SOURCE, '按代码索引查找。长代码按分段序号依次拼接，保留原缩进和换行。'
    yield '查看报错行', NUMBERED_SOURCE, '按代码索引筛选，橙色标出报错行。历史任务请先核对版本依据。'
    yield '核查规则数', len(checks), '按本任务当前所选方案和规则核查。' if checks else '没有可核查的规则。'
    yield '静态检查通过', sum(not row.failed for row in checks), '仅检查代码，不执行规则。实际审核结果以任务运行记录为准。'
    yield '运行时修复', sum(row.repaired for row in checks), '含运行时兼容模板。保存代码存在问题时另列原问题供对照。'
    yield '需处理规则数', sum(row.failed for row in checks), '在「规则代码核查」筛选“需处理”。多处问题按规则编号去重统计。'
    yield '计划病例数', total, '病例字段核查只读取该任务已有的三医缓存。'
    if task.data_source != Task.DataSource.HAINAN_EMR:
        yield '病例字段核查', '不适用', '该任务使用其他数据源，无法核查三医缓存。'
        return
    readable = stats['缓存可读']
    yield '缓存可读', readable, '只核对可读病例，字段至少有一行有效值即计为一例。'
    yield '无缓存或缓存异常', total - readable, '对应字段留空，不计为缺失。详见「病例字段核查」。'
    for field in FIELD_NAMES + [LINK_PROBLEM]:
        note = '有有效值的病例数'
        if field == '其中含目录补名':
            note = '按药品国家编码精确匹配目录后补充通用名的病例数'
        elif field == LINK_PROBLEM:
            note = '需核对收费、医嘱号关联或检查检验报告的病例数'
        yield field, stats[field] if readable else '无法核查', note if readable else '未读到有效缓存。'


def audit_workbook(task):
    issues = issues_with_locations(task)
    checks = list(rule_checks(task))
    sources = index_sources(task, issues, checks)
    by_rule, by_visit, stats = Counter(), Counter(), Counter()
    for row in issues:
        by_rule[row['rule_id']] += len(row['hospitalization_ids'])
        by_visit.update(map(str, row['hospitalization_ids']))
    # Stats are gathered while reading each batch. No raw medical record goes into the file.
    cases = list(_cases(task, stats, by_visit))
    book = Workbook(write_only=True)
    _table(book, '核查汇总', [('核查项目', 35), ('结果', 27), ('说明', 85)],
           _summary(task, checks, stats, by_rule))
    _table(book, '报错明细', [('任务编号', 13), ('任务名称', 28), ('住院号', 23), *RULE_COLUMNS,
                           ('报错原因', 54), *DIAGNOSTIC_COLUMNS, CODE_KEY], _errors(task, issues), 'D2')
    _table(book, '规则代码核查', [*RULE_COLUMNS, ('已记录报错次数', 19), ('运行时修复', 15),
                              ('核查对象', 22), ('检查结果', 23), *DIAGNOSTIC_COLUMNS, CODE_KEY],
           _rules(checks, by_rule, sources))
    _table(book, '病例字段核查', [('住院号', 23), ('缓存状态', 26), ('已记录报错次数', 19),
                              *((k, max(15, len(k) * 2 + 4)) for k in FIELD_NAMES),
                              ('虚记费用关联或报告', 25), ('待核对原因', 80)], cases)
    _table(book, FULL_SOURCE, [CODE_KEY, *RULE_COLUMNS, ('代码版本', 18), ('代码来源', 22),
                              ('版本依据', 42), ('出错行号', 18), ('具体错误', 50), ('规则描述', 54),
                              ('分段序号', 13), ('总段数', 11), ('完整代码', 108)],
           complete_sources(sources.values()), 'C2')
    _table(book, NUMBERED_SOURCE, [CODE_KEY, ('规则编号', 32), ('代码版本', 18), ('行号', 11),
                                  ('定位', 13), ('行内分段', 13), ('代码内容', 110)],
           numbered_sources(sources.values()), 'C2')
    out = SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    try:
        book.save(out)
        out.seek(0)
        return FileResponse(out, content_type=XLSX, as_attachment=True,
                            filename=f'报错与核查_任务{task.pk}.xlsx',
                            headers={'Cache-Control': 'private, no-store'})
    except Exception:
        out.close()
        raise
