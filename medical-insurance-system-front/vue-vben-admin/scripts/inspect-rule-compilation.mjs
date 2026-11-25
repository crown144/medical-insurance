import { chromium } from 'playwright';
import { resolve } from 'node:path';

const browser = await chromium.launch({
  executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  headless: true,
});
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
const errors = [];
const previewResult = {
  irr: { rule_category: 'Restricted Medication Use', constraint_object: 'Entecavir Oral Solution',
    constraint_condition: 'Limited to adult patients with chronic hepatitis B or nucleoside-naive pediatric patients aged 2 to under 18 years with chronic HBV infection and compensated liver disease.' },
  atomic_constraints: [
    { id: 'A01', normalized_constraint: 'The patient is an adult with chronic hepatitis B.', source_span: 'chronic hepatitis B' },
    { id: 'A02', normalized_constraint: 'The patient is 2 to under 18 years old and has compensated chronic HBV infection.', source_span: '2 to under 18 years' },
  ],
  execution_bindings: [
    { atomic_constraint_id: 'A01', data_source: 'Diagnosis Records', field: 'Diagnosis Name', audit_function: 'match_diagnosis', evidence_sources: [{ path: '诊断.诊断名称', data_source: '诊断', field: '诊断名称' }] },
    { atomic_constraint_id: 'A02', data_source: 'Admission Record', field: 'Age', audit_function: 'check_age_range', evidence_sources: [{ path: '入院记录.年龄', data_source: '入院记录', field: '年龄' }] },
  ],
  applicability_binding: { data_source: 'Medication Records', field: 'Medication Name', audit_function: 'match_medication', evidence_sources: [{ path: '用药信息.药品名', data_source: '用药信息', field: '药品名' }] },
  constraint_bindings: [],
  generated_code: 'def audit(record):\n    return match_diagnosis(record) and check_age_range(record)',
  readable_python: 'def audit(record):\n    # Check the policy conditions\n    adult_with_hbv = match_diagnosis(record, "chronic hepatitis B")\n    pediatric_hbv = check_age_range(record, min_age=2, max_age=18)\n    return adult_with_hbv or pediatric_hbv',
  logical_expression: 'A01 OR A02',
  compiled_plan: { logic: { or: ['A01', 'A02'] }, applicability: {}, constraints: [] },
};
// Browser-only fixture copied from rules/migrations/0006_add_entecavir_compile_example.py.
// The local Django service is unavailable; this checks real seeded rule text in the UI.
await page.route('**/api/rules/?**', async (route) => {
  await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
    results: [{
      id: 131, rule_id: 'rule_131', drug_name: '恩替卡韦口服溶液', type: '超限定用药',
      description: '限慢性乙型肝炎成人患者或2岁至<18岁慢性HBV感染代偿性肝病的核苷初治儿童患者。',
      enabled: true, rule_code: '',
    }],
  }) });
});
await page.route('**/api/rules/agenta/generate/start/', async (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ result: { task_id: 'visual-smoke' } }) }));
await page.route('**/api/rules/agenta/generate/status/visual-smoke/', async (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ result: { status: 'success', data: previewResult } }) }));
page.on('pageerror', (error) => errors.push(error.message));
page.on('response', (response) => {
  if (response.status() >= 400 && response.url().includes('/api/')) errors.push(`${response.status()} ${response.url()}`);
});
await page.goto('http://127.0.0.1:5777/rule/import/compile', { waitUntil: 'domcontentloaded' });
await page.locator('h1').waitFor({ timeout: 15000 });
await page.locator('.rule-item').first().waitFor({ timeout: 15000 });
console.log(JSON.stringify({
  url: page.url(),
  title: await page.title(),
  heading: await page.locator('h1').allTextContents(),
  ruleItems: await page.locator('.rule-item').count(),
  selectedRules: await page.locator('.rule-item.active').count(),
  irrCards: await page.locator('.irr-summary').count(),
  errors,
}, null, 2));
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-compilation-initial-render.png'), fullPage: true });
await page.getByText('Entecavir Oral Solution', { exact: true }).first().click();
console.log(JSON.stringify({
  selectedRules: await page.locator('.rule-item.active').count(),
  irrCards: await page.locator('.irr-summary').count(),
  bindingTablesBeforeCompile: await page.locator('.binding-table').count(),
  compileEnabled: await page.getByRole('button', { name: 'Compile Rule' }).isEnabled(),
  ruleTextVisible: await page.getByText('Limited to adult patients with chronic hepatitis B', { exact: false }).count(),
}, null, 2));
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-compilation-entecavir-irr.png'), fullPage: true });
await page.getByRole('button', { name: 'Compile Rule' }).click();
await page.locator('.binding-table').waitFor({ timeout: 10000 });
console.log(JSON.stringify({
  bindingRows: await page.locator('.binding-table .el-table__row').count(),
  decisionLogic: await page.locator('.decision-logic').innerText(),
  previewVisible: await page.locator('.code-box').count(),
  note: 'Compiled output in this smoke test is synthesized for visual validation; Django was unavailable.',
}, null, 2));
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-compilation-compiled-layout-smoke.png'), fullPage: true });
await page.getByText('Batch Compilation', { exact: true }).first().click();
await page.getByText('Batch Compilation Workspace', { exact: true }).waitFor();
console.log(JSON.stringify({
  batchWorkspaceVisible: await page.getByText('Batch Compilation Workspace', { exact: true }).count(),
  batchActionLabels: await page.locator('.toolbar button').allTextContents(),
  batchSelectionCount: await page.locator('.batch-selection').innerText(),
}, null, 2));
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-compilation-batch-layout-smoke.png'), fullPage: true });
await browser.close();
