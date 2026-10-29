import {expect, test} from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

const incidentId = 'INC-R-A1B2C3D4';
const baseRun = {id:1, thread_id:'thread-review', message_id:'message-1', kind:'investigate', status:'success', outcome:'proposal_pending',
  summary:'Observed matching timeout failures. Recommend a simulated rollback.', trace:[{kind:'tool',name:'assess_remediation',status:'success',detail:'supported'}],
  error:null, cost:{total:'0.012',currency:null,input_tokens:1200,output_tokens:300}};

function mockSession() {
  let grants:string[] = [];
  let proposal:Record<string,unknown>|null = null;
  let runs:Record<string,unknown>[] = [];
  let release = 'v3.1.1';
  let incidentStatus = 'open';
  let audit = [{id:1,at:'2026-10-29T10:00:00Z',actor:'system',action:'incident_seeded',detail:'Fresh synthetic incident',principal:null,run_id:null}];
  let posts = 0;
  return {
    authorize(kind:string) {grants = [kind];},
    get posts() {return posts;},
    async handle(route:import('@playwright/test').Route) {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      const auth = request.headers()['x-demo-token'];
      if (auth !== 'reviewer-secret') return route.fulfill({status:403,json:{detail:'Reviewer access required'}});
      if (request.method() === 'POST') {
        posts++;
        if (path === '/api/investigations' && grants.includes('investigate')) {
          grants = []; runs = [baseRun];
          proposal = {id:'prop-review',incident_id:incidentId,target_release:'v3.1.0',reason:'Matching timeout evidence',status:'pending',created_by:'mcp-agent'};
          audit = [{id:2,at:'2026-10-29T10:01:00Z',actor:'mcp-agent',action:'proposal_created',detail:'prop-review',principal:'client=test',run_id:1},...audit];
          return route.fulfill({json:{status:'success',outcome:'proposal_pending'}});
        }
        if (path === '/api/proposals/prop-review/decision' && proposal) {
          proposal = {...proposal,status:request.postDataJSON().approve ? 'approved' : 'rejected'};
          audit = [{id:3,at:'2026-10-29T10:02:00Z',actor:'human-reviewer',action:'proposal_approved',detail:'prop-review',principal:'reviewer-1',run_id:null},...audit];
          return route.fulfill({json:{id:'prop-review',status:proposal.status}});
        }
        if (path === '/api/investigations/thread-review/continue' && grants.includes('continue')) {
          grants = []; release = 'v3.1.0'; incidentStatus = 'resolved';
          proposal = {...proposal,status:'executed'};
          runs = [...runs,{...baseRun,id:2,message_id:'message-2',kind:'continue',outcome:'rollback_executed',summary:'Simulated service recovered.',trace:[{kind:'tool',name:'execute_approved_rollback',status:'success',detail:'executed'},{kind:'tool',name:'verify_service_health',status:'success',detail:'healthy'}]}];
          audit = [{id:4,at:'2026-10-29T10:03:00Z',actor:'mcp-agent',action:'rollback_executed',detail:'prop-review -> v3.1.0',principal:'client=test',run_id:2},...audit];
          return route.fulfill({json:{status:'success',outcome:'rollback_executed'}});
        }
        return route.fulfill({status:409,json:{detail:'No one-use authorization'}});
      }
      if (path === '/api/reviewer-session') return route.fulfill({json:{id:'review-session',incident_id:incidentId,target_release:'v3.1.0',expires_at:'2026-10-29T18:00:00Z',grants,agent_configured:true}});
      if (path === '/api/dashboard') return route.fulfill({json:{incident:{id:incidentId,title:'Synthetic checkout timeouts after a release',status:incidentStatus,started_at:'2026-10-29T09:00:00Z',detected_at:'2026-10-29T09:05:00Z'},service:{id:'checkout-api',name:'Checkout API',release,status:release === 'v3.1.0' ? 'healthy' : 'degraded',error_rate:release === 'v3.1.0' ? 0.4 : 31,p95_ms:release === 'v3.1.0' ? 950 : 3900},metrics:{error_rate_pct:release === 'v3.1.0' ? 0.4 : 31,p95_latency_ms:release === 'v3.1.0' ? 950 : 3900,baseline_error_rate_pct:0.4,baseline_p95_latency_ms:950},logs:[{id:1,severity:'warning',message:'Issuer request timed out after 120 ms',at:'2026-10-29T09:02:00Z'}],deployments:[{id:'dep-311',version:'v3.1.1',deployed_at:'2026-10-29T08:59:00Z',change_description:'Reduce timeout to 120 ms',is_stable:0},{id:'dep-310',version:'v3.1.0',deployed_at:'2026-10-27T10:00:00Z',change_description:'Timeout 2500 ms',is_stable:1}],proposals:proposal ? [proposal] : [],audit,latest_run:runs.at(-1) || null}});
      if (path === '/api/remediation-assessment') return route.fulfill({json:{status:incidentStatus === 'open' ? 'supported' : 'insufficient_evidence',reason:'Matching timeout records support a proposal',observations:[],hypotheses:[],evidence_refs:[`incidents:${incidentId}`,'logs:1'],missing_evidence:[]}});
      if (path === '/api/agent-runs') return route.fulfill({json:{runs}});
      if (path === '/api/audit') return route.fulfill({json:{events:audit,next_before_id:null}});
      return route.fulfill({status:404,json:{detail:'Not found'}});
    },
  };
}

test('reviewer needs a grant for each mocked Cominty message and sees the human decision and audit', async ({page}) => {
  const backend = mockSession();
  await page.route('**/api/**', route => backend.handle(route));
  page.on('dialog', dialog => dialog.accept());
  await page.goto('/');
  await expect(page.getByRole('heading',{name:'Investigate a fresh incident'})).toBeVisible();
  await page.getByLabel('Reviewer credential').fill('reviewer-secret');
  await page.getByRole('button',{name:'Open session'}).click();
  await expect(page.getByRole('heading',{name:'Synthetic checkout timeouts after a release'})).toBeVisible();
  await expect(page.getByRole('button',{name:'Start investigation'})).toBeDisabled();
  expect(backend.posts).toBe(0);
  backend.authorize('investigate');
  await page.getByRole('button',{name:'Refresh evidence'}).click();
  await page.getByRole('button',{name:'Start investigation'}).click();
  await expect(page.getByRole('heading',{name:'Rollback proposal pending'})).toBeVisible();
  await expect(page.getByRole('button',{name:'Continue same thread'})).toBeDisabled();
  await page.getByRole('button',{name:'Approve rollback'}).click();
  await expect(page.getByText('Rollback proposal prop-review: approved')).toBeVisible();
  backend.authorize('continue');
  await page.getByRole('button',{name:'Refresh evidence'}).click();
  await page.getByRole('button',{name:'Continue same thread'}).click();
  await expect(page.getByText('Rollback proposal prop-review: executed')).toBeVisible();
  await expect(page.getByRole('heading',{name:'Simulated recovery'})).toBeVisible();
  await expect(page.getByText('Simulated service recovered.')).toBeVisible();
  await expect(page.getByText('rollback executed',{exact:true}).first()).toBeVisible();
  expect(backend.posts).toBe(3);
});

test('expired session clears incident data from the reviewer view', async ({page}) => {
  const backend = mockSession();
  let expired = false;
  await page.route('**/api/**', route => expired
    ? route.fulfill({status:410,json:{detail:'Reviewer session unavailable or expired'}})
    : backend.handle(route));
  await page.goto('/');
  await page.getByLabel('Reviewer credential').fill('reviewer-secret');
  await page.getByRole('button',{name:'Open session'}).click();
  await expect(page.getByText(incidentId).first()).toBeVisible();
  expired = true;
  await page.getByRole('button',{name:'Refresh evidence'}).click();
  await expect(page.getByRole('heading',{name:'Investigate a fresh incident'})).toBeVisible();
  await expect(page.getByRole('alert')).toContainText('expired');
  await expect(page.getByText(incidentId)).toHaveCount(0);
  await expect(page.getByLabel('Reviewer credential')).toBeEmpty();
});

test('invalid credential reveals no incident and makes no paid request', async ({page}) => {
  const backend = mockSession();
  await page.route('**/api/**', route => backend.handle(route));
  await page.goto('/');
  await page.getByLabel('Reviewer credential').fill('wrong');
  await page.getByRole('button',{name:'Open session'}).click();
  await expect(page.getByRole('alert')).toContainText('Reviewer access required');
  await expect(page.getByText(incidentId)).toHaveCount(0);
  expect(backend.posts).toBe(0);
});

test('mobile reviewer view has no horizontal overflow', async ({page}) => {
  const backend = mockSession();
  await page.route('**/api/**', route => backend.handle(route));
  await page.setViewportSize({width:390,height:844});
  await page.goto('/');
  await page.getByLabel('Reviewer credential').fill('reviewer-secret');
  await page.getByRole('button',{name:'Open session'}).click();
  await expect(page.getByRole('heading',{name:'Incident evidence'})).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('authenticated reviewer screen passes WCAG checks', async ({page}) => {
  const backend = mockSession();
  await page.route('**/api/**', route => backend.handle(route));
  await page.goto('/');
  await page.getByLabel('Reviewer credential').fill('reviewer-secret');
  await page.getByRole('button',{name:'Open session'}).click();
  await expect(page.getByRole('heading',{name:'Incident evidence'})).toBeVisible();
  const result = await new AxeBuilder({page}).withTags(['wcag2a','wcag2aa','wcag21a','wcag21aa']).analyze();
  expect(result.violations).toEqual([]);
});
