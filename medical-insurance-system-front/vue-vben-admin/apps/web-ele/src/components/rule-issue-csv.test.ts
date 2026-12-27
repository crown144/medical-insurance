import { describe, expect, it } from 'vitest';

import { issueCsv } from './rule-issue-csv';
import { readRuleIssues } from './read-rule-issues';

describe('未完成规则明细下载', () => {
  it('导出实际报错行、函数、错误和版本，同时支持旧任务和中文报告', async () => {
    const diagnostic = {
      line: 52, column: 9, function: 'execute_rule', snippet: '  =f("a", "b")',
      error_type: 'SyntaxError', message: 'invalid syntax', version: 'abc123',
      source: '任务反馈', basis: '执行时记录',
    };
    const row = { 规则编号: 'R1', 未完成原因: '语法错误', 住院号: ['A'] };
    const rows = readRuleIssues([{ ...row, 代码定位: diagnostic }, row])!;
    const lines = (await issueCsv('55', '测试', rows).text()).trimEnd().split('\r\n');
    expect(lines[0]).toContain('出错行号,出错列号,出错代码');
    expect(lines[1]).toContain(`"SyntaxError","invalid syntax","任务反馈","execute_rule","52","9","'  =f(""a"", ""b"")","abc123","执行时记录"`);
    expect(lines[2]).toContain('未记录代码位置');
  });
  it('每个住院号一行，保留前导零和引号，并避免公式执行', async () => {
    const csv = issueCsv('46', '示例任务', [
      {
        hospitalization_ids: ['00123', 'A02'],
        name: '=1+2',
        reason: '缺少字段 "名称", 请核对',
        rule_id: 'R1',
        type: '重复收费',
      },
    ]);
    const lines = (await csv.text()).trimEnd().split('\r\n');
    expect(lines).toHaveLength(3);
    expect(lines[1]).toContain(
      `"00123","R1","'=1+2","重复收费","缺少字段 ""名称"", 请核对"`,
    );
    expect(lines[2]).toContain('"A02"');
  });
});
