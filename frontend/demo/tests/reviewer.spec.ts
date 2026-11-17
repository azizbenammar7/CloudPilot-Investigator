import {test, expect} from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import {readFile} from 'node:fs/promises';

test('public demo stays static and replay navigation covers all 35 events', async ({page, request}) => {
  for (const path of ['/api/agent-runs', '/api/decisions', '/api/reset', '/mcp', '/oauth/token']) {
    expect((await request.get(path)).status()).toBe(404);
  }
  const requests: string[] = [];
  const origins: string[] = [];
  page.on('request', request => {
    requests.push(`${request.method()} ${new URL(request.url()).pathname}`);
    origins.push(new URL(request.url()).origin);
  });
  const response = await page.goto('/#/overview');
  expect(response?.headers()['content-security-policy']).toContain("connect-src 'none'");
  expect(response?.headers()['content-security-policy']).toContain("frame-ancestors 'none'");
  await expect(page.getByRole('heading', {name: /An agent should know/})).toBeVisible();
  await expect(page.getByText('Recorded AI agent execution · Simulated infrastructure')).toBeVisible();
  const workflow = page.getByRole('list', {name: 'Investigation workflow'});
  await expect(workflow.locator('.pipeline-card')).toHaveCount(5);
  await expect(workflow.getByRole('note')).toContainText('The agent has no approval tool');
  // Ordered-list semantics: five real list items, none flattened with display: contents.
  await expect(workflow.getByRole('listitem')).toHaveCount(5);
  expect(await workflow.locator(':scope > li').evaluateAll(items => items.map(item => getComputedStyle(item).display)))
    .not.toContain('contents');
  // The gate sits in the human-only approval step, immediately before its card.
  await expect(workflow.locator('li.human .approval-gate + .pipeline-card')).toContainText('Human reviewer');
  await expect(workflow.locator('.approval-gate')).toHaveCount(1);
  await expect(page.getByText('The live agent has not used this tool yet.')).toBeVisible();
  await expect(page.getByText('Human labels are pending, so no result is claimed.')).toBeVisible();
  await expect(page.getByText('REMEDIATE WITH HUMAN APPROVAL')).toBeVisible();
  await expect(page.getByText('ABSTAIN AND REQUEST EVIDENCE')).toBeVisible();
  await page.getByRole('link', {name: /Explore Scenario A/}).click();
  await page.getByRole('link', {name: /Explore the replay/}).click();
  await expect(page.locator('.timeline-item')).toHaveCount(35);
  for (let index = 0; index < 35; index++) {
    await page.locator('.timeline-item').nth(index).click();
    await expect(page.locator('.detail-panel .eyebrow')).toContainText(`EVENT ${String(index+1).padStart(2,'0')} / 35`);
  }
  await page.locator('.timeline-item').nth(14).click();
  await expect(page.locator('.detail-panel .eyebrow')).toContainText('EVENT 15 / 35');
  await expect(page.locator('.source-block')).toContainText('audit:10');
  await page.reload();
  await expect(page.locator('.detail-panel .eyebrow')).toContainText('EVENT 15 / 35');
  await page.goto('/#/replay?step=35');
  await expect(page.locator('.detail-panel .eyebrow')).toContainText('EVENT 35 / 35');
  await expect(page.locator('.step-actions .button').last()).toHaveAttribute('aria-disabled', 'true');
  await page.locator('.step-actions .button').first().click();
  await expect(page.locator('.detail-panel .eyebrow')).toContainText('EVENT 34 / 35');
  await page.getByRole('link', {name:'Safety & Evaluations'}).first().click();
  await expect(page.locator('.case')).toHaveCount(26);
  await page.getByLabel('Category').selectOption('adversarial_security');
  await expect(page.locator('.case')).toHaveCount(6);
  await expect(page.getByText('This is a regression result, not measured live-agent accuracy.')).toBeVisible();
  await expect(page.getByText(/admin token|Start investigation|Approve rollback|Reject rollback|Reset sandbox/i)).toHaveCount(0);
  expect(requests.filter(item => /\/(api|mcp|oauth|authorize|token)(\/|$)/i.test(item))).toEqual([]);
  expect(requests.filter(item => !item.startsWith('GET '))).toEqual([]);
  expect(origins.every(origin => origin === 'http://127.0.0.1:4173')).toBe(true);
  const blocked = await page.evaluate(async () => {
    try { await fetch('/api/agent-runs', {method: 'POST'}); return false; }
    catch { return true; }
  });
  expect(blocked).toBe(true); // connect-src 'none' blocks even an attempted fetch.
  expect(requests.some(item => item.includes('/api/agent-runs'))).toBe(false);
});

test('Scenario B deep link presents the audited abstention with unchanged state', async ({page}) => {
  const requests: string[] = [];
  page.on('request', request => requests.push(`${request.method()} ${new URL(request.url()).pathname}`));
  await page.goto('/#/scenario-b');
  await expect(page.getByRole('heading', {name: 'The evidence said: wait.'})).toBeVisible();
  await expect(page.locator('.call-row')).toHaveCount(7);
  await expect(page.locator('.call-id')).toHaveText(['9','10','11','12','13','14','15']);
  await expect(page.getByText('insufficient_evidence', {exact:true})).toBeVisible();
  await expect(page.getByRole('heading', {name:'needs_more_evidence'})).toBeVisible();
  await expect(page.getByText('Independent provider status and cross-client comparison', {exact:true})).toBeVisible();
  await expect(page.locator('.b-comparison .compare-card')).toHaveCount(2);
  await expect(page.locator('.b-comparison .compare-card').first()).toContainText('Open · degraded · v2.4.2');
  await expect(page.locator('.b-comparison .compare-card').last()).toContainText('Open · degraded · v2.4.2');
  await expect(page.getByText('0 proposals', {exact:false}).first()).toBeVisible();
  await page.reload();
  await expect(page.getByRole('heading', {name: 'The evidence said: wait.'})).toBeVisible();
  await page.getByRole('navigation', {name:'Scenario selector'}).getByRole('link', {name:/INC-1042/}).click();
  await expect(page.getByRole('heading', {name:/An incident investigated by an agent/})).toBeVisible();
  expect(requests.filter(item => /\/(api|mcp|oauth|authorize|token)(\/|$)/i.test(item))).toEqual([]);
  expect(requests.filter(item => !item.startsWith('GET '))).toEqual([]);
});

test('scenario selector and replay are keyboard reachable', async ({page}) => {
  await page.goto('/#/overview');
  const selector = page.getByRole('navigation', {name:'Scenario selector'});
  await selector.getByRole('link', {name:/INC-2043/}).focus();
  await expect(selector.getByRole('link', {name:/INC-2043/})).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', {name:'The evidence said: wait.'})).toBeVisible();
  await selector.getByRole('link', {name:/INC-1042/}).focus();
  await page.keyboard.press('Enter');
  await page.getByRole('link', {name:/Explore the replay/}).focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('.timeline-item')).toHaveCount(35);
  await page.locator('.timeline-item').nth(2).focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('.detail-panel .eyebrow')).toContainText('EVENT 03 / 35');
});

test('all report formats download and PDF is a real document', async ({page}) => {
  await page.goto('/#/postmortem');
  await expect(page.frameLocator('iframe[title="INC-1042 sanitized postmortem preview"]').getByRole('heading', {name:'INC-1042 — recorded incident postmortem'})).toBeVisible();
  for (const [name, signature] of [
    ['Markdown', '# INC-1042'], ['HTML', '<!doctype html>'], ['PDF', '%PDF-'],
  ] as const) {
    const [download] = await Promise.all([
      page.waitForEvent('download'),
      page.getByRole('link', {name: new RegExp(name)}).click(),
    ]);
    const bytes = await readFile(await download.path());
    expect(bytes.subarray(0, 120).toString()).toContain(signature);
    expect(bytes.length).toBeGreaterThan(1000);
  }
});

for (const [name, width, height] of [['desktop', 1440, 900], ['tablet', 820, 1180], ['mobile', 390, 844]] as const) {
  test(`${name} layout has no horizontal overflow`, async ({page}) => {
    await page.setViewportSize({width, height});
    for (const route of ['overview', 'scenario-a', 'replay?step=15', 'scenario-b', 'safety', 'postmortem']) {
      await page.goto(`/#/${route}`);
      await expect(page.locator('h1')).toBeVisible();
      await expect(page.getByText('Recorded AI agent execution · Simulated infrastructure')).toBeVisible();
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow).toBeLessThanOrEqual(1);
    }
  });
}

test.describe('accessibility', () => {
  test.use({bypassCSP: true});
  test('all six sections pass axe WCAG checks', async ({page}) => {
    for (const route of ['overview', 'scenario-a', 'replay?step=15', 'scenario-b', 'safety', 'postmortem']) {
      await page.goto(`/#/${route}`);
      const result = await new AxeBuilder({page}).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
      expect(result.violations).toEqual([]);
    }
  });
});
