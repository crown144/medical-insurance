import type { RuleIssue } from './rule-issue-csv';

// Both the task detail and its JSON report group failed checks by rule and cause.
export function readRuleIssues(raw: unknown): RuleIssue[] | null {
  if (typeof raw === 'string') {
    try {
      raw = JSON.parse(raw);
    } catch {
      return null;
    }
  }
  if (!Array.isArray(raw)) return null;
  const rows: RuleIssue[] = [];
  for (const entry of raw) {
    const ids = entry?.hospitalization_ids ?? entry?.住院号;
    const reason = entry?.reason ?? entry?.未完成原因;
    const code = entry?.rule_id ?? entry?.规则编号;
    if (!Array.isArray(ids) || !ids.length || !reason || code == null)
      return null;
    rows.push({
      diagnostic: entry.diagnostic ?? entry.代码定位,
      hospitalization_ids: ids.map(String),
      rule_id: String(code),
      name: String(entry.name ?? entry.规则名称 ?? ''),
      type: String(entry.type ?? entry.规则类型 ?? ''),
      reason: String(reason),
    });
  }
  return rows;
}
