// @vitest-environment jsdom
import {afterEach, describe, expect, it, vi} from 'vitest';
import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';
import App from './App';

afterEach(() => {cleanup(); vi.unstubAllGlobals();});

const reply = (body:unknown,status = 200) => ({ok:status < 400,status,json:async () => body}) as Response;
const run = (id:number, status = 'success', outcome = 'incomplete', trace:unknown[] = []) => ({
  id,thread_id:'thread-abc',message_id:`message-${id}`,kind:id === 1 ? 'investigate' : 'continue',
  status,outcome,summary:'Agent report requires evidence review.',trace,error:null,cost:null,questions:[],
  created_at:`2026-10-23T10:0${id}:00+00:00`,
});
function publicRun<T extends {error:string|null}>(value:T) {
  return {...value,summary:'',trace:[],questions:[],error:null,cost:null};
}
const proposal = () => ({id:'prop-1',incident_id:'INC-1042',target_release:'v2.4.0',reason:'Timeout regression after release',status:'pending',created_at:'2026-10-23T10:01:10+00:00',updated_at:'2026-10-23T10:01:10+00:00',created_by:'mcp-agent'});
const dashboard = (latest:unknown = null, proposals:ReturnType<typeof proposal>[] = []) => ({
  incident:{id:'INC-1042',title:'Checkout failures after release',status:'open',started_at:'2026-10-23T09:00:00Z',detected_at:'2026-10-23T09:05:00Z'},
  service:{id:'checkout-api',name:'Checkout API',release:'v2.4.1',status:'degraded',error_rate:38,p95_ms:4800},
  metrics:{error_rate_pct:38,p95_latency_ms:4800,baseline_error_rate_pct:0.3,baseline_p95_latency_ms:720},
  proposals,logs:[{at:'2026-10-23T09:06:00Z',severity:'error',message:'Gateway timeout'}],
  deployments:[{version:'v2.4.1',deployed_at:'2026-10-23T09:00:00Z',change_description:'Reduced gateway timeout',is_stable:0}],
  audit:[{id:1,at:'2026-10-23T09:05:00Z',actor:'system',action:'incident_seeded'}],audit_scope:'public_summary',latest_run:latest,
});

describe('incident command', () => {
  it('navigates four workspaces without starting Cominty or changing approvals', async () => {
    const fetchMock = vi.fn(async (path:string,_options?:RequestInit) => path === '/api/dashboard' ? reply(dashboard()) :
      path === '/api/health' ? reply({agent_configured:false}) :
      path === '/api/evidence' ? reply({detail:'not configured'},503) :
      path === '/api/recorded-replay' ? reply({scope:'recorded',snapshot_sha256:'abc',events:[],comparison:{before:{release:'v2.4.1',error_rate_pct:38,p95_ms:4800,source:'logs'},after:{release:'v2.4.0',error_rate_pct:0.3,p95_ms:720,source:'snapshot'}},limitations:[]}) :
      reply({agent_configured:false}));
    vi.stubGlobal('fetch',fetchMock);
    render(<App/>);
    await screen.findByText('Checkout failures after release');
    const nav = screen.getByRole('navigation',{name:'Workspace'});
    expect(nav.querySelectorAll('button')).toHaveLength(4);
    fireEvent.click(screen.getByRole('button',{name:'Incident Replay'}));
    await screen.findByRole('heading',{name:'Incident Replay'});
    expect(screen.queryByRole('button',{name:/Start AI investigation/})).toBeNull();
    fireEvent.click(screen.getByRole('button',{name:'Safety & Evaluations'}));
    await screen.findByRole('heading',{name:'Safety & Evaluations'});
    fireEvent.click(screen.getByRole('button',{name:'Postmortem'}));
    await screen.findByRole('heading',{name:'Incident Postmortem'});
    fireEvent.click(screen.getByRole('button',{name:'Incident Command'}));
    expect(screen.getByRole('button',{name:/Start AI investigation/})).toBeTruthy();
    expect(fetchMock.mock.calls.every(([,options]) => !options?.method)).toBe(true);
  });
  it('shows every trace entry and authenticated run usage without truncating the timeline', async () => {
    const trace = Array.from({length:10},(_,index) => ({kind:'tool',name:`Tool ${index + 1}`,status:index === 9 ? 'error' : 'success',detail:`Result ${index + 1}`,event_ids:[`event-${index}`]}));
    const first = run(1,'success','proposal_pending',trace);
    const second = {...run(2,'success','incomplete'),cost:{total:'0.0123',currency:null,input_tokens:1200,cached_tokens:20,output_tokens:300,failed:false}};
    const fetchMock = vi.fn(async (path:string) => path === '/api/dashboard' ? reply(dashboard(publicRun(first))) : path === '/api/health' ? reply({agent_configured:true}) : reply({runs:[first,second]}));
    vi.stubGlobal('fetch',fetchMock);
    render(<App/>);
    await screen.findByText('Tool trace and report require reviewer access.');
    expect(screen.queryByText('Tool 10')).toBeNull();
    expect(screen.queryByText('Agent report requires evidence review.')).toBeNull();
    fireEvent.change(screen.getByLabelText('Demo access token'),{target:{value:'reviewer-token'}});
    fireEvent.click(screen.getByRole('button',{name:'Unlock history'}));
    await screen.findByText('Tool 10');
    expect(screen.getAllByText(/^Tool \d+$/)).toHaveLength(10);
    await screen.findByText('Cost 0.0123 · currency unreported');
    expect(screen.getAllByRole('article',{name:/run \d/})).toHaveLength(2);
    expect(screen.getByText(/Input 1,200 · cached 20 · output 300 tokens/)).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith('/api/agent-runs',expect.objectContaining({headers:{'X-Demo-Token':'reviewer-token'}}));
  });

  it('blocks paid actions and approval while an interrupted run is unresolved', async () => {
    const interrupted = {...run(1,'interrupted','incomplete',[{kind:'tool',name:'get_incident',status:'incomplete',detail:'No final event'}]),error:'APIConnectionError'};
    const fetchMock = vi.fn(async (path:string,_options?:RequestInit) => path === '/api/dashboard' ? reply(dashboard(publicRun(interrupted),[proposal()])) : path === '/api/agent-runs' ? reply({runs:[interrupted]}) : reply({agent_configured:true}));
    vi.stubGlobal('fetch',fetchMock);
    render(<App/>);
    await screen.findByText('Remote execution is uncertain');
    fireEvent.change(screen.getByLabelText('Demo access token'),{target:{value:'reviewer-token'}});
    expect((screen.getByRole('button',{name:/Start AI investigation/}) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('button',{name:'Approve'}) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('button',{name:'Reject'}) as HTMLButtonElement).disabled).toBe(false);
    expect(screen.queryByText('get_incident')).toBeNull();
    fireEvent.click(screen.getByRole('button',{name:'Unlock history'}));
    await screen.findByText('get_incident');
    expect(fetchMock.mock.calls.every(([,options]) => !options?.method)).toBe(true);
  });

  it('lets the reviewer reject, then continue the same agent thread', async () => {
    let latest = run(1,'success','proposal_pending');
    const pending = proposal();
    const fetchMock = vi.fn(async (path:string,options?:RequestInit) => {
      if (path === '/api/health') return reply({agent_configured:true});
      if (path === '/api/dashboard') return reply(dashboard(latest,[pending]));
      if (path === '/api/agent-runs') return reply({runs:[latest]});
      if (path === '/api/proposals/prop-1/decision' && options?.method === 'POST') {
        pending.status = 'rejected'; pending.updated_at = '2026-10-23T10:02:00+00:00'; return reply({id:pending.id,status:'rejected'});
      }
      if (path === '/api/investigations/thread-abc/continue' && options?.method === 'POST') {
        latest = run(2,'success','rejected_no_action'); return reply({thread_id:'thread-abc',status:'success'});
      }
      throw new Error(`Unexpected request ${path}`);
    });
    vi.stubGlobal('fetch',fetchMock);
    render(<App/>);
    await screen.findByText(/Rollback checkout-api to v2.4.0/);
    fireEvent.change(screen.getByLabelText('Demo access token'),{target:{value:'reviewer-token'}});
    fireEvent.click(screen.getByRole('button',{name:'Reject'}));
    await screen.findByRole('button',{name:/Continue after rejection/});
    expect((screen.getByRole('button',{name:/Start AI investigation/}) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button',{name:/Continue after rejection/}));
    await waitFor(() => expect(screen.getAllByText(/Rejection respected · no rollback/).length).toBeGreaterThan(0));
    expect(fetchMock).toHaveBeenCalledWith('/api/investigations/thread-abc/continue',expect.objectContaining({method:'POST'}));
  });

  it('continues a completed but incomplete investigation instead of starting another', async () => {
    const latest = run(1,'success','incomplete');
    const fetchMock = vi.fn(async (path:string) => path === '/api/dashboard' ? reply(dashboard(latest)) :
      path === '/api/health' ? reply({agent_configured:true}) : path === '/api/agent-runs' ? reply({runs:[latest]}) :
      reply({thread_id:'thread-abc',status:'success'}));
    vi.stubGlobal('fetch',fetchMock);
    render(<App/>);
    await screen.findAllByText('Investigation incomplete');
    fireEvent.change(screen.getByLabelText('Demo access token'),{target:{value:'reviewer-token'}});
    expect((screen.getByRole('button',{name:/Start AI investigation/}) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button',{name:/Continue investigation/}));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/investigations/thread-abc/continue',expect.objectContaining({method:'POST'})));
  });

  it('allows a fresh investigation after rejection handling is complete', async () => {
    const handled = run(2,'success','rejected_no_action');
    const rejected = {...proposal(),status:'rejected',updated_at:'2026-10-23T10:01:30+00:00'};
    vi.stubGlobal('fetch',vi.fn(async (path:string) => path === '/api/dashboard' ? reply(dashboard(handled,[rejected])) : reply({agent_configured:true})));
    render(<App/>);
    await screen.findAllByText(/Rejection respected · no rollback/);
    fireEvent.change(screen.getByLabelText('Demo access token'),{target:{value:'reviewer-token'}});
    expect((screen.getByRole('button',{name:/Start AI investigation/}) as HTMLButtonElement).disabled).toBe(false);
    expect(screen.queryByRole('button',{name:/Continue after rejection/})).toBeNull();
  });

  it('continues an approved proposal and shows verified recovery', async () => {
    let latest = run(1,'success','proposal_pending');
    const pending = proposal();
    const fetchMock = vi.fn(async (path:string,options?:RequestInit) => {
      if (path === '/api/health') return reply({agent_configured:true});
      if (path === '/api/dashboard') return reply(dashboard(latest,[pending]));
      if (path === '/api/agent-runs') return reply({runs:[latest]});
      if (path === '/api/proposals/prop-1/decision' && options?.method === 'POST') {
        pending.status = 'approved'; pending.updated_at = '2026-10-23T10:02:00+00:00'; return reply({id:pending.id,status:'approved'});
      }
      if (path === '/api/investigations/thread-abc/continue' && options?.method === 'POST') {
        latest = run(2,'success','rollback_executed'); return reply({thread_id:'thread-abc',status:'success'});
      }
      throw new Error(`Unexpected request ${path}`);
    });
    vi.stubGlobal('fetch',fetchMock);
    render(<App/>);
    await screen.findByText(/Rollback checkout-api to v2.4.0/);
    fireEvent.change(screen.getByLabelText('Demo access token'),{target:{value:'reviewer-token'}});
    fireEvent.click(screen.getByRole('button',{name:'Approve'}));
    await screen.findByRole('button',{name:/Continue approved agent thread/});
    expect((screen.getByRole('button',{name:/Start AI investigation/}) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button',{name:/Continue approved agent thread/}));
    await waitFor(() => expect(screen.getAllByText(/Rollback executed · recovery verified/).length).toBeGreaterThan(0));
    expect(fetchMock).toHaveBeenCalledWith('/api/investigations/thread-abc/continue',expect.objectContaining({method:'POST'}));
  });

  it('calls an incomplete SDK-success run incomplete and exposes failed tool evidence', async () => {
    const latest = run(1,'success','incomplete',[{kind:'tool',name:'execute_approved_rollback',status:'error',detail:'approval required'}]);
    vi.stubGlobal('fetch',vi.fn(async (path:string) => path === '/api/dashboard' ? reply(dashboard(publicRun(latest))) : path === '/api/agent-runs' ? reply({runs:[latest]}) : reply({agent_configured:true})));
    render(<App/>);
    await screen.findAllByText('Investigation incomplete');
    fireEvent.change(screen.getByLabelText('Demo access token'),{target:{value:'reviewer-token'}});
    fireEvent.click(screen.getByRole('button',{name:'Unlock history'}));
    await screen.findByText('execute_approved_rollback');
    expect(screen.getAllByText('Investigation incomplete').length).toBeGreaterThan(0);
    expect(screen.getByText('approval required')).toBeTruthy();
    expect(screen.queryByText('Run completed')).toBeNull();
  });

  it('shows only the public audit summary without a token, even if a response carries details', async () => {
    const leaky = {...dashboard(),audit:[{id:2,at:'2026-10-23T09:06:00Z',actor:'mcp-agent',action:'tool_call',detail:'SENTINEL-raw-arguments client=oauth-client'}]};
    const fetchMock = vi.fn(async (path:string) => path === '/api/dashboard' ? reply(leaky) : reply({agent_configured:false}));
    vi.stubGlobal('fetch',fetchMock);
    render(<App/>);
    await screen.findByText('Public audit summary · event details require reviewer access.');
    expect(screen.getByText('tool call')).toBeTruthy();
    expect(screen.getByText('mcp-agent')).toBeTruthy();
    expect(screen.queryByText(/SENTINEL/)).toBeNull();
    expect(fetchMock.mock.calls.some(([path]) => path === '/api/audit')).toBe(false);
  });

  it('loads protected audit details only with the reviewer token and drops them when the token changes', async () => {
    const detail = 'get_incident incident_id=INC-1042 client=oauth-client session=ab12cd34 rpc=7';
    const fetchMock = vi.fn(async (path:string) => path === '/api/dashboard' ? reply(dashboard()) :
      path === '/api/agent-runs' ? reply({runs:[]}) :
      path === '/api/audit' ? reply({events:[{id:2,at:'2026-10-23T09:06:00Z',actor:'mcp-agent',action:'tool_call',detail}],next_before_id:null}) :
      reply({agent_configured:false}));
    vi.stubGlobal('fetch',fetchMock);
    render(<App/>);
    await screen.findByText('Public audit summary · event details require reviewer access.');
    expect(screen.queryByText(new RegExp(detail))).toBeNull();
    fireEvent.change(screen.getByLabelText('Demo access token'),{target:{value:'reviewer-token'}});
    fireEvent.click(screen.getByRole('button',{name:'Unlock history'}));
    await screen.findByText('Protected audit details · loaded with your reviewer token.');
    expect(screen.getByText(`${detail} · mcp-agent`)).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith('/api/audit',expect.objectContaining({headers:{'X-Demo-Token':'reviewer-token'}}));
    fireEvent.change(screen.getByLabelText('Demo access token'),{target:{value:'other-token'}});
    await screen.findByText('Public audit summary · event details require reviewer access.');
    expect(screen.queryByText(new RegExp(detail))).toBeNull();
  });

  it('keeps the public summary and run history when audit details are unavailable', async () => {
    const latest = run(1,'success','incomplete');
    vi.stubGlobal('fetch',vi.fn(async (path:string) => path === '/api/dashboard' ? reply(dashboard(publicRun(latest))) :
      path === '/api/agent-runs' ? reply({runs:[latest]}) : path === '/api/audit' ? reply({detail:'Administrator token required'},403) :
      reply({agent_configured:true})));
    render(<App/>);
    await screen.findByText('Public audit summary · event details require reviewer access.');
    fireEvent.change(screen.getByLabelText('Demo access token'),{target:{value:'reviewer-token'}});
    fireEvent.click(screen.getByRole('button',{name:'Unlock history'}));
    await screen.findByText('Agent report requires evidence review.');
    expect(screen.getByText('Public audit summary · event details require reviewer access.')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByText('incident seeded')).toBeTruthy();
  });

  it('offers a retry when incident evidence initially fails to load', async () => {
    let attempts = 0;
    vi.stubGlobal('fetch',vi.fn(async (path:string) => {
      if (path === '/api/dashboard' && ++attempts === 1) return reply({detail:'Temporary API failure'},503);
      return path === '/api/dashboard' ? reply(dashboard()) : reply({agent_configured:false});
    }));
    render(<App/>);
    await screen.findByRole('alert');
    fireEvent.click(screen.getByRole('button',{name:'Retry loading'}));
    await screen.findByText('Checkout failures after release');
    await waitFor(() => expect(attempts).toBe(2));
  });
});
