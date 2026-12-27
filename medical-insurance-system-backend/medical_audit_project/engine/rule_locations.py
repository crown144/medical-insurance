"""Small exportable diagnostics. Never serialize frames, locals or raw exception values."""
import ast
import builtins
import hashlib
import re
import symtable
from functools import lru_cache

from .rule_compat import compiled_rule, entry_problem
from .rule_diagnostics import RuleExecutionError


class IssueReason(str):
    """Preserve the on_error(rule, reason) interface for existing engine callers."""
    def __new__(cls, reason, diagnostic, code):
        instance = super().__new__(cls, reason)
        instance.diagnostic = diagnostic
        instance.code = code
        return instance


@lru_cache(maxsize=512)
def code_version(code):
    return hashlib.sha256(code.encode('utf-8')).hexdigest()[:12] if code else ''


_SENSITIVE = re.compile(
    r'password|api[_-]?key|secret|authorization|bearer\s+|://[^/ ]+@|密码|密钥|'
    r'(?:access[_-]?token|token|passwd|pwd)[\'"]?\s*[:=]|sk-[\w-]{16,}', re.I)


def export_source(code):
    """Keep every source line and indentation, without embedding literal credentials."""
    def safe_line(match):
        line = match.group()
        if _SENSITIVE.search(line):
            return line[:len(line) - len(line.lstrip())] + '# [敏感配置已隐藏]'
        return line
    return re.sub(r'[^\r\n]+', safe_line, code)


def _snippet(code, line):
    lines = code.splitlines() if line else []
    if not line or line < 1 or line > len(lines):
        return ''
    text = re.sub(r'[\x00-\x08\x0b-\x1f]', '', lines[line - 1])
    # Literal secrets and exception payloads must not be repeated in reports.
    if _SENSITIVE.search(text):
        return '（此行可能含敏感配置，已隐藏）'
    text = re.sub(r'(\braise\s+[\w.]+\s*\().*', r'\1…)', text)
    return text if len(text) <= 600 else text[:599] + '…'


def location(code, kind, message, *, line=None, column=None, function='', source='规则库', basis='执行时记录'):
    return {'error_type': kind, 'message': message, 'line': line, 'column': column,
            'function': function, 'source': source, 'snippet': _snippet(code, line),
            'version': code_version(code), 'basis': basis}


def syntax_location(code, error, source, basis):
    return location(code, type(error).__name__, error.msg, line=error.lineno,
                    column=error.offset if (error.offset or 0) > 0 else None, source=source, basis=basis)


def runtime_reason(rule, code, exc, reason, reads):
    source = ('任务反馈' if getattr(rule, 'uses_feedback', False)
              else getattr(rule, 'runtime_source', '规则库'))
    if code and code != rule.rule_code:
        source = '运行时兼容代码'
    if isinstance(exc, SyntaxError):
        return IssueReason(reason, syntax_location(code, exc, source, '执行时编译'), code)
    tb, line, function = exc.__traceback__, None, ''
    while tb:
        frame = tb.tb_frame.f_code
        if frame.co_filename == '<rule>':
            line, function = tb.tb_lineno, frame.co_name
        tb = tb.tb_next
    kind = type(exc).__name__
    message = reason
    if isinstance(exc, RuleExecutionError):
        if not code.strip():
            kind = '缺少执行代码'
        elif reads and reads.missing and reason.startswith('缺少'):
            kind = '字段缺失'
            if reads.missing.position:
                line, function = reads.missing.position
        elif any(token in reason for token in ('医嘱号', '检验报告', '可核实', '缺少有效', '缺少明确')):
            kind = '数据待核实'
        elif '模型' in reason:
            kind = '模型调用'
        else:
            kind = '规则配置或返回值'
    elif isinstance(exc, NameError) and exc.name:
        message = f'未定义名称 {exc.name}'
    elif isinstance(exc, KeyError):
        message = reason if '缺少字段' in reason else '读取了不存在的键'
    else:
        message = {
            'ZeroDivisionError': '除数为零', 'IndexError': '下标超出范围',
            'TypeError': '参数或数据类型不匹配', 'AttributeError': '对象缺少所需属性或方法',
            'ValueError': '取值或转换格式不正确', 'OverflowError': '数值超出可处理范围',
        }.get(kind, reason)
    basis = '执行时记录' if line else '执行时记录，未进入规则代码或无对应行'
    if kind == '字段缺失' and line:
        basis = '执行时首次缺失字段读取位置'
    return IssueReason(reason, location(code, kind, message, line=line, function=function, source=source, basis=basis), code)


def unknown_names(code, feedback=False):
    from .over_standard_v2 import RULE_DEFAULTS
    from rules.services.feedback_code import FEEDBACK_BUILTINS
    root = symtable.symtable(code, '<rule>', 'exec')
    known = set(FEEDBACK_BUILTINS) if feedback else set(dir(builtins)) | RULE_DEFAULTS.keys()
    known.update(('get_val', 'filter_list', 'calc_stats', 'list_contains', 'is_compare', 'llm_bool',
                  'get_order_frequency_evidence', 'imported_drug_evidence', 'submit_result', 'json',
                  're', 'logger', 'print', 'match_value', 'drug_name', 'rule_id', '__builtins__'))
    known.update(s.get_name() for s in root.get_symbols() if s.is_assigned() or s.is_imported())

    def names(table):
        for symbol in table.get_symbols():
            if symbol.is_global() and symbol.is_referenced() and symbol.get_name() not in known:
                yield symbol.get_name()
        for child in table.get_children():
            yield from names(child)
    return sorted(set(names(root)))


def static_diagnostics(code, source='规则库', feedback=False):
    """Read syntax and symbol tables only. Do not run even top-level rule code."""
    basis = '静态检查'
    if not code.strip():
        return [location('', '缺少执行代码', '未保存执行代码。', source=source, basis=basis)]
    try:
        compiled_rule(code)
    except SyntaxError as exc:
        return [syntax_location(code, exc, source, basis)]
    except (ValueError, RecursionError):
        return [location(code, '解析失败', '无法解析规则执行代码。', source=source, basis=basis)]
    problem = entry_problem(code)
    if problem:
        return [location(code, '入口错误', problem, source=source, basis=basis)]
    names = set(unknown_names(code, feedback))
    if not names:
        return []
    diagnostics = []
    tree = ast.parse(code)
    functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    lines = code.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    for node in sorted(ast.walk(tree), key=lambda n: (getattr(n, 'lineno', 0), getattr(n, 'col_offset', 0))):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in names:
            # Python AST offsets count UTF-8 bytes. Excel users count characters from one.
            column = len(lines[node.lineno - 1].encode()[:node.col_offset].decode()) + 1
            function = next((f.name for f in reversed(functions)
                             if f.lineno <= node.lineno <= f.end_lineno), '')
            diagnostics.append(location(code, 'NameError', f'可能未定义名称 {node.id}', line=node.lineno,
                                        column=column, function=function, source=source, basis='静态检查，需核对执行路径'))
            names.remove(node.id)
    return diagnostics


def issues_with_locations(task):
    """Old rows have no execution snapshot. Only label their current code as a reference."""
    # Source snapshots are only for the authenticated workbook. Keep detail/list
    # responses and patient-facing reports small and free of full source code.
    issues = [{k: v for k, v in row.items() if k not in ('code_snapshot', 'snapshot_version')}
              for row in task.rule_issues or []]
    old = {row['rule_id'] for row in issues if not row.get('diagnostic')
           and re.search(r'执行代码第 \d+ 行语法错误|缺少函数或变量 |缺少执行代码|缺少模块 |缺少字段或有效值 ', row['reason'])}
    if not old:
        return issues
    from tasks.models import TaskRule
    links = TaskRule.objects.filter(task_id=task.pk, rule__rule_id__in=old).select_related('rule')
    sources = {link.rule.rule_id: (link.feedback_code or link.rule.rule_code or '',
                                   '任务反馈' if link.feedback_code else '规则库') for link in links}
    result = []
    for row in issues:
        if row.get('diagnostic') or row['rule_id'] not in old:
            result.append(row)
            continue
        code, source = sources.get(row['rule_id'], ('', ''))
        reason = row['reason']
        syntax = re.search(r'执行代码第 (\d+) 行语法错误', reason)
        name = re.search(r'缺少函数或变量 (\w+)', reason)
        basis = '历史记录，代码取自当前版本，仅供参考'
        if syntax:
            line = int(syntax[1])
            detail = location(code, 'SyntaxError', reason, line=line, source=source, basis=basis)
            try:
                compiled_rule(code)
            except SyntaxError as exc:
                if exc.lineno == line:
                    detail = syntax_location(code, exc, source, basis)
            except (ValueError, RecursionError):
                pass
        elif name:
            hits = [i for i, text in enumerate(code.splitlines(), 1)
                    if re.search(r'\b' + re.escape(name[1]) + r'\b', text) and not text.lstrip().startswith('#')]
            detail = location(code, 'NameError', reason, line=hits[0] if len(hits) == 1 else None,
                              source=source, basis=basis if len(hits) == 1 else '历史记录，无法唯一确定报错行')
        elif '缺少执行代码' in reason:
            detail = location('', '缺少执行代码', reason, source=source, basis='历史记录，当时没有执行代码')
        else:
            detail = location('', '字段缺失', reason, source=source, basis='历史记录，未保存字段读取行号')
        result.append({**row, 'diagnostic': detail})
    return result


def diagnostic_text(issue):
    detail = issue.get('代码定位')
    if not detail:
        return issue['未完成原因']
    pos = f"第 {detail['line']} 行" if detail.get('line') else ''
    if detail.get('column'):
        pos += f"第 {detail['column']} 列"
    label = '  '.join(filter(None, [detail.get('error_type'), detail.get('source'),
                                    detail.get('function'), pos, detail.get('version')]))
    message = detail.get('message') if detail.get('message') != issue['未完成原因'] else ''
    return '\n'.join(filter(None, [issue['未完成原因'], label, message, detail.get('snippet'), detail.get('basis')]))
