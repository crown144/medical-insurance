"""Narrow, reversible adaptations for previously imported DB rules."""
import ast
import re
from functools import lru_cache

from cases.hainan_rule_fields import rule_value
from engine.imported_drugs import normalized, template
from engine.rule_diagnostics import RuleExecutionError

SYNTAX_RULE = 'R-20261124092921916272'
EXPENSE_RULE = 'R-1787301493798'


@lru_cache(maxsize=512)
def compiled_rule(code):
    # Only immutable bytecode is shared. Each invocation has its own namespace.
    return compile(code, '<rule>', 'exec', dont_inherit=True)


def _simple_repair(code, error):
    """Repair punctuation only at the reported token, never remove a line or condition."""
    lines = code.splitlines(keepends=True)
    if not error.lineno or error.lineno > len(lines):
        return ''
    line = lines[error.lineno - 1]
    pos = (error.offset or 0) - 1
    candidates = []
    punctuation = {'，': ',', '：': ':', '（': '(', '）': ')', '【': '[', '】': ']'}
    if 0 <= pos < len(line) and line[pos] in punctuation:
        candidates.append(line[:pos] + punctuation[line[pos]] + line[pos + 1:])
    if 'f-string' in error.msg:
        # Python 3.11 cannot reuse an f-string's delimiter inside {...}.
        for quote in ('"', "'"):
            start = line.find('f' + quote)
            if start < 0 or quote * 3 in line or '\\' in line:
                continue
            # End at the first outside delimiter. Never merge adjacent
            # arguments or expressions into the f-string.
            depth = 0
            for end in range(start + 2, len(line)):
                char = line[end]
                if char == '{':
                    depth += 1
                if char == '}':
                    depth -= 1
                if depth < 0:
                    break
                if char == quote and not depth:
                    body = line[start + 2:end]
                    if body.count(quote) >= 2:
                        candidates.append(line[:start + 1] + quote * 3 + body + quote * 3 + line[end + 1:])
                    break
    if "expected ':'" in error.msg and re.match(r'^\s*(?:if |elif |else\s*$|for )', line):
        candidates.append(line.rstrip() + ':\n')
    if 'forgot a comma' in error.msg and getattr(error, 'end_lineno', None) == error.lineno + 1:
        candidates.append(line.rstrip() + ',\n')
    valid = set()
    for replacement in candidates:
        lines[error.lineno - 1] = replacement
        source = ''.join(lines)
        try:
            compiled_rule(source)
            tree = ast.parse(source)
        except SyntaxError:
            continue
        if (len(tree.body) == 1 and isinstance(tree.body[0], ast.FunctionDef)
                and tree.body[0].name == 'execute_rule'
                and any(isinstance(node, ast.Return) for node in ast.walk(tree))):
            valid.add(source)
    return valid.pop() if len(valid) == 1 else ''


@lru_cache(maxsize=16)
def _repair(code):
    try:
        compiled_rule(code)
    except IndentationError as exc:
        # Task 61: the editor appended a second, indented copy of the whole
        # function. Never choose between different bodies or drop extra code.
        lines = code.splitlines(keepends=True)
        if exc.lineno and 1 < exc.lineno <= len(lines):
            first = ''.join(lines[:exc.lineno - 1]).strip()
            second = ''.join(lines[exc.lineno - 1:]).strip()
            if first == second and first.startswith('def execute_rule(') and not entry_problem(first):
                tree = ast.parse(first)
                if len(tree.body) == 1 and any(isinstance(n, ast.Return) for n in ast.walk(tree)):
                    return first
        return ''
    except SyntaxError as exc:
        return _simple_repair(code, exc)
    return ''


def effective_code(rule):
    code = rule.rule_code or ''
    if getattr(rule, 'uses_feedback', False):
        return code
    if not code.strip():
        return template(rule)
    if (rule.rule_id == SYNTAX_RULE and rule.type == '超限定用药'
            and normalized(rule.drug_name) == '硝呋太尔制霉素阴道软胶囊'):
        return _repair(code) or code
    return code


def entry_problem(code, *, allow_item=False):
    """Static check only. No imports, calls, or decorators from the submitted rule run here."""
    try:
        compiled_rule(code)
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f'执行代码语法错误（第 {exc.lineno} 行，第 {exc.offset} 列）{exc.msg}'
    except (ValueError, RecursionError):
        return '无法解析规则执行代码。'
    entries = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'execute_rule']
    if len(entries) != 1:
        return '须定义一个 execute_rule(ctx) 入口函数。'
    args = entries[0].args
    count = len(args.posonlyargs) + len(args.args)
    if ((not count and not args.vararg) or count - len(args.defaults) > (2 if allow_item else 1)
            or any(default is None for default in args.kw_defaults)):
        return '入口函数必须支持以一个病历参数调用 execute_rule(ctx)。'
    return ''


@lru_cache(maxsize=512)
def alternative_medication_names(code):
    """Recognize only the generated OR search on the same rows for the same drug."""
    if not all(key in code for key in ('药品通用名', '药品名称', 'target_items_1', 'target_items_2')):
        return False
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return False
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef):
        return False
    body = tree.body[0].body
    if len(body) < 6:
        return False
    # Compare the data flow, not raw indentation, comments or quote styles.
    prefix = [ast.unparse(node) for node in body[:6]]
    if prefix[0] != "med_list = get_val(ctx, '用药信息', default=[])":
        return False
    if prefix[3:] != ['target_items = target_items_1 + target_items_2',
                      'is_target = len(target_items) > 0',
                      'if not is_target:\n    return submit_result(is_applicable=False)']:
        return False
    fields, targets = set(), set()
    for number, stmt in enumerate(body[1:3], 1):
        if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name) and stmt.targets[0].id == f'target_items_{number}'):
            return False
        call = stmt.value
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == 'filter_list'
                and not call.keywords and len(call.args) == 4 and isinstance(call.args[0], ast.Name)
                and call.args[0].id == 'med_list' and all(isinstance(a, ast.Constant) for a in call.args[1:])
                and call.args[3].value == 'contains' and isinstance(call.args[2].value, str) and call.args[2].value):
            return False
        fields.add(call.args[1].value)
        targets.add(call.args[2].value)
    return fields == {'药品名称', '药品通用名'} and len(targets) == 1


def check_expense_links(ctx):
    """No join by name, ID suffix or the position of a row."""
    def values(rows, field):
        return {str(v) for row in rows if isinstance(row, dict)
                and (v := rule_value(row.get(field))) is not None}

    missing = []
    for report, field in (('检查报告', '检查项目'), ('检验报告', '检验项目')):
        rows = ctx.get(field)
        if not isinstance(rows, list) or (rows and not values(rows, field)):
            missing.append(f'缺少有效的{report}.{field}')
    orders, charges = ctx.get('医嘱'), ctx.get('收费报告')
    if not isinstance(orders, list) or not isinstance(charges, list):
        missing.append('缺少医嘱或收费报告')
    elif charges:
        related = [row for row in charges if row.get('费用类别') in ('检查费', '化验费', '检验费')]
        candidates = related or charges
        left, right = values(orders, 'ORDER_NO'), values(candidates, 'ORDER_NO')
        if not left or not right:
            missing.append('缺少有效的医嘱号或收费报告.ORDER_NO')
        elif not left.intersection(right):
            missing.append('收费报告.ORDER_NO 与医嘱号无精确匹配，无法核实收费与医嘱的关联')
        elif right - left or any(rule_value(row.get('ORDER_NO')) is None for row in candidates):
            missing.append('部分收费报告.ORDER_NO 无法与医嘱号精确匹配，需核实关联')
    if missing:
        raise RuleExecutionError('；'.join(missing) + '。')
