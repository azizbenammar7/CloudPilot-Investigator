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

test('run filter separates verified links from uncorrelated and unrelated evidence', async ({page}) => {
  const span = (id: string, name: string, lane: string, associations: object[], attributes = {}) => ({
    name, lane, trace_id: id.repeat(32), span_id: id.repeat(16), parent_span_id: null,
    clock_domain: null, start_offset_ms: null, end_offset_ms: null, duration_ms: 2,
    status: 'OK', attributes, associations,
  });
  const projection = {
    schema_version: 1, mode: 'local_offline', reviewer_scoped: false,
    runs: [1, 2].map(id => ({id, kind: 'investigate', status: 'success', outcome: 'no_action', cost: {}})),
    spans: [
      span('a', 'cominty.chat.invoke', 'sdk', [{kind: 'verified_application_identity', run_id: 1}]),
      span('b', 'cominty.chat.stream', 'sdk', [{kind: 'verified_application_identity', run_id: 2}], {run_id: 2}),
      span('c', 'policy.assess', 'mcp', [], {run_id: 2, decision: 'supported'}),
    ],
    audit_events: [
      {id: 1, action: 'agent_run_success', run_id: 1, confidence: 'verified_application_identity'},
      {id: 2, action: 'agent_run_success', run_id: 2, confidence: 'verified_application_identity'},
      {id: 3, action: 'tool_call', run_id: null, confidence: 'uncorrelated'},
    ],
    proposals: [], summary: {span_count: 3, audit_count: 3, error_spans: 0, interrupted_runs: 0}, limits: [],
  };
  await page.route('**/view/**', async route => {
    const response = await route.fetch();
    const body = (await response.text()).replace(
      /(<script id="trace-snapshot" type="application\/json">)[^<]+(<\/script>)/,
      `$1${Buffer.from(JSON.stringify(projection)).toString('base64')}$2`,
    );
    await route.fulfill({response, body});
  });
  await page.goto(`/view/${process.env.CLOUDPILOT_EXPLORER_TEST_TOKEN}`);
  await page.getByRole('combobox', {name: 'Filter run'}).selectOption('1');
  await expect(page.locator('.investigation')).toContainText('Run #1');
  await expect(page.locator('.lane-stack')).toContainText('cominty / chat / invoke');
  await expect(page.locator('.lane-stack')).toContainText('Uncorrelated to selected run');
  await expect(page.locator('.lane-stack')).not.toContainText('cominty / chat / stream');
  await expect(page.locator('.lane-stack')).not.toContainText('Run #2');
  await expect(page.locator('.investigation')).toContainText('No linked policy span');
  await expect(page.locator('.audit-list')).toContainText('No run link');
  await expect(page.locator('.audit-list')).not.toContainText('Run #2');
});
