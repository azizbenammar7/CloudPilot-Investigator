import {useCallback, useEffect, useRef, useState} from 'react';
import {Activity, ArrowRight, CheckCircle2, ChevronRight, CircleHelp, Clock3, Cloud, Code2, Database, GitBranch, KeyRound, LockKeyhole, Play, RotateCcw, Search, Shield, ShieldCheck, Terminal, TriangleAlert, Workflow, XCircle} from 'lucide-react';
import EvidencePanel, {type Evidence} from './EvidencePanel';
import SafetyEvaluation from './SafetyEvaluation';
import IncidentReplay from './IncidentReplay';
import Postmortem from './Postmortem';

type Incident = {id:string; title:string; status:string; started_at:string; detected_at:string|null};
type Service = {id:string; name:string; release:string; status:string; error_rate:number; p95_ms:number};
type Metrics = {error_rate_pct:number; p95_latency_ms:number; baseline_error_rate_pct:number; baseline_p95_latency_ms:number};
type Proposal = {id:string; incident_id:string; target_release:string; reason:string; status:string; created_at:string; updated_at:string; created_by:string};
type Log = {at:string|null; severity:string; message:string};
type Deployment = {version:string; deployed_at:string; change_description:string; is_stable:number};
// Without a token the dashboard sends only {id, at, actor, action}; `detail` comes from GET /api/audit with the token.
type Audit = {id:number|null; at:string|null; actor:string; action:string; detail?:string};
type Trace = {kind:string; name?:string; status?:string; description?:string; detail?:string; event_ids?:string[]; started_at?:string|null; finished_at?:string|null};
type Cost = {total:string; currency:string|null; input_tokens:number; cached_tokens:number; output_tokens:number; failed:boolean};
type Question = {prompt:string; options?:string[]};
type AgentRun = {id:number; thread_id:string|null; message_id:string|null; kind:string; status:string; outcome:string|null; summary:string; trace:Trace[]; error:string|null; cost?:Cost|null; questions?:Question[]|null; created_at:string};
type Dashboard = {incident:Incident; service:Service; metrics:Metrics; proposals:Proposal[]; logs:Log[]; deployments:Deployment[]; audit:Audit[]; audit_scope?:string; latest_run:AgentRun|null};

const API = (import.meta.env.VITE_API_URL || '').replace(/\/$/, '');
const unresolved = (run:AgentRun|null) => run?.status === 'running' || run?.status === 'interrupted';
const dateTime = (value:string|null|undefined) => value ? new Date(value).toLocaleString() : '—';
const time = (value:string|null|undefined) => value ? new Date(value).toLocaleTimeString() : '—';
const number = (value:number) => value.toLocaleString();
const outcomeLabels:Record<string,string> = {
  proposal_pending:'Rollback proposed · awaiting human decision',
  rollback_executed:'Rollback executed · recovery verified',
  rejected_no_action:'Rejection respected · no rollback',
  needs_input:'Agent needs input',
  incomplete:'Investigation incomplete',
};

async function api<T>(path:string, init:RequestInit = {}):Promise<T> {
  const response = await fetch(API + path, init);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === 'string' ? body.detail : `HTTP ${response.status}`);
  }
  return response.json() as Promise<T>;
}

function Metric({label,value,hint,tone}:{label:string; value:string; hint:string; tone?:string}) {
  return <div className="metric"><div className="metric-label">{label}</div><div className={'metric-value ' + (tone || '')}>{value}</div><div className="metric-hint">{hint}</div></div>;
}

function Outcome({run}:{run:AgentRun}) {
  let label = outcomeLabels[run.outcome || ''] || 'Outcome not recorded';
  if (run.status === 'interrupted') label = 'Execution interrupted · remote status unknown';
  if (run.status === 'running') label = 'Execution in progress · remote status unverified';
  if (run.status === 'failed') label = 'Agent run failed · ' + label;
  const tone = unresolved(run) || run.status === 'failed' ? 'critical' : run.outcome === 'rollback_executed' ? 'resolved' : 'neutral';
  return <span className={'status-pill ' + tone}>{tone === 'resolved' ? <CheckCircle2 size={13}/> : tone === 'critical' ? <TriangleAlert size={13}/> : <CircleHelp size={13}/>} {label}</span>;
}

function TraceIcon({status}:{status:string|undefined}) {
  if (status === 'success') return <CheckCircle2 size={15} aria-hidden="true"/>;
  if (status === 'error') return <XCircle size={15} aria-hidden="true"/>;
  if (status === 'incomplete' || status === 'running') return <TriangleAlert size={15} aria-hidden="true"/>;
  return <CircleHelp size={15} aria-hidden="true"/>;
}

function TimelineRun({run,redacted = false}:{run:AgentRun;redacted?:boolean}) {
  return <article className="timeline-run" aria-label={`${run.kind} run ${run.id}`}>
    <div className="timeline-run-head"><div><b>{run.kind === 'continue' ? 'Agent continuation' : 'Incident investigation'}</b><small>{dateTime(run.created_at)} · SDK status: {run.status}</small></div><Outcome run={run}/></div>
    {run.thread_id && <div className="run-ids">Thread {run.thread_id}{run.message_id ? ` · Message ${run.message_id}` : ''}</div>}
    {run.error && <p className="run-error">Recorded error: {run.error}. Review the run status before taking another action.</p>}
    <ol className="timeline-list">{run.trace.map((entry,index) => <li className={'timeline-event trace-' + (entry.status || 'unknown')} key={`${run.id}-${entry.event_ids?.join('-') || index}`}>
      <span className="tl-dot"><TraceIcon status={entry.status}/></span><div className="timeline-event-body"><div className="timeline-event-title"><b>{entry.kind === 'tool' ? entry.name || 'Unknown tool' : 'Agent reasoning step'}</b><span className={'trace-status trace-' + (entry.status || 'unknown')}>{entry.status || 'unknown'}</span></div>
      {entry.description && <p>{entry.description}</p>}{entry.detail && <p className="trace-detail">{entry.detail}</p>}
      {(entry.started_at || entry.finished_at) && <small>{entry.started_at ? `Started ${time(entry.started_at)}` : 'Start not observed'}{entry.finished_at ? ` · Finished ${time(entry.finished_at)}` : ''}</small>}</div>
    </li>)}</ol>
    {run.trace.length === 0 && <p className="helper">{redacted ? 'Tool trace and report require reviewer access.' : 'No tool or reasoning events were recorded for this run.'}</p>}
    {!redacted && run.summary && <div className="summary"><div className="summary-label">AGENT REPORT · CHECK AGAINST EVIDENCE</div><p>{run.summary}</p></div>}
    {!redacted && Boolean(run.questions?.length) && <div className="question-list"><b>Clarifying questions</b>{run.questions?.map((question,index) => <p key={index}>{question.prompt}{question.options?.length ? ` · Options: ${question.options.join(', ')}` : ''}</p>)}</div>}
    {!redacted && run.cost && <div className="usage"><b>Reported run usage</b><span>Cost {run.cost.total}{run.cost.currency ? ` ${run.cost.currency}` : ' · currency unreported'}</span><span>Input {number(run.cost.input_tokens)} · cached {number(run.cost.cached_tokens)} · output {number(run.cost.output_tokens)} tokens</span></div>}
  </article>;
}

export default function App() {
  const [data,setData] = useState<Dashboard|null>(null);
  const [token,setToken] = useState('');
  const [runs,setRuns] = useState<AgentRun[]|null>(null);
  const [auditDetails,setAuditDetails] = useState<Audit[]|null>(null);
  const [agentConfigured,setAgentConfigured] = useState(false);
  const [loading,setLoading] = useState(true);
  const [historyLoading,setHistoryLoading] = useState(false);
  const [busy,setBusy] = useState('');
  const [error,setError] = useState('');
  const [historyError,setHistoryError] = useState('');
  const [evidence,setEvidence] = useState<Evidence|null>(null);
  const [evidenceError,setEvidenceError] = useState('');
  const [lastUpdate,setLastUpdate] = useState('');
  const [tab,setTab] = useState<'activity'|'evidence'|'deployment'>('activity');
  const [workspace,setWorkspace] = useState<'command'|'replay'|'safety'|'postmortem'>('command');
  const historyRequest = useRef(0);

  const refreshPublic = useCallback(async () => {
    setLoading(true);
    try {
      const [dashboard,health,verification] = await Promise.all([
        api<Dashboard>('/api/dashboard'), api<{agent_configured:boolean}>('/api/health'),
        api<Evidence>('/api/evidence').then(result => {
          if (!Array.isArray(result.checks)) throw new Error('Invalid verification response');
          return result;
        }).then(result => ({result,error:''})).catch(failure => ({result:null,error:(failure as Error).message})),
      ]);
      setData(dashboard); setAgentConfigured(Boolean(health.agent_configured)); setLastUpdate(new Date().toLocaleTimeString());
      setEvidence(verification.result); setEvidenceError(verification.error);
    } finally { setLoading(false); }
  }, []);

  const loadHistory = useCallback(async (accessToken:string) => {
    if (!accessToken) return;
    const request = ++historyRequest.current;
    setHistoryLoading(true); setHistoryError('');
    try {
      const history = await api<{runs:AgentRun[]}>('/api/agent-runs',{headers:{'X-Demo-Token':accessToken}});
      if (request === historyRequest.current) setRuns(history.runs);
    } catch (failure) {
      if (request === historyRequest.current) {setRuns(null); setHistoryError((failure as Error).message);}
    } finally {if (request === historyRequest.current) setHistoryLoading(false);}
    // Audit details are optional: a failure leaves the public summary in place and never blocks run history.
    try {
      const audit = await api<{events?:unknown}>('/api/audit',{headers:{'X-Demo-Token':accessToken}});
      if (request === historyRequest.current) setAuditDetails(Array.isArray(audit.events) ? audit.events as Audit[] : null);
    } catch {
      if (request === historyRequest.current) setAuditDetails(null);
    }
  }, []);

  useEffect(() => {void refreshPublic().catch(failure => setError((failure as Error).message));}, [refreshPublic]);

  const refresh = async (includeHistory = false) => {
    try {await refreshPublic();} catch (failure) {setError((failure as Error).message);}
    if (includeHistory && token) await loadHistory(token);
  };
  const authorized = <T,>(path:string,body?:unknown) => api<T>(path,{method:'POST',headers:{'X-Demo-Token':token,'Content-Type':'application/json'},...(body === undefined ? {} : {body:JSON.stringify(body)})});
  const runAgent = async (threadId?:string) => {
    setBusy(threadId ? 'Continuing Cominty agent…' : 'Cominty agent investigating…'); setError('');
    try {await authorized(`/api/investigations${threadId ? `/${encodeURIComponent(threadId)}/continue` : ''}`); setTab('activity');}
    catch (failure) {setError((failure as Error).message);}
    finally {await refresh(true); setBusy('');}
  };
  const decide = async (proposal:Proposal,approve:boolean) => {
    setBusy(approve ? 'Recording approval…' : 'Rejecting proposal…'); setError('');
    try {await authorized(`/api/proposals/${encodeURIComponent(proposal.id)}/decision`,{approve});}
    catch (failure) {setError((failure as Error).message);}
    finally {await refresh(true); setBusy('');}
  };
  const reset = async () => {
    if (!window.confirm('Reset incident sandbox? All demo approvals, proposals and audit history will be cleared.')) return;
    setBusy('Resetting sandbox…'); setError('');
    try {await authorized('/api/reset'); setRuns(null); setAuditDetails(null);}
    catch (failure) {setError((failure as Error).message);}
    finally {await refresh(true); setBusy('');}
  };
  const devSeed = async () => {
    setBusy('Creating local test proposal…'); setError('');
    try {await authorized('/api/test/proposal',{incident_id:'INC-1042',target_release:'v2.4.0',reason:'Local UI test only; not created by Cominty.'});}
    catch (failure) {setError((failure as Error).message);}
    finally {await refresh(true); setBusy('');}
  };

  const latest = runs?.at(-1) || data?.latest_run || null;
  const timeline = runs === null ? latest ? [latest] : [] : runs;
  const blocked = unresolved(latest);
  const healthy = data?.service.status === 'healthy' && data.incident.status === 'resolved';
  const pending = data?.proposals.some(proposal => proposal.status === 'pending' || proposal.status === 'approved') || false;
  const newDecision = data?.proposals.find(proposal => proposal.created_by === 'mcp-agent' &&
    (proposal.status === 'approved' || proposal.status === 'rejected') && latest &&
    new Date(proposal.updated_at) > new Date(latest.created_at));
  const continuationNeeded = Boolean(latest?.thread_id && latest.status === 'success' &&
    (latest.outcome === 'proposal_pending' || latest.outcome === 'incomplete' || newDecision));
  const canContinue = Boolean(token && !busy && !blocked && agentConfigured && latest?.thread_id && latest.status === 'success' &&
    (latest.outcome === 'incomplete' || newDecision));
  const canStart = Boolean(token && !busy && !blocked && agentConfigured && !healthy && !pending && !continuationNeeded);
  const continueLabel = newDecision?.status === 'rejected' ? 'Continue after rejection' :
    newDecision?.status === 'approved' || data?.proposals.some(proposal => proposal.status === 'approved') ?
      'Continue approved agent thread' : 'Continue investigation';

  return <div className="shell">
    <aside className="sidebar"><div className="brand"><div className="brand-icon"><Cloud size={22}/></div><div>cloudpilot<span>.ai</span><small>AGENTIC OPERATIONS</small></div></div><div className="nav-kicker">WORKSPACE</div><nav aria-label="Workspace"><button type="button" aria-current={workspace === 'command' ? 'page' : undefined} className={'nav-item ' + (workspace === 'command' ? 'selected' : '')} onClick={() => setWorkspace('command')}><Activity size={18}/> Incident Command</button><button type="button" aria-current={workspace === 'replay' ? 'page' : undefined} className={'nav-item ' + (workspace === 'replay' ? 'selected' : '')} onClick={() => setWorkspace('replay')}><Clock3 size={18}/> Incident Replay</button><button type="button" aria-current={workspace === 'safety' ? 'page' : undefined} className={'nav-item ' + (workspace === 'safety' ? 'selected' : '')} onClick={() => setWorkspace('safety')}><ShieldCheck size={18}/> Safety &amp; Evaluations</button><button type="button" aria-current={workspace === 'postmortem' ? 'page' : undefined} className={'nav-item ' + (workspace === 'postmortem' ? 'selected' : '')} onClick={() => setWorkspace('postmortem')}><Database size={18}/> Postmortem</button></nav><div className="sidebar-bottom"><div className="sidebar-callout"><ShieldCheck size={17}/><div><b>Human-in-the-loop</b><small>No remediation without approval.</small></div></div><div className="profile"><div className="avatar">CP</div><div><b>Demo workspace</b><small>Isolated sandbox</small></div><span className="online-dot"/></div></div></aside>
    <main className="main"><header className="topbar"><div className="breadcrumb">Workspace <ChevronRight size={14}/> <span>{{command:'Incident Command',replay:'Incident Replay',safety:'Safety & Evaluations',postmortem:'Postmortem'}[workspace]}</span></div><span className="environment"><span className="pulse-dot"/> SANDBOX ENVIRONMENT</span></header>
      <div className="content">{workspace === 'command' && <><div className="eyebrow">OPERATIONS / INCIDENTS / {data?.incident.id || 'INC-1042'}</div>
        <section className="hero"><div><div className="hero-top"><div className="hero-symbol"><Activity size={21}/></div><span className="hero-tag">LIVE OPERATIONS</span></div><h1>Incident Command Center</h1><p>Diagnose faster. Resolve with confidence. Powered by Cominty Managed Agents.</p><div className="hero-actions"><button type="button" className="button primary" disabled={!canStart} onClick={() => void runAgent()}><Play size={16}/> Start AI investigation <ArrowRight size={16}/></button><button type="button" className="button secondary" disabled={Boolean(busy) || !token || blocked} onClick={() => void reset()}><RotateCcw size={15}/> Reset scenario</button></div><div className="hero-note">{agentConfigured ? <><CheckCircle2 size={14}/> SDK credentials detected; MCP connectivity needs a live check.</> : <><CircleHelp size={14}/> Add Cominty credentials to activate investigation.</>}</div></div><div className="hero-visual"><div className="ring ring-outer"/><div className="ring ring-inner"/><div className="hero-orb"><Activity size={36}/></div><div className="floating-note"><span className="floating-dot"/> Agent-ready infrastructure</div></div></section>
        {blocked && <section className="unresolved-banner" role="alert"><TriangleAlert size={21}/><div><b>{latest?.status === 'interrupted' ? 'Remote execution is uncertain' : 'Agent execution is still in progress'}</b><p>The latest Cominty run may still be active. New paid runs and approval are blocked. Check the Cominty thread and backend record before reconciling this state; refreshing this page does not restart the agent.</p></div><button type="button" className="button secondary" onClick={() => void refresh(true)} disabled={Boolean(busy)}>Refresh status</button></section>}
        <div className="section-top"><div><div className="section-overline">REAL-TIME SNAPSHOT</div><h2>System overview</h2></div><div className="update">Updated {lastUpdate || '—'} <button type="button" onClick={() => void refresh(runs !== null)}>Refresh ↻</button></div></div>
        {loading && !data ? <div className="loading-panel" role="status">Loading incident evidence…</div> : null}
        {error && <div className="errorbox" role="alert"><TriangleAlert size={18}/><span>{error}</span><button type="button" onClick={() => setError('')}>Dismiss</button></div>}
        {!data && !loading && <button type="button" className="button secondary" onClick={() => void refresh()}>Retry loading</button>}
        {data && <><div className="metrics"><Metric label="Service health" value={data.service.status === 'healthy' ? 'Healthy' : 'Degraded'} hint={healthy ? 'Incident resolved' : 'Action required'} tone={healthy ? 'good' : 'danger'}/><Metric label="Error rate" value={`${data.service.error_rate}%`} hint={`Baseline ${data.metrics.baseline_error_rate_pct}%`} tone={healthy ? 'good' : 'danger'}/><Metric label="P95 latency" value={`${number(data.service.p95_ms)} ms`} hint={`Baseline ${number(data.metrics.baseline_p95_latency_ms)} ms`}/><Metric label="Current release" value={data.service.release} hint="checkout-api · simulated environment"/></div>
          <div className="body-grid"><section className="panel incident-panel"><div className="panel-heading"><div><span className="section-overline">PRIMARY INCIDENT</span><h2>{data.incident.title}</h2></div><span className={'status-pill ' + (healthy ? 'resolved' : 'critical')}>{healthy ? <CheckCircle2 size={13}/> : <TriangleAlert size={13}/>} {data.incident.status}</span></div><div className="incident-meta"><span><Code2 size={15}/> {data.incident.id}</span><span><Cloud size={15}/> {data.service.name}</span><span><Clock3 size={15}/> Detected {dateTime(data.incident.detected_at)}</span></div><div className="incident-explainer"><div className="accent-line"/><div><b>{healthy ? 'Service restored after an approved rollback.' : 'Checkout transactions are failing after deployment.'}</b><p>{healthy ? 'The sandbox shows the stable release active and incident resolved. Review the audit trail for the operation.' : 'Compare metrics, logs, and release history before deciding whether a rollback is justified.'}</p></div></div><div className="subheading"><GitBranch size={16}/> Deployment trail</div><div className="releases">{data.deployments.map(deployment => <div className="release" key={deployment.version}><div className={'release-icon ' + (deployment.is_stable ? 'stable' : 'warning')}><GitBranch size={15}/></div><div className="release-data"><b>{deployment.version} <span className={'tiny-pill ' + (deployment.is_stable ? 'stable' : 'warning')}>{deployment.is_stable ? 'KNOWN GOOD' : 'REGRESSION CANDIDATE'}</span></b><small>{deployment.change_description} · {dateTime(deployment.deployed_at)}</small></div></div>)}</div></section>
            <section className="panel action-panel"><div className="panel-heading"><div><span className="section-overline">COMINTY MANAGED AGENT</span><h2>Agent activity</h2></div><span className={'connected ' + (agentConfigured ? 'on' : 'off')}><span/>{agentConfigured ? 'CONFIGURED' : 'NOT CONFIGURED'}</span></div><div className="agent-identity"><div className="ai-glyph"><Workflow size={21}/></div><div><b>CloudPilot Investigator</b><small>Tools · Evidence · Controlled actions</small></div></div><div className="status-strip" role="status"><span className="label">LATEST RUN</span><span>{busy || (latest ? latest.status === 'success' ? outcomeLabels[latest.outcome || ''] || 'Outcome not recorded' : latest.status : 'No run recorded')}</span></div>
              {timeline.length ? <div className="timeline">{timeline.map(run => <TimelineRun run={run} redacted={runs === null} key={run.id}/>)}</div> : <div className="timeline-empty"><div className="empty-symbol"><Search size={24}/></div><b>No investigation yet</b><span>Start the Cominty agent to see real tool activity and evidence here.</span></div>}
              {runs === null && latest && <p className="helper">Showing public run status only. Unlock reviewer history below to inspect reports, tool traces, and usage.</p>}
              {canContinue && latest?.thread_id && <button type="button" className="button primary full" onClick={() => void runAgent(latest.thread_id || undefined)}><Play size={15}/> {continueLabel} <ArrowRight size={15}/></button>}
              {!latest && <p className="helper">Agent execution requires Cominty configuration, reviewer access, and connected MCP tools.</p>}
            </section></div>
          {data.proposals.length > 0 && <section className="approval-section"><div className="section-top"><div><div className="section-overline">ACTION CONTROL</div><h2>Human approval queue</h2></div><div className="security-label"><Shield size={15}/> Approval enforced server-side</div></div>{data.proposals.map(proposal => <div className="proposal" key={proposal.id}><div className="proposal-symbol"><RotateCcw size={20}/></div><div className="proposal-body"><b>Rollback checkout-api to {proposal.target_release}</b><p>{proposal.reason}</p><small>Proposal {proposal.id} · {proposal.status.toUpperCase()} · created by {proposal.created_by} · {dateTime(proposal.created_at)}</small></div><div className="proposal-actions">{proposal.status === 'pending' ? <><button type="button" className="button decline" disabled={Boolean(busy) || !token} onClick={() => void decide(proposal,false)}><XCircle size={15}/> Reject</button><button type="button" className="button approve" disabled={Boolean(busy) || !token || blocked} onClick={() => void decide(proposal,true)}><CheckCircle2 size={15}/> Approve</button></> : <span className={'status-pill ' + (proposal.status === 'rejected' ? 'critical' : 'resolved')}>{proposal.status}</span>}</div></div>)}</section>}
          <section className="panel evidence-panel"><div className="tabbar" aria-label="Incident evidence"><button type="button" className={tab === 'activity' ? 'active' : ''} aria-pressed={tab === 'activity'} onClick={() => setTab('activity')}><Activity size={15}/> Recent audit</button><button type="button" className={tab === 'evidence' ? 'active' : ''} aria-pressed={tab === 'evidence'} onClick={() => setTab('evidence')}><Terminal size={15}/> System logs</button><button type="button" className={tab === 'deployment' ? 'active' : ''} aria-pressed={tab === 'deployment'} onClick={() => setTab('deployment')}><GitBranch size={15}/> Releases</button></div><div className="tabcontent">{tab === 'activity' ? <><p className="helper" role="note">{auditDetails ? 'Protected audit details · loaded with your reviewer token.' : 'Public audit summary · event details require reviewer access.'}</p>{(auditDetails ?? data.audit).map((event,index) => <div className="log-row" key={event.id ?? `audit-${index}`}><span className="log-marker neutral"/><span className="log-main"><b>{event.action.replaceAll('_',' ')}</b><small>{auditDetails && event.detail ? `${event.detail} · ${event.actor}` : event.actor}</small></span><span className="log-time">{dateTime(event.at)}</span></div>)}</> : tab === 'evidence' ? data.logs.map((log,index) => <div className="log-row" key={index}><span className={'log-marker ' + log.severity}/><span className="log-main"><b>{log.severity}</b><small>{log.message}</small></span><span className="log-time">{dateTime(log.at)}</span></div>) : data.deployments.map(deployment => <div className="log-row" key={deployment.version}><span className="log-marker neutral"/><span className="log-main"><b>{deployment.version}</b><small>{deployment.change_description}</small></span><span className="log-time">{dateTime(deployment.deployed_at)}</span></div>)}</div></section>
        </>}
        <section className="access-panel"><div><div className="access-title"><LockKeyhole size={17}/> Reviewer access</div><p>Required for agent runs, human decisions, complete run history, and audit details. The token stays in this browser tab’s memory.</p>{historyError && <p className="access-error" role="alert">Run history: {historyError}</p>}</div><div className="token-control"><KeyRound size={17}/><input aria-label="Demo access token" type="password" autoComplete="off" value={token} placeholder="Enter reviewer token" disabled={Boolean(busy)} onChange={event => {historyRequest.current++; setToken(event.target.value); setRuns(null); setAuditDetails(null); setHistoryError(''); setHistoryLoading(false);}}/><button type="button" className="button secondary" disabled={!token || historyLoading} onClick={() => void loadHistory(token)}>{historyLoading ? 'Loading…' : runs === null ? 'Unlock history' : 'Refresh history'}</button></div></section>
        {import.meta.env.DEV && <div className="dev-tools"><span>LOCAL UI TEST ONLY · DOES NOT USE COMINTY</span><button type="button" className="button secondary" disabled={Boolean(busy) || !token || blocked} onClick={() => void devSeed()}>Create sample proposal</button></div>}</>}
        {workspace === 'replay' && <IncidentReplay token={token}/>}
        {workspace === 'safety' && <><div className="workspace-intro"><div className="section-overline">POLICY GATES · RECORDED EVIDENCE</div><h1>Safety &amp; Evaluations</h1><p>Deterministic verification and offline synthetic safety cases. No paid agent run is triggered here.</p></div><EvidencePanel evidence={evidence} loading={loading} error={evidenceError}/><SafetyEvaluation/></>}
        {workspace === 'postmortem' && <Postmortem token={token}/>}
        <footer><span>CloudPilot AI · Recruitment POC · Simulated environment, real Cominty actions</span><span><ShieldCheck size={14}/> Human-controlled remediation</span></footer>
      </div>
    </main>
  </div>;
}
