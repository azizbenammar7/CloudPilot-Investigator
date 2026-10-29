import {useCallback, useState} from 'react';

type Session = {id:string; incident_id:string; target_release:string; expires_at:string; grants:string[]; agent_configured:boolean};
type Incident = {id:string; title:string; status:string; started_at:string; detected_at:string};
type Service = {id:string; name:string; release:string; status:string; error_rate:number; p95_ms:number};
type Metrics = {error_rate_pct:number; p95_latency_ms:number; baseline_error_rate_pct:number; baseline_p95_latency_ms:number};
type Log = {id:number; severity:string; message:string; at:string};
type Deployment = {id:string; version:string; deployed_at:string; change_description:string; is_stable:number};
type Proposal = {id:string; incident_id:string; target_release:string; reason:string; status:string; created_by:string};
type Audit = {id:number; at:string; actor:string; action:string; detail:string; principal:string|null; run_id:number|null};
type Trace = {kind:string; name?:string; description?:string; status:string; detail?:string};
type Run = {id:number; thread_id:string|null; message_id:string|null; kind:string; status:string; outcome:string|null; summary:string; trace:Trace[]; error:string|null; cost?:{total:string; currency:string|null; input_tokens:number; output_tokens:number}|null};
type Dashboard = {incident:Incident; service:Service; metrics:Metrics; logs:Log[]; deployments:Deployment[]; proposals:Proposal[]};
type Assessment = {status:string; reason:string; observations:string[]; hypotheses:string[]; evidence_refs:string[]; missing_evidence:string[]};
type AuditPage = {events:Audit[]; next_before_id:number|null};

const format = (date:string) => new Date(date).toLocaleString();

export default function ReviewerApp() {
  const [token, setToken] = useState('');
  const [unlocked, setUnlocked] = useState(false);
  const [session, setSession] = useState<Session|null>(null);
  const [dashboard, setDashboard] = useState<Dashboard|null>(null);
  const [assessment, setAssessment] = useState<Assessment|null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [audit, setAudit] = useState<Audit[]>([]);
  const [older, setOlder] = useState<number|null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const request = useCallback(async <T,>(path:string, init:RequestInit = {}):Promise<T> => {
    const response = await fetch(path, {cache:'no-store', ...init, headers:{'X-Demo-Token':token, ...(init.body ? {'Content-Type':'application/json'} : {}), ...init.headers}});
    if (!response.ok) {
      if (response.status === 410) {
        setUnlocked(false); setSession(null); setDashboard(null); setAssessment(null);
        setRuns([]); setAudit([]); setToken('');
      }
      const body = await response.json().catch(() => ({}));
      throw new Error(typeof body.detail === 'string' ? body.detail : `HTTP ${response.status}`);
    }
    return response.json() as Promise<T>;
  }, [token]);

  const refresh = useCallback(async () => {
    const [nextSession, nextDashboard, nextAssessment, history, firstPage] = await Promise.all([
      request<Session>('/api/reviewer-session'), request<Dashboard>('/api/dashboard'),
      request<Assessment>('/api/remediation-assessment'), request<{runs:Run[]}>('/api/agent-runs'),
      request<AuditPage>('/api/audit'),
    ]);
    setSession(nextSession); setDashboard(nextDashboard); setAssessment(nextAssessment);
    setRuns(history.runs); setAudit(firstPage.events); setOlder(firstPage.next_before_id);
    setUnlocked(true);
  }, [request]);

  const unlock = async () => {
    setBusy(true); setError('');
    try { await refresh(); }
    catch (failure) { setUnlocked(false); setError((failure as Error).message); }
    finally { setBusy(false); }
  };

  const act = async (path:string, body?:unknown) => {
    setBusy(true); setError('');
    try {
      await request(path, {method:'POST', ...(body === undefined ? {} : {body:JSON.stringify(body)})});
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      try { await refresh(); } catch (failure) { setError((failure as Error).message); }
      setBusy(false);
    }
  };

  const start = (threadId?:string) => {
    const action = threadId ? 'continue this Cominty thread' : 'start a Cominty investigation';
    if (!window.confirm(`Use one owner-issued authorization to ${action}? This is a real paid message when live Cominty is configured; the grant does not cap its price.`)) return;
    void act(threadId ? `/api/investigations/${encodeURIComponent(threadId)}/continue` : '/api/investigations');
  };

  const decide = (proposal:Proposal, approve:boolean) => {
    if (!window.confirm(`${approve ? 'Approve' : 'Reject'} rollback ${proposal.id}? This records a human decision in the synthetic sandbox.`)) return;
    void act(`/api/proposals/${encodeURIComponent(proposal.id)}/decision`, {approve});
  };

  const loadOlder = async () => {
    if (older === null) return;
    setBusy(true); setError('');
    try {
      const page = await request<AuditPage>(`/api/audit?before_id=${older}`);
      setAudit(current => [...current, ...page.events]); setOlder(page.next_before_id);
    } catch (failure) { setError((failure as Error).message); }
    finally { setBusy(false); }
  };

  const latest = runs.at(-1);
  const unresolved = latest?.status === 'running' || latest?.status === 'interrupted';
  const canStart = Boolean(session?.agent_configured && session.grants.includes('investigate') && !latest && !busy);
  const canContinue = Boolean(session?.agent_configured && session.grants.includes('continue') && latest?.thread_id && latest.status === 'success' && dashboard?.incident.status === 'open' && !busy);
  const pending = dashboard?.proposals.find(proposal => proposal.status === 'pending');
  const recovered = Boolean(dashboard?.incident.status === 'resolved' && dashboard.service.status === 'healthy' &&
    dashboard.metrics.error_rate_pct <= dashboard.metrics.baseline_error_rate_pct &&
    dashboard.metrics.p95_latency_ms <= dashboard.metrics.baseline_p95_latency_ms);

  return <main className="reviewer-shell">
    <header className="reviewer-header"><div><span className="wordmark">cloudpilot<span>.ai</span></span><span className="header-divider"/> Supervised reviewer mode</div><span className="synthetic-badge">SYNTHETIC INFRASTRUCTURE</span></header>
    {!unlocked ? <section className="login-card"><div className="eyebrow">PRIVATE SESSION</div><h1>Investigate a fresh incident</h1><p>Enter the reviewer credential supplied by the owner. It stays in this browser tab’s memory. Cominty execution requires a separate, one-use owner authorization for each message.</p><label htmlFor="reviewer-token">Reviewer credential</label><div className="login-row"><input id="reviewer-token" type="password" autoComplete="off" value={token} onChange={event => setToken(event.target.value)}/><button onClick={() => void unlock()} disabled={!token || busy}>{busy ? 'Checking…' : 'Open session'}</button></div>{error && <p role="alert" className="error">{error}</p>}</section> : <>
      <section className="session-head"><div><div className="eyebrow">SESSION {session?.id}</div><h1>{dashboard?.incident.title}</h1><p>Incident {session?.incident_id} · Expires {session && format(session.expires_at)} · All telemetry and service changes are simulated SQLite data.</p></div><button className="secondary" disabled={busy} onClick={() => void refresh().catch(failure => setError((failure as Error).message))}>Refresh evidence</button></section>
      {error && <div role="alert" className="error-banner">{error}</div>}
      {unresolved && <div role="alert" className="stop-banner"><strong>Execution status unresolved.</strong> Preserve this session and reconcile the Cominty thread before the owner issues another grant or approves a rollback.</div>}
      <div className="metric-grid"><div><span>Incident</span><strong>{dashboard?.incident.status}</strong><small>Detected {dashboard && format(dashboard.incident.detected_at)}</small></div><div><span>Service</span><strong>{dashboard?.service.status}</strong><small>{dashboard?.service.name}</small></div><div><span>Error rate</span><strong>{dashboard?.metrics.error_rate_pct}%</strong><small>Baseline {dashboard?.metrics.baseline_error_rate_pct}%</small></div><div><span>P95 latency</span><strong>{dashboard?.metrics.p95_latency_ms} ms</strong><small>Baseline {dashboard?.metrics.baseline_p95_latency_ms} ms</small></div><div><span>Release</span><strong>{dashboard?.service.release}</strong><small>Simulated checkout-api</small></div></div>
      <div className="reviewer-grid"><section className="reviewer-panel"><div className="panel-heading"><div><div className="eyebrow">READ THE SOURCE RECORDS</div><h2>Incident evidence</h2></div></div><h3>Deployment history</h3><ul className="record-list">{dashboard?.deployments.map(deployment => <li key={deployment.id}><strong>{deployment.version} {deployment.is_stable ? '· known stable' : '· current candidate'}</strong><span>{deployment.change_description}</span><small>{format(deployment.deployed_at)}</small></li>)}</ul><h3>Application logs</h3><ul className="record-list">{dashboard?.logs.map(log => <li key={log.id}><strong>{log.severity.toUpperCase()} · log {log.id}</strong><span>{log.message}</span><small>{format(log.at)}</small></li>)}</ul></section>
      <section className="reviewer-panel"><div className="eyebrow">DETERMINISTIC SERVER POLICY</div><h2>{recovered ? 'Simulated recovery' : 'Remediation assessment'}</h2><p className={`policy-status ${recovered || assessment?.status === 'supported' ? 'supported' : ''}`}>{recovered ? 'Verified against fixture baseline' : assessment?.status.replaceAll('_',' ')}</p><p>{recovered ? 'The incident is resolved in SQLite. Current error rate and p95 latency are at or below the synthetic baseline; no further rollback is eligible.' : assessment?.reason}</p>{!recovered && <><h3>Evidence references</h3><ul className="compact-list">{assessment?.evidence_refs.map(ref => <li key={ref}>{ref}</li>)}</ul>{Boolean(assessment?.missing_evidence.length) && <><h3>Missing evidence</h3><ul className="compact-list">{assessment?.missing_evidence.map(item => <li key={item}>{item}</li>)}</ul></>}</>}<p className="note">The policy checks whether a rollback proposal is supported. It does not prove root cause.</p></section></div>
      <section className="reviewer-panel action-section"><div><div className="eyebrow">REAL COMINTY RUNTIME WHEN AUTHORIZED</div><h2>Agent investigation</h2><p>Each owner-issued grant authorizes one message, not a monetary maximum. No agent request starts from opening or refreshing this page.</p><p className="note">{session?.agent_configured ? 'SDK credentials are configured; MCP connectivity has not been checked in this session.' : 'Cominty credentials are absent; this is an offline evidence view.'}</p><p className="grant-state">Available grants: {session?.grants.length ? session.grants.join(', ') : 'none · ask the owner to authorize the next message'}</p></div><div className="action-buttons"><button disabled={!canStart} onClick={() => start()}>Start investigation</button><button disabled={!canContinue} onClick={() => start(latest?.thread_id || undefined)}>Continue same thread</button></div></section>
      {pending && <section className="reviewer-panel proposal-panel"><div className="eyebrow">HUMAN DECISION · SIMULATED ACTION</div><h2>Rollback proposal pending</h2><p><strong>{pending.target_release}</strong> · proposed by {pending.created_by}</p><p>{pending.reason}</p><p className="note">Approval is recorded by this authenticated reviewer. The agent cannot approve itself. Execution requires a separately authorized continuation and the server rechecks the policy.</p><div className="action-buttons"><button className="secondary" disabled={busy} onClick={() => decide(pending,false)}>Reject</button><button disabled={busy || unresolved || assessment?.status !== 'supported'} onClick={() => decide(pending,true)}>Approve rollback</button></div></section>}
      {dashboard?.proposals.filter(proposal => proposal.status !== 'pending').map(proposal => <section className="reviewer-panel decision-panel" key={proposal.id}><strong>Rollback proposal {proposal.id}: {proposal.status}</strong><p>Target {proposal.target_release} · {proposal.reason}</p></section>)}
      <section className="reviewer-panel"><div className="eyebrow">SDK TRACE AND STORED RESULT</div><h2>Agent runs</h2>{runs.length === 0 && <p>No Cominty message has run in this session.</p>}{runs.map(run => <article className="run-card" key={run.id}><h3>{run.kind === 'investigate' ? 'Investigation' : 'Continuation'} · {run.status}</h3><p>Sandbox outcome: <strong>{run.outcome || 'unverified'}</strong></p>{run.error && <p className="error">Error class: {run.error}</p>}<p className="note">Thread {run.thread_id || 'not received'} · Message {run.message_id || 'not received'}</p>{run.summary && <p className="agent-report">{run.summary}</p>}{run.trace.length > 0 && <ol className="trace-list">{run.trace.map((entry,index) => <li key={`${run.id}-${index}`}><strong>{entry.name || entry.description || entry.kind}</strong> · {entry.status}{entry.detail && <details><summary>View step detail</summary><pre>{entry.detail}</pre></details>}</li>)}</ol>}{run.cost && <p className="note">SDK cost field {run.cost.total} {run.cost.currency || '(currency unreported)'} · {run.cost.input_tokens} input and {run.cost.output_tokens} output tokens</p>}</article>)}</section>
      <section className="reviewer-panel"><div className="eyebrow">SERVER-SIDE MCP AND DECISION RECORDS</div><h2>Complete audit</h2><p className="note">SDK parent steps can omit nested MCP calls. These stored tool-call rows show what reached CloudPilot; infrastructure measurements remain synthetic.</p><ol className="audit-list">{audit.map(event => <li key={event.id}><span>#{event.id} · {format(event.at)}</span><strong>{event.action.replaceAll('_',' ')}</strong><span>{event.actor}{event.principal ? ` · ${event.principal}` : ''}{event.run_id ? ` · run ${event.run_id}` : ''}</span><small>{event.detail}</small></li>)}</ol>{older !== null && <button className="secondary" disabled={busy} onClick={() => void loadOlder()}>Load older events</button>}</section>
      <footer>CloudPilot Investigator · Fresh synthetic incident · Real Cominty agent execution only after owner authorization</footer>
    </>}
  </main>;
}
