"""Diagnostic information from the reads made by one rule on one case."""
import re
import sys

from cases.hainan_rule_fields import rule_value


class RuleExecutionError(RuntimeError):
    """An actionable message suitable for the task report."""


def _empty(value):
    if isinstance(value, (dict, bool)):
        return False
    if isinstance(value, list):
        return bool(value) and all(_empty(item) for item in value)
    return rule_value(value) is None


class MissingReads(set):
    position = None

    def add(self, reason):
        super().add(reason)
        if self.position is None:
            frame = sys._getframe(1)
            for _ in range(4):
                if frame is None:
                    break
                if frame.f_code.co_filename == '<rule>':
                    self.position = frame.f_lineno, frame.f_code.co_name
                    break
                frame = frame.f_back


class RuleContext(dict):
    """Track direct ctx.get reads while preserving normal dict behaviour."""

    def __init__(self, source):
        super().__init__(source)
        self.missing = MissingReads()
        self.has_value = False

    def get(self, key, default=None):
        if key not in self:
            self.missing.add(f'缺少模块 {key}')
            return default
        return self[key]

    def __getitem__(self, key):
        value = super().__getitem__(key)
        if not _empty(value):
            self.has_value = True
        return value


class RuleReads:
    """Observe executed paths only. A present, empty collection is a valid input."""

    def __init__(self, ctx, get_val, filter_list, *, paired_names=False):
        self.ctx = ctx
        self._get = get_val
        self._filter = filter_list
        self.context = RuleContext(ctx)
        self.missing = self.context.missing
        self.paths = {id(self.context): ''}
        self.paired_names = paired_names

    def _path(self, source, field):
        prefix = self.paths.get(id(source))
        if prefix is None or not isinstance(field, str):
            return None
        return f'{prefix}.{field}' if prefix else field

    def get_val(self, source, path, default=None):
        value = self._get(self.ctx if source is self.context else source, path)
        full_path = self._path(source, path)
        if full_path:
            if _empty(value):
                # Iterating an empty section cannot demonstrate a missing column.
                if not isinstance(source, list) or source:
                    root = full_path.split('.')[0]
                    if self.ctx.get(root) is None:
                        detail = f'（{full_path}）' if full_path != root else ''
                        self.missing.add('缺少模块 ' + root + detail)
                    elif not isinstance(self.ctx.get(root), list) or self.ctx[root]:
                        self.missing.add('缺少字段或有效值 ' + full_path)
            else:
                self.context.has_value = True
            if isinstance(value, (list, dict)):
                self.paths[id(value)] = full_path
                if isinstance(value, list):
                    for row in value:
                        if isinstance(row, dict):
                            self.paths[id(row)] = full_path
        return default if value is None else value

    def filter_list(self, data_list, field_path, match_value, operator='=='):
        selected = self._filter(data_list, field_path, match_value, operator)
        path = self._path(data_list, field_path)
        if self.paired_names and path in ('用药信息.药品通用名', '用药信息.药品名称') and data_list and not selected:
            # Require usable evidence on every row; do not promote a display
            # name into a generic name or clear missing fields for other rules.
            def has_name(row):
                return isinstance(row, dict) and any(
                    isinstance(value, str) and value not in ('无', '0')
                    for value in (rule_value(row.get('药品通用名')), rule_value(row.get('药品名称'))))
            if all(has_name(row) for row in data_list):
                return selected
            if not _empty(self._get(data_list, field_path)):
                self.missing.add('缺少可核实的药品通用名和药品名称（部分用药记录）')
        if path and data_list and not selected and _empty(self._get(data_list, field_path)):
            self.missing.add('缺少字段或有效值 ' + path)
        return selected

    def failure(self, error, code):
        if isinstance(error, RuleExecutionError):
            return str(error)
        if isinstance(error, SyntaxError):
            return f'执行代码第 {error.lineno} 行语法错误。'
        if isinstance(error, NameError) and error.name:
            return f'缺少函数或变量 {error.name}。'
        if isinstance(error, KeyError) and error.args:
            key = error.args[0]
            if isinstance(key, str) and key in code and re.fullmatch(r'[\w. -]{1,100}', key):
                self.missing.add('缺少字段 ' + key)
        if self.missing:
            return '；'.join(sorted(self.missing)) + '。'
        return f'执行失败，请核对规则代码与病历字段（{type(error).__name__}）。'
