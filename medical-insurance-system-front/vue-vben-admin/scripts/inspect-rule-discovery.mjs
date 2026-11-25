import { chromium } from 'playwright';
import { resolve } from 'node:path';

const browser = await chromium.launch({
  executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  headless: true,
});
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
const errors = [];
const task = {
  id: 42, task_name: 'Policy Example · November extraction', status: 'success', status_label: 'Success',
  stage: 'completed', progress: 100, file_name: 'Policy_Example.pdf', file_size: 2457600,
  file_type: 'pdf', params: {}, table_count: 12, rule_count: 24, imported_count: 8,
  error_detail: '', celery_task_id: '', created_at: '2026-11-18T09:30:00Z',
  updated_at: '2026-11-18T09:35:00Z', started_at: '2026-11-18T09:30:00Z', finished_at: '2026-11-18T09:35:00Z',
};
const rows = [
  { id: 1, seq: 1, rule_type: 'DRUG_RESTRICTION', constrained_object: 'Entecavir Oral Solution',
    constraint_value: 'Limited to adult patients with chronic hepatitis B or nucleoside-naive pediatric patients aged 2 to under 18 years with chronic HBV infection and compensated liver disease.',
    source: { file_name: 'Policy_Example.pdf', page: 8, row: 14 }, evidence: { policy_text: 'Limited to patients with chronic hepatitis B.' }, is_selected: false, is_imported: true },
  { id: 2, seq: 2, rule_type: 'FREQUENCY_LIMIT', constrained_object: 'Outpatient diagnostic imaging',
    constraint_value: 'Coverage is limited to one examination per patient per calendar month.',
    source: { file_name: 'Policy_Example.pdf', page: 13, row: 6 }, evidence: {}, is_selected: false, is_imported: false },
  { id: 3, seq: 3, rule_type: 'DUPLICATE_CHARGE', constrained_object: 'Blood gas analysis',
    constraint_value: 'Do not charge together with serum bicarbonate testing for the same encounter.',
    source: { file_name: 'Policy_Example.pdf', page: 17, row: 11 }, evidence: {}, is_selected: false, is_imported: false },
];
await page.route('**/api/rule-import/tasks/**', async (route) => {
  const url = new URL(route.request().url());
  let body;
  if (/\/tasks\/42\/rules\/$/.test(url.pathname)) body = { count: rows.length, next: null, previous: null, results: rows };
  else if (/\/tasks\/42\/$/.test(url.pathname)) body = task;
  else body = { count: 1, next: null, previous: null, results: [task] };
  await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
});
page.on('pageerror', (error) => errors.push(error.message));
await page.goto('http://127.0.0.1:5777/rule/import/batch-convert', { waitUntil: 'domcontentloaded' });
await page.locator('h1').waitFor({ timeout: 15000 });
await page.locator('.el-loading-mask').waitFor({ state: 'hidden', timeout: 15000 });
await page.waitForTimeout(1200);
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-discovery-upload-render.png'), fullPage: true });
await page.locator('input[type="file"]').setInputFiles({ name: 'Policy_Example.xlsx', mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from('visual-preview') });
await page.getByText('Spreadsheet preview is not available.').waitFor();
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-discovery-file-preview-render.png'), fullPage: true });
await page.getByRole('button', { name: 'Reset', exact: true }).click();
await page.getByRole('tab', { name: 'Conversion History' }).click();
await page.getByText(task.task_name).waitFor();
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-discovery-history-render.png'), fullPage: true });
await page.getByRole('button', { name: 'View', exact: true }).click();
await page.getByText('Entecavir Oral Solution').waitFor();
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-discovery-results-render.png'), fullPage: true });
await page.locator('.extracted-rules-table').getByRole('button', { name: 'View' }).first().click();
await page.getByRole('dialog', { name: 'Policy Record' }).waitFor();
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-discovery-trace-render.png'), fullPage: true });
console.log(JSON.stringify({ heading: await page.locator('h1').innerText(), rules: await page.locator('.extracted-rules-table .el-table__row').count(), taskName: await page.locator('.status-name').innerText(), errors, note: 'Browser-only API fixture; backend service unavailable.' }, null, 2));
await browser.close();
