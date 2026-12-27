export interface RuleDiagnostic {
  error_type: string;
  message: string;
  source: string;
  version?: string;
  function?: string;
  line?: number | null;
  column?: number | null;
  snippet?: string;
  basis: string;
}

export interface RuleIssue {
  diagnostic?: RuleDiagnostic;
  rule_id: string;
  name: string;
  type: string;
  reason: string;
  hospitalization_ids: string[];
}

function csvCell(value: string) {
  const text = String(value ?? '');
  // Keep user-entered rule text from being evaluated as a spreadsheet formula.
  const safe = /^\s*[=+@\-＝＋＠－]/u.test(text) ? "'" + text : text;
  return '"' + safe.replaceAll('"', '""') + '"';
}

export function issueCsv(taskId: string, taskName: string, rows: RuleIssue[]) {
  const parts = [
    '\uFEFF任务编号,任务名称,住院号,规则编号,规则名称,规则类型,报错原因,错误类型,具体错误,代码来源,函数名,出错行号,出错列号,出错代码,代码版本,定位依据\r\n',
  ];
  const task = [taskId, taskName].map(csvCell).join(',');
  let batch = '';
  for (const row of rows) {
    const d = row.diagnostic;
    const detail = [
      row.rule_id,
      row.name,
      row.type,
      row.reason,
      d?.error_type ?? '',
      d?.message ?? row.reason,
      d?.source ?? '',
      d?.function ?? '',
      String(d?.line ?? ''),
      String(d?.column ?? ''),
      d?.snippet ?? '',
      d?.version ?? '',
      d?.basis ?? '未记录代码位置',
    ]
      .map(csvCell)
      .join(',');
    for (const id of row.hospitalization_ids) {
      batch += task + ',' + csvCell(id) + ',' + detail + '\r\n';
      if (batch.length >= 256 * 1024) {
        parts.push(batch);
        batch = '';
      }
    }
  }
  parts.push(batch);
  return new Blob(parts, { type: 'text/csv;charset=utf-8' });
}
