import {expect, test} from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

test('sanitized local capture separates lanes and exposes confidence', async ({page}) => {
  const requests: string[] = [];
  page.on('request', request => requests.push(request.url()));
  // The browser harness supplies a fixed token only for this disposable mock.
  const root = await page.request.get('/');
  expect(root.status()).toBe(404);
  const token = process.env.CLOUDPILOT_EXPLORER_TEST_TOKEN;
  expect(token, 'test token must be supplied by the local browser harness').toBeTruthy();
  await page.goto(`/view/${token}`);
  await expect(page.getByRole('heading', {name: 'Agent trace explorer'})).toBeVisible();
  await expect(page.getByRole('heading', {name: 'Local API & SDK'})).toBeVisible();
  await expect(page.getByRole('heading', {name: 'Inbound MCP'})).toBeVisible();
  await expect(page.getByText('Best-effort run window').first()).toBeVisible();
  await expect(page.getByText('Hosted visibility gap')).toBeVisible();
  await expect(page.getByText('Tool: get incident')).toBeVisible();
  await expect(page.getByText('0.0123')).toBeVisible();
  await expect(page.getByText('proposal approved')).toBeVisible();
  await expect(page.getByText('executed', {exact: true}).first()).toBeVisible();
  await expect(page.locator('body')).not.toContainText('mock-api-key');
  expect(requests.every(url => url.startsWith('http://127.0.0.1:4186/'))).toBe(true);
  expect((await page.request.get('/api/agent-runs')).status()).toBe(404);
  expect((await page.request.get(`/view/${token}`, {headers: {Host: 'attacker.test'}})).status()).toBe(403);
  const accessibility = await new AxeBuilder({page}).analyze();
  expect(accessibility.violations.map(v => ({id: v.id, count: v.nodes.length,
    examples: v.nodes.slice(0, 5).map(n => ({target: n.target, summary: n.failureSummary}))}))).toEqual([]);
});

test('responsive trace and safe filtering', async ({page}) => {
  const token = process.env.CLOUDPILOT_EXPLORER_TEST_TOKEN;
  expect(token).toBeTruthy();
  await page.setViewportSize({width: 390, height: 844});
  await page.goto(`/view/${token}`);
  await page.getByRole('textbox', {name: 'Filter safe span names'}).fill('assess');
  await expect(page.getByText('Policy · supported').first()).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
