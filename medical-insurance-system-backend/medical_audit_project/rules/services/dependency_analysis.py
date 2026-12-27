"""Find rule inputs through static inspection of saved Python and legacy expressions."""

import ast
import re


class _RuleFieldReads(ast.NodeVisitor):
    def __init__(self):
        self.aliases = {}
        self.literals = {}
        self.paths = set()
        self.notes = set()
        self.has_entry = False
        self.alternatives = []

    @staticmethod
    def _argument(node, index, name):
        if index < len(node.args):
            return node.args[index]
        return next((keyword.value for keyword in node.keywords if keyword.arg == name), None)

    def _string(self, node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            return self.literals.get(node.id)
        return None

    def _read(self, roots, field):
        paths = {root + tuple(field.split('.')) for root in roots} if field else roots
        self.paths.update('.'.join(path) for path in paths if path)
        return paths

    def _origins(self, node):
        if isinstance(node, ast.Name):
            return self.aliases.get(node.id, set())
        if isinstance(node, ast.Subscript):
            roots = self._origins(node.value)
            key = self._string(node.slice)
            if roots and key is not None:
                return self._read(roots, key)
            if roots and not isinstance(node.slice, (ast.Constant, ast.Slice)):
                self.notes.add('存在动态下标，部分字段无法静态确定。')
            return roots
        if isinstance(node, ast.Call):
            return self._read_call(node)
        if isinstance(node, ast.BoolOp):
            return set().union(*(self._origins(item) for item in node.values))
        if isinstance(node, ast.IfExp):
            return self._origins(node.body) | self._origins(node.orelse)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return self._origins(node.left) | self._origins(node.right)
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            return self._comprehension(node)
        return set()

    def _read_call(self, node):
        if isinstance(node.func, ast.Attribute) and node.func.attr == 'get':
            roots = self._origins(node.func.value)
            if roots:
                field = self._string(self._argument(node, 0, 'key'))
                if field is None:
                    self.notes.add('存在动态字典键，部分字段无法静态确定。')
                else:
                    return self._read(roots, field)
            return set()
        if not isinstance(node.func, ast.Name):
            return set()
        name = node.func.id
        if name == 'get_order_frequency_evidence':
            field_node = self._argument(node, 3, 'field_path')
            field = self._string(field_node) if field_node is not None else '医嘱项目名称'
            if field is None:
                self.notes.add('医嘱频次工具使用动态匹配字段。')
                field = '医嘱项目名称'
            self._read({('医嘱',)}, field)
            if field in {'医嘱项目名称', '项目名称'}:
                self._read({('收费报告',)}, '收费项目名称')
                options = [f'医嘱.{field}', '收费报告.收费项目名称']
                if options not in self.alternatives:
                    self.alternatives.append(options)
            return set()
        if name not in {'get_val', 'filter_list'}:
            if name not in {'len', 'bool', 'list', 'tuple', 'set', 'str', 'int', 'float', 'enumerate',
                            'sum', 'min', 'max', 'calc_stats', 'list_contains', 'is_compare',
                            'llm_bool', 'submit_result', 'sorted', 'any', 'all'} and any(
                self._origins(arg) for arg in node.args
            ):
                self.notes.add('病历数据传入辅助函数，函数内部读取的字段需核对。')
            return set()
        collection = name == 'filter_list'
        roots = self._origins(self._argument(node, 0, 'data_list' if collection else 'source'))
        field = self._string(self._argument(node, 1, 'field_path' if collection else 'path'))
        if field is None or not roots:
            self.notes.add('部分取值使用动态字段或未知数据来源。')
            return roots if collection else set()
        paths = self._read(roots, field)
        if not any(paths):
            self.notes.add('存在整份病历取值，未明确指向单个字段。')
        return roots if collection else paths

    def _bind(self, target, origins, literal=None):
        if isinstance(target, ast.Name):
            self.aliases[target.id] = origins
            self.literals[target.id] = literal

    def visit_FunctionDef(self, node):
        outer_aliases, outer_literals = self.aliases.copy(), self.literals.copy()
        positional = node.args.posonlyargs + node.args.args
        for arg in positional + node.args.kwonlyargs:
            self.aliases.pop(arg.arg, None)
            self.literals.pop(arg.arg, None)
        if node.name == 'execute_rule' and positional:
            self.has_entry = True
            self.aliases[positional[0].arg] = {()}
            if len(positional) > 1:
                self.aliases[positional[1].arg] = {('收费报告',)}
        for item in node.body:
            self.visit(item)
        self.aliases, self.literals = outer_aliases, outer_literals

    def visit_Assign(self, node):
        self.visit(node.value)
        origins, literal = self._origins(node.value), self._string(node.value)
        for target in node.targets:
            self._bind(target, origins, literal)

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self.visit(node.value)
            self._bind(node.target, self._origins(node.value), self._string(node.value))

    def visit_For(self, node):
        self.visit(node.iter)
        self._bind(node.target, self._origins(node.iter))
        for item in node.body + node.orelse:
            self.visit(item)

    def visit_If(self, node):
        self.visit(node.test)
        before_aliases, before_literals = self.aliases.copy(), self.literals.copy()
        for item in node.body:
            self.visit(item)
        true_aliases, true_literals = self.aliases, self.literals
        self.aliases, self.literals = before_aliases, before_literals
        for item in node.orelse:
            self.visit(item)
        self.aliases = {key: true_aliases.get(key, set()) | self.aliases.get(key, set())
                        for key in true_aliases.keys() | self.aliases.keys()}
        self.literals = {key: value for key, value in true_literals.items()
                         if self.literals.get(key) == value}

    def _comprehension(self, node):
        outer_aliases, outer_literals = self.aliases.copy(), self.literals.copy()
        for generator in node.generators:
            self.visit(generator.iter)
            self._bind(generator.target, self._origins(generator.iter))
            for condition in generator.ifs:
                self.visit(condition)
        elements = [node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt]
        for element in elements:
            self.visit(element)
        origins = set().union(*(self._origins(element) for element in elements))
        self.aliases, self.literals = outer_aliases, outer_literals
        return origins

    def visit_ListComp(self, node):
        self._comprehension(node)

    visit_SetComp = visit_GeneratorExp = visit_DictComp = visit_ListComp

    def visit_Call(self, node):
        self._read_call(node)
        self.generic_visit(node)

    def visit_Subscript(self, node):
        if isinstance(node.ctx, ast.Load):
            self._origins(node)
        self.generic_visit(node)


def _infer_rule_paths(rule):
    description = ' '.join(str(getattr(rule, name, '') or '') for name in
                           ('description', 'drug_name', 'logic_expression'))
    category = str(getattr(rule, 'type', '') or '')
    fields = set()
    if '用药' in category or re.search(r'用药|给药|药品', description):
        fields.add('用药信息.药品通用名')
    if '收费' in category or re.search(r'收费|计费|加收|费用', description):
        fields.add('收费报告.收费项目名称')
        if '超标准' in category or re.search(r'单价|超价|价格', description):
            fields.add('收费报告.项目单价')
        if '超频次' in category or re.search(r'数量|收费.{0,8}次数|计费.{0,8}次数', description):
            fields.add('收费报告.项目数量')
        if re.search(r'同日|同一天|同时|短期|间隔', description):
            fields.add('收费报告.收费日期')
    if re.search(r'诊断|确诊|ICD|病种|适应[症证]', description, re.I):
        fields.add('诊断信息.诊断名称')
        if re.search(r'ICD|诊断编码', description, re.I):
            fields.add('诊断信息.ICD编码')
    if re.search(r'病史|症状|主诉', description):
        fields.add('入院记录.既往史' if '既往史' in description else '入院记录.现病史')
    if re.search(r'医嘱|开嘱|开立', description):
        fields.add('医嘱.医嘱项目名称')
        if re.search(r'同日|同时|间隔|短期|时间', description):
            fields.add('医嘱.医嘱下达时间')
    if re.search(r'年龄|儿童|婴幼儿|未成年|成人|老年|\d+\s*岁', description):
        fields.add('医保信息.年龄')
    if re.search(r'性别|男性|女性|男患者|女患者', description):
        fields.add('医保信息.性别')
    if re.search(r'术前|术后|手术', description):
        fields.add('手术记录.手术名称')
    if re.search(r'住院天数|住院时长|挂床', category + description):
        fields.update({'基本信息.入院日期', '基本信息.出院日期'})
    labs = []
    for key, pattern in (('AST', r'\bAST\b|谷草转氨酶|天门冬氨酸氨基转移酶'),
                         ('ALT', r'\bALT\b|谷丙转氨酶|丙氨酸氨基转移酶')):
        if re.search(pattern, description, re.I):
            labs.append(f'检验报告.@{key}结果')
    fields.update(labs)
    if not labs and re.search(r'检验结果|化验结果|实验室检查', description):
        fields.update({'检验报告.检验项目', '检验报告.检验结果'})
    alternatives = [labs] if len(labs) > 1 and '或' in description else []
    return fields, alternatives


def inspect_case_rule(rule):
    """Report field references along with the basis and limits of each inference."""
    code = (rule.rule_code or '').strip()
    reader = _RuleFieldReads()
    execution_status = 'code_present'
    if not code:
        execution_status = 'no_code'
        reader.notes.add('规则未保存执行代码。')
    else:
        try:
            tree = ast.parse(code)
            compile(tree, '<rule-export>', 'exec')
            reader.visit(tree)
        except (SyntaxError, ValueError, RecursionError):
            execution_status = 'invalid_code'
            reader.notes.add('无法解析规则执行代码。')
        else:
            if not reader.has_entry or not any(
                isinstance(node, ast.FunctionDef) and node.name == 'execute_rule' for node in tree.body
            ):
                execution_status = 'missing_entrypoint'
                reader.notes.add('未识别到 execute_rule 病历入口。')
            if not reader.paths:
                reader.notes.add('未识别到可定位的代码字段引用。')

    paths = dict.fromkeys(reader.paths, 'code')
    if rule.match_field and rule.match_value:
        paths.setdefault(f'收费报告.{rule.match_field}', 'configuration')
    if rule.logic_expression:
        legacy_roots = (
            '医保信息|患者信息|基本信息|收费报告|医嘱|用药信息|诊断信息|诊断|入院记录|出院记录|'
            '检查报告|检验报告|病理报告|手术记录|病案首页|症状|处方信息|首次病程记录'
        )
        for match in re.finditer(rf"['\"]((?:{legacy_roots})(?:\.[^'\"\n]+)*)['\"]", rule.logic_expression):
            paths.setdefault(match[1], 'legacy_expression')
    inferred, alternatives = _infer_rule_paths(rule)
    if not reader.notes:
        inferred = {path for path in inferred if path.startswith('检验报告.@')}
    for path in inferred:
        paths.setdefault(path, 'description')
    reader.alternatives.extend(group for group in alternatives if group not in reader.alternatives)

    return {
        'execution_status': execution_status,
        'dependency_paths': dict(sorted(paths.items())),
        'dependency_notes': sorted(reader.notes),
        'alternative_paths': reader.alternatives,
    }
