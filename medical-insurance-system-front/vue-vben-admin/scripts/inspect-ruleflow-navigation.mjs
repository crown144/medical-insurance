import { chromium } from 'playwright';
import { resolve } from 'node:path';

const browser = await chromium.launch({
  executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  headless: true,
});
const page = await browser.newPage({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: 1,
});
const errors = [];

await page.route('**/api/rules/?**', async (route) => {
  await route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ results: [] }),
  });
});
page.on('pageerror', (error) => errors.push(error.message));

await page.goto('http://127.0.0.1:5779/rule/import/compile', {
  waitUntil: 'domcontentloaded',
});
await page.locator('h1').waitFor({ timeout: 20_000 });
await page.locator('.ruleflow-brand__name').waitFor();

const menuItems = page.locator('aside .vben-menu-item');
const activeItem = page.locator('aside .vben-menu-item.is-active');
const iconMarkup = await page
  .locator('aside .vben-menu-item .vben-menu__icon')
  .evaluateAll((icons) => icons.map((icon) => icon.innerHTML));

console.log(
  JSON.stringify(
    {
      url: page.url(),
      brandVisible: await page.locator('.ruleflow-brand__name').count(),
      descriptorVisible: await page
        .getByText('Policy Compilation & Audit', { exact: true })
        .count(),
      contextVisible: await page
        .getByText('AI Healthcare Research Workspace', { exact: true })
        .count(),
      menuItems: await menuItems.allTextContents(),
      activeItems: await activeItem.allTextContents(),
      distinctIconMarkup: new Set(iconMarkup).size,
      errors,
    },
    null,
    2,
  ),
);

await page.screenshot({
  path: resolve(process.cwd(), '../../docs/design/ruleflow-navigation.png'),
  fullPage: true,
});

await page
  .getByRole('menuitem')
  .filter({ hasText: 'Rule Discovery' })
  .click();
await page.waitForURL('**/rule/import/batch-convert');
await page.getByRole('heading', { name: 'Rule Discovery' }).waitFor();
const discoveryActive = await page
  .locator('aside .vben-menu-item.is-active')
  .allTextContents();

await page
  .getByRole('menuitem')
  .filter({ hasText: 'Task Execution' })
  .click();
await page.waitForURL('**/task/manage/execution');
await page.getByRole('heading', { name: 'Task Execution' }).waitFor();
const executionActive = await page
  .locator('aside .vben-menu-item.is-active')
  .allTextContents();
console.log(JSON.stringify({ discoveryActive, executionActive }, null, 2));

const sidebarButtons = page.locator('aside button');
if (await sidebarButtons.count()) {
  await sidebarButtons.last().click();
  await page.waitForTimeout(250);
  console.log(
    JSON.stringify(
      {
        collapsedSidebarWidth: await page.locator('aside').evaluate((aside) =>
          Math.round(aside.getBoundingClientRect().width),
        ),
        collapsedBrandText: await page.locator('.ruleflow-brand').count(),
        collapsedMenuItems: await page.locator('aside .vben-menu-item').count(),
      },
      null,
      2,
    ),
  );
  await page.screenshot({
    path: resolve(
      process.cwd(),
      '../../docs/design/ruleflow-navigation-collapsed.png',
    ),
    fullPage: true,
  });
}
await browser.close();
