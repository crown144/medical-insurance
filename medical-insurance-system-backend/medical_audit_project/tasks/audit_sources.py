"""Index failed versions once, with explicit provenance for pre-snapshot tasks."""
from dataclasses import dataclass, field

from engine.rule_locations import code_version, export_source
from .models import TaskRule


@dataclass
class Source:
    key: str
    rule_id: str
    name: str
    kind: str
    description: str
    source: str
    version: str
    basis: str
    code: str
    lines: set = field(default_factory=set)
    errors: dict = field(default_factory=dict)

    def note(self, diagnostic, reason='', *, mark=True):
        line = diagnostic.get('line')
        if mark and line:
            self.lines.add(line)
        message = diagnostic.get('message') or reason
        if message:
            label = f'第 {line} 行 ' if line else ''
            self.errors[label + message] = None
        return self.key


def index_sources(task, issues, checks):
    """Attach a short workbook-local key to each exported error, never to persisted diagnostics."""
    indexed = {}
    current = {check.rule.rule_id: check for check in checks}
    snapshots = {}
    for item in task.rule_issues or []:
        snapshot = item.get('code_snapshot')
        if snapshot:
            snapshots[item['rule_id'], snapshot['version']] = snapshot

    def add(rule_id, name, kind, description, source, version, basis, code):
        identity = (rule_id, version)
        if identity not in indexed:
            clean = export_source(code)
            if not clean.strip():
                basis += '（无可用代码）'
            elif clean != code or '# [敏感配置已隐藏]' in clean:
                basis += '（敏感配置已隐藏）'
            indexed[identity] = Source(f'C{len(indexed) + 1:04d}', rule_id, name, kind,
                                       description, source, version, basis, clean)
        return indexed[identity]

    # A historical task's selected schemes may have changed. Only use rules
    # actually linked to it, never a different task's feedback or a global guess.
    missing = {item['rule_id'] for item in issues} - current.keys()
    linked = {link.rule.rule_id: link for link in TaskRule.objects.filter(
        task=task, rule__rule_id__in=missing).select_related('rule')}
    for raw, item in zip(task.rule_issues or [], issues):
        rule_id = item['rule_id']
        diagnostic = item.get('diagnostic') or {}
        version = (raw.get('diagnostic') or {}).get('version', raw.get('snapshot_version'))
        snapshot = snapshots.get((rule_id, version))
        check = current.get(rule_id)
        link = linked.get(rule_id)
        rule = check.rule if check else link.rule if link else None
        name = item.get('name') or (rule.drug_name if rule else '')
        kind = item.get('type') or (rule.type if rule else '')
        mark = True
        if snapshot:
            basis = '执行时快照' if raw.get('diagnostic') else '任务选用代码快照（未记录执行位置）'
            src = add(rule_id, name, kind, snapshot['description'], snapshot['source'],
                      version, basis, snapshot['code'])
        elif rule:
            saved = check.saved_code if check else (link.feedback_code or rule.rule_code or '')
            feedback = getattr(rule, 'uses_feedback', False) if check else bool(link.feedback_code)
            code, source = saved, '任务反馈' if feedback else '规则库'
            if check and (not saved.strip() or (version and version == code_version(check.execution_code))):
                code, source = check.execution_code, check.source
            actual = code_version(code)
            if version and version == actual:
                basis = '当前代码与报错版本一致'
            elif version:
                basis = '历史版本已变化，仅供参考（原版本 ' + version + '）'
                mark = False
            else:
                basis = '历史任务未保存全文，当前代码仅供参考'
            src = add(rule_id, name, kind, rule.description, source, actual, basis, code)
        else:
            src = add(rule_id, name, kind, '', '', version or '', '无快照且任务已无关联规则', '')
        item['code_key'] = src.note(diagnostic, item['reason'], mark=mark)

    # Include static failures even without a recorded runtime failure. Keep the
    # original erroneous code separate from the compatible code actually used.
    for check in checks:
        rule = check.rule
        info = (rule.rule_id, rule.drug_name, rule.type, rule.description)
        if check.original_errors:
            original = add(*info, check.original_errors[0]['source'], code_version(check.saved_code),
                           '当前保存代码（兼容前）', check.saved_code)
            for d in check.original_errors:
                original.note(d)
        if check.failed or check.original_errors:
            source = add(*info, check.source, code_version(check.execution_code),
                         '当前执行代码（静态核查）', check.execution_code)
            for d in check.diagnostics:
                source.note(d)
    return indexed


def chunks(text):
    """Stay below Excel's per-cell UTF-16 length and line-break limits. Do not lose newlines."""
    start = 0
    while start < len(text):
        stop = min(len(text), start + 30000)
        part = text[start:stop]
        if len(part.encode('utf-16-le')) > 64000:
            stop = start + 15000
        lines = text[start:stop].splitlines(keepends=True)
        if len(lines) > 240:
            stop = start + sum(map(len, lines[:240]))
        if stop < len(text) and text[stop - 1:stop + 1] == '\r\n':
            stop -= 1
        yield text[start:stop]
        start = stop


def complete_sources(sources):
    for src in sources:
        parts = list(chunks(src.code)) or ['']
        errors = '；'.join(src.errors)
        positions = '、'.join(map(str, sorted(src.lines)))
        for number, part in enumerate(parts, 1):
            yield (src.key, src.rule_id, src.name, src.kind, src.version, src.source, src.basis,
                   positions, errors, src.description, number, len(parts), part)


def numbered_sources(sources):
    for src in sources:
        code = src.code.replace('\r\n', '\n').replace('\r', '\n')
        for line, text in enumerate(code.split('\n') if code else [], 1):
            for number, part in enumerate(list(chunks(text)) or [''], 1):
                yield (src.key, src.rule_id, src.version, line, '报错行' if line in src.lines else '',
                       number, part)
