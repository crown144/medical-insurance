import { chromium } from 'playwright';
import { resolve } from 'node:path';

const browser = await chromium.launch({
  executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  headless: true,
});
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const errors = [];
let deleted = false;

await page.route('**/api/rules/131/', async (route) => {
  if (route.request().method() !== 'DELETE') return route.continue();
  deleted = true;
  await route.fulfill({ status: 204, body: '' });
});
await page.route('**/api/rules/?**', async (route) => {
  await route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({
      results: deleted ? [] : [{
        id: 131,
        rule_id: 'rule_131',
        drug_name: 'Entecavir Oral Solution',
        type: 'Restricted Medication Use',
        description: 'Limited to patients with chronic hepatitis B.',
        enabled: true,
        rule_code: '',
      }],
    }),
  });
});
page.on('pageerror', (error) => errors.push(error.message));

await page.goto('http://127.0.0.1:5777/rule/import/compile', { waitUntil: 'domcontentloaded' });
await page.getByText('Entecavir Oral Solution', { exact: true }).first().click();
const saveButton = page.getByRole('button', { name: 'Save', exact: true });
const deleteButton = page.getByRole('button', { name: 'Delete', exact: true });
await deleteButton.waitFor();
const saveBeforeDelete = await saveButton.count();
const deleteButtonVisible = await deleteButton.count();
await deleteButton.click();
await page.getByRole('dialog', { name: 'Delete Rule' }).waitFor();
await page.screenshot({ path: resolve(process.cwd(), '../../docs/design/ruleflow-compilation-delete-confirmation.png'), fullPage: true });
await page.getByRole('button', { name: 'Delete Rule', exact: true }).click();
await page.getByText('No rules available').waitFor();

console.log(JSON.stringify({
  deleted,
  saveBeforeDelete,
  deleteButtonVisible,
  remainingRules: await page.locator('.rule-item').count(),
  selectedWorkspace: await page.locator('.irr-summary').count(),
  errors,
}, null, 2));
await browser.close();
