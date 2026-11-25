import { chromium } from 'playwright';
import { resolve } from 'node:path';

const browser = await chromium.launch({ executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
const errors = [];
let activeRun = 'case';
const task = (id, name) => ({ id, name, status: 'completed', hospitalization_ids: ['ZY00002314'], selectedSchemas: ['超限定用药'] });
const finding = {
  id: 901, hospitalization_id: 'ZY00002314', reason: 'Required diagnosis was not found in the checked records.', review_status: 'violation',
  rule: { drug_name: 'Entecavir Oral Solution', type: '超限定用药', description: 'Limited to patients with chronic hepatitis B.' },
  current_rule_conditions: { A01: 'The patient has a diagnosis of chronic hepatitis B.', A02: 'The medication is Entecavir Oral Solution.' },
  current_rule_logic_tree: { and: ['A01', 'A02'] }, highlights: [],
  audit_evidence: { failed_atomic_ids: ['A01'], insufficient_atomic_ids: [], atomic_results: {
    A01: { status: 'unsatisfied', normalized_constraint: 'The patient has a diagnosis of chronic hepatitis B.', checked_records: [{ source_path: '诊断[0].诊断名称', text: 'Hypertension' }], evidence: [] },
    A02: { status: 'satisfied', normalized_constraint: 'The medication is Entecavir Oral Solution.', evidence: [{ source_path: '用药信息[0].药品名称', text: 'Entecavir Oral Solution' }] },
  } },
};
const alignment = { batch_id: 7, task_id: 72, summary: { total: 3, matched: 1, disagreement: 1, notEvaluated: 1 }, items: [
  { hospitalizationNo: 'ZY00002314', feijianIssue: 'Medication coverage restriction', matchStatus: 'matched', comparisonStatus: 'matched', systemResultId: 901, comparisonReason: 'Historical and RuleFlow findings align.' },
  { hospitalizationNo: 'ZY00002315', feijianIssue: 'Diagnosis requirement', matchStatus: 'disagreement', comparisonStatus: 'disagreement', feijianRecordId: 2, comparisonReason: 'The historical finding differs from the RuleFlow output.' },
  { hospitalizationNo: 'ZY00002316', feijianIssue: 'Frequency limit', matchStatus: 'not_evaluated', comparisonStatus: 'not_evaluated', comparisonReason: 'Required case data is unavailable.' },
] };
await page.route('**/api/**', async (route) => {
  const url = new URL(route.request().url());
  const path = url.pathname;
  const method = route.request().method();
  let body;
  if (path === '/api/cases/') body = [{ hospitalization_id: 'ZY00002314', patient_name: 'Demo Patient' }, { hospitalization_id: 'ZY00002315', patient_name: 'Demo Patient B' }];
  else if (path === '/api/rules/') body = { results: [{ id: 131, drug_name: 'Entecavir Oral Solution', type: '超限定用药', description: 'Limited to patients with chronic hepatitis B.' }, { id: 132, drug_name: 'Outpatient Imaging', type: '超频次收费', description: 'One exam per month.' }] };
  else if (path === '/api/tasks/' && method === 'POST') body = task(71, 'Demo audit');
  else if (path === '/api/tasks/71/execute/') body = { status: 'pending' };
  else if (path === '/api/tasks/71/') body = task(71, 'Demo audit');
  else if (path === '/api/tasks/72/') body = task(72, 'Historical Inspection Replay');
  else if (path === '/api/results/') body = { count: 1, next: null, results: [finding] };
  else if (path === '/api/cases/patient-case/') body = { 诊断: [{ 诊断名称: 'Hypertension' }], 用药信息: [{ 药品名称: 'Entecavir Oral Solution' }], 入院记录: { 主诉: 'Follow-up visit for chronic liver disease.' } };
  else if (path === '/api/feijian/upload/') body = { batch: { id: 7 }, analysis: { columns: ['Hospitalization ID', 'Issue Description'], mappings: [{ field_key: 'hospitalization_no', field_label: 'Hospitalization ID', column_name: 'Hospitalization ID', method: 'exact', confidence: 1 }, { field_key: 'issue_description', field_label: 'Issue Description', column_name: 'Issue Description', method: 'exact', confidence: .97 }] } };
  else if (path === '/api/feijian/confirm-import/') body = { batch: { id: 7, success_count: 3 }, summary: { total: 3, success: 3, error: 0 } };
  else if (path === '/api/feijian/import-batches/7/replay-readiness/') body = { summary: { historicalRecords: 3, ready: 2, unavailable: 1 }, items: [{ hospitalizationNo: 'ZY00002316', status: 'case_unavailable', reason: 'Case record unavailable' }] };
  else if (path === '/api/feijian/import-batches/7/build-audit-task/') { activeRun = 'replay'; body = { task: task(72, 'Historical Inspection Replay'), batch: { id: 7 }, hospitalization_count: 2, queued: true }; }
  else if (path === '/api/feijian/import-batches/7/align-results/') body = alignment;
  if (body === undefined) return route.continue();
  await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
});
page.on('pageerror', (error) => errors.push(error.message));
await page.goto('http://127.0.0.1:5780/task/manage/execution', { waitUntil: 'domcontentloaded' });
console.log('INITIAL', page.url(), (await page.locator('body').innerText()).slice(0, 400), errors);
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-execution-initial-debug.png'), fullPage: true });
await page.getByRole('heading', { name: 'Task Execution' }).waitFor();
await page.getByText('Entecavir Oral Solution').waitFor();
await page.waitForTimeout(1200);
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-execution-case-render.png'), fullPage: true });
await page.getByRole('button', { name: 'Run Audit' }).click();
await page.getByRole('heading', { name: 'Audit Results' }).waitFor();
await page.getByRole('button', { name: 'View Details' }).waitFor();
await page.waitForTimeout(400);
console.log('PROGRESS', await page.locator('.run-status .el-progress-bar__outer').evaluate((el) => ({ width: el.getBoundingClientRect().width, height: el.getBoundingClientRect().height, fillWidth: el.firstElementChild?.getBoundingClientRect().width })));
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-execution-results-render.png'), fullPage: true });
await page.getByRole('button', { name: 'View Details' }).click();
await page.getByRole('heading', { name: 'Entecavir Oral Solution' }).waitFor();
await page.locator('.results-section').screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-execution-evidence-render.png') });
await page.getByRole('tab', { name: 'Historical Inspection Replay' }).click();
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-execution-replay-render.png'), fullPage: true });
await page.locator('.replay-uploader input[type="file"]').setInputFiles({ name: 'Historical_Audit_Results.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from('visual-fixture') });
await page.getByRole('button', { name: 'Analyze File', exact: true }).click();
await page.getByRole('heading', { name: 'Review Column Mapping' }).waitFor();
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-execution-mapping-render.png'), fullPage: true });
await page.getByRole('button', { name: 'Confirm Import' }).click();
await page.getByRole('button', { name: 'Run Inspection Replay' }).click();
await page.getByRole('heading', { name: 'Historical Comparison Summary' }).waitFor();
const comparisonStatuses = await page.locator('.alignment-summary .el-tag').allTextContents();
await page.locator('.alignment-summary').screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-execution-comparison-render.png') });
await page.getByRole('button', { name: 'View medical record' }).click();
await page.getByRole('dialog', { name: 'Original Medical Record' }).waitFor();
await page.getByRole('dialog', { name: 'Original Medical Record' }).screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-execution-medical-record-render.png') });
await page.getByRole('button', { name: 'Request manual review' }).click();
await page.getByRole('dialog', { name: 'Request Manual Review' }).waitFor();
await page.getByRole('dialog', { name: 'Request Manual Review' }).screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-execution-review-render.png') });
await page.goto('http://127.0.0.1:5780/result/audit-view?taskId=71&hospitalizationId=ZY00002314', { waitUntil: 'domcontentloaded' });
await page.getByRole('heading', { name: 'Audit Result Detail' }).waitFor();
await page.locator('.finding-header h2').waitFor();
await page.waitForTimeout(1200);
await page.getByRole('heading', { name: 'Audit Result Detail' }).scrollIntoViewIfNeeded();
await page.locator('.page-wrap').screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-execution-standalone-detail-render.png') });
await page.setViewportSize({ width: 900, height: 900 });
const detailColumns = await page.locator('.grid-layout').evaluate((el) => getComputedStyle(el).gridTemplateColumns);
console.log(JSON.stringify({ url: page.url(), activeRun, comparisonStatuses, detailColumnsAt900px: detailColumns, errors, note: 'Browser-only API fixture; backend service unavailable.' }, null, 2));
await browser.close();
