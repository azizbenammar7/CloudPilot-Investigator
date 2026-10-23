import {useEffect, useState} from 'react';
import {Activity, ArrowRight, BadgeCheck, Bell, CheckCircle2, ChevronRight, CircleHelp, Clock3, Cloud, Code2, Database, GitBranch, KeyRound, LockKeyhole, Play, RotateCcw, Search, Shield, ShieldCheck, Terminal, TriangleAlert, Workflow, XCircle} from 'lucide-react';

type Incident={id:string,title:string,status:string,started_at:string,detected_at:string|null};
type Service={id:string,name:string,release:string,status:string,error_rate:number,p95_ms:number};
type Proposal={id:string,incident_id:string,target_release:string,reason:string,status:string,created_at:string,created_by:string};
type Log={at:string|null,severity:string,message:string};
type Deployment={version:string,deployed_at:string,change_description:string,is_stable:number};
type Audit={id:number,at:string,actor:string,action:string,detail:string};
type Dashboard={incident:Incident,service:Service,metrics:{error_rate_pct:number,p95_latency_ms:number,baseline_error_rate_pct:number,baseline_p95_latency_ms:number},proposals:Proposal[],logs:Log[],deployments:Deployment[],audit:Audit[],latest_run:AgentRun|null};
type Trace={kind:string,name?:string,status?:string,description?:string,detail?:string};
type Result={thread_id:string,summary:string,trace:Trace[],source:string};
type AgentRun={thread_id:string|null,kind:string,status:string,summary:string,trace:Trace[],error:string|null};
const API=(import.meta.env.VITE_API_URL||'').replace(/\/$/,'');
async function api(path:string, init:RequestInit={}):Promise<any>{
  const res=await fetch(API+path,init);
  if(!res.ok){const data=await res.json().catch(()=>({}));throw new Error(data.detail||`HTTP ${res.status}`)}
  return res.json();
}
const statusLabel=(s:string)=>s==='healthy'?'Healthy':s==='degraded'?'Degraded':s;
const ms=(v:number)=>`${v.toLocaleString()} ms`;
function Metric({label,value,hint,tone}:{label:string,value:string,hint:string,tone?:string}){
  return <div className="metric"><div className="metric-label">{label}</div><div className={'metric-value '+(tone||'')}>{value}</div><div className="metric-hint">{hint}</div></div>;
}
export default function App(){
  const [data,setData]=useState<Dashboard|null>(null);
  const [token,setToken]=useState('');
  const [thread,setThread]=useState<string|null>(null);
  const [result,setResult]=useState<Result|null>(null);
  const [busy,setBusy]=useState('');
  const [error,setError]=useState('');
  const [tab,setTab]=useState<'activity'|'evidence'|'deployment'>('activity');
  const [agentConnected,setAgentConnected]=useState(false);
  const [lastUpdate,setLastUpdate]=useState('');

  const refresh=async()=>{
    const [d,h]=await Promise.all([api('/api/dashboard'),api('/api/health')]);
    setData(d);setAgentConnected(Boolean(h.agent_configured));setLastUpdate(new Date().toLocaleTimeString());
    // The backend persists every agent run, so a browser refresh can resume the same Cominty thread.
    const run:AgentRun|null=d.latest_run;
    setThread(run?.thread_id??null);
    setResult(run&&run.thread_id&&run.status==='success'?{thread_id:run.thread_id,summary:run.summary,trace:run.trace,source:'cominty-managed-agent'}:null);
  };
  useEffect(()=>{refresh().catch(e=>setError(String(e.message)))},[]);
  const authorized=async(path:string,body?:unknown)=>api(path,{method:'POST',headers:{'X-Demo-Token':token,'Content-Type':'application/json'}, ...(body?{body:JSON.stringify(body)}:{})});
  const run=async(continuation=false)=>{
    setBusy(continuation?'Applying approved resolution…':'Cominty agent investigating…');setError('');
    try{
      const r:Result=await authorized(continuation&&thread?`/api/investigations/${encodeURIComponent(thread)}/continue`:'/api/investigations');
      setResult(r);setThread(r.thread_id);await refresh();setTab('activity');
    }catch(e){setError((e as Error).message)}finally{setBusy('')}
  };
  const decide=async(p:Proposal,approve:boolean)=>{
    setBusy(approve?'Recording approval…':'Rejecting proposal…');setError('');
    try{await authorized(`/api/proposals/${p.id}/decision`,{approve});await refresh();}
    catch(e){setError((e as Error).message)}finally{setBusy('')}
  };
  const reset=async()=>{
    if(!window.confirm('Reset incident sandbox? All demo approvals, proposals and audit history will be cleared.'))return;
    setBusy('Resetting sandbox…');setError('');
    try{await authorized('/api/reset');setResult(null);setThread(null);await refresh();}
    catch(e){setError((e as Error).message)}finally{setBusy('')}
  };
  const devSeed=async()=>{
    setBusy('Creating local test proposal…');setError('');
    try{await authorized('/api/test/proposal',{incident_id:'INC-1042',target_release:'v2.4.0',reason:'Local UI test only; not created by Cominty.'});await refresh();}
    catch(e){setError((e as Error).message)}finally{setBusy('')}
  };
  const healthy=data?.service.status==='healthy';
  const approved=data?.proposals.filter(p=>p.status==='approved')||[];
  const showAgent=Boolean(thread);
  return <div className="shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-icon"><Cloud size={22}/></div><div>cloudpilot<span>.ai</span><small>AGENTIC OPERATIONS</small></div></div>
      <div className="nav-kicker">WORKSPACE</div>
      <nav><div className="nav-item selected"><Activity size={18}/> Incident command <span className="nav-dot"/></div><div className="nav-item dormant"><Workflow size={18}/> Automations <span>Soon</span></div><div className="nav-item dormant"><Database size={18}/> Environments <span>1</span></div></nav>
      <div className="sidebar-bottom"><div className="sidebar-callout"><ShieldCheck size={17}/><div><b>Human-in-the-loop</b><small>No remediation without approval.</small></div></div><div className="profile"><div className="avatar">CP</div><div><b>Demo workspace</b><small>Isolated sandbox</small></div><span className="online-dot"/></div></div>
    </aside>
    <main className="main">
      <header className="topbar"><div className="breadcrumb">Workspace <ChevronRight size={14}/> <span>Incident command</span></div><div className="top-right"><span className="environment"><span className="pulse-dot"/> SANDBOX ENVIRONMENT</span><Bell size={17}/></div></header>
      <div className="content">
        <div className="eyebrow">OPERATIONS / INCIDENTS / {data?.incident.id||'INC-1042'}</div>
        <section className="hero">
          <div><div className="hero-top"><div className="hero-symbol"><Activity size={21}/></div><span className="hero-tag">LIVE OPERATIONS</span></div><h1>Incident Command Center</h1><p>Diagnose faster. Resolve with confidence. Powered by Cominty Managed Agents.</p>
          <div className="hero-actions"><button className="button primary" disabled={Boolean(busy)||healthy||!agentConnected||!token} onClick={()=>run(false)}><Play size={16} fill="currentColor"/> {busy||'Start AI investigation'} <ArrowRight size={16}/></button><button className="button secondary" disabled={Boolean(busy)||!token} onClick={reset}><RotateCcw size={15}/> Reset scenario</button></div>
          <div className="hero-note">{agentConnected?<><CheckCircle2 size={14}/> SDK credentials detected — tool connectivity still requires a live test.</>:<><CircleHelp size={14}/> Add Cominty credentials to activate investigation. UI and sandbox can be explored independently.</>}</div></div>
          <div className="hero-visual"><div className="ring ring-outer"/><div className="ring ring-inner"/><div className="hero-orb"><Activity size={36}/></div><div className="floating-note"><span className="floating-dot"/> Agent-ready infrastructure</div></div>
        </section>
        <div className="section-top"><div><div className="section-overline">REAL-TIME SNAPSHOT</div><h2>System overview</h2></div><div className="update">Updated {lastUpdate||'—'} <button onClick={()=>refresh().catch(e=>setError(e.message))}>Refresh ↻</button></div></div>
        <div className="metrics"><Metric label="Service health" value={data?statusLabel(data.service.status):'—'} hint={healthy?'All checks passing':'Action required'} tone={healthy?'good':'danger'}/><Metric label="Error rate" value={data?`${data.service.error_rate}%`:'—'} hint={healthy?'Within normal thresholds':'Above 1% threshold'} tone={healthy?'good':'danger'}/><Metric label="P95 latency" value={data?ms(data.service.p95_ms):'—'} hint={data?`24 h baseline ${ms(data.metrics.baseline_p95_latency_ms)}`:'Checkout service'}/><Metric label="Current release" value={data?.service.release||'—'} hint="checkout-api · production simulation"/></div>
        {error&&<div className="errorbox"><TriangleAlert size={18}/><span>{error}</span><button onClick={()=>setError('')}>Dismiss</button></div>}
        <div className="body-grid"><section className="panel incident-panel"><div className="panel-heading"><div><span className="section-overline">PRIMARY INCIDENT</span><h2>{data?.incident.title||'Loading incident…'}</h2></div><span className={'status-pill '+(healthy?'resolved':'critical')}>{healthy?<CheckCircle2 size={13}/>:<TriangleAlert size={13}/>} {healthy?'RESOLVED':'CRITICAL'}</span></div>
          <div className="incident-meta"><span><Code2 size={15}/> {data?.incident.id||'INC-1042'}</span><span><Cloud size={15}/> checkout-api</span><span><Clock3 size={15}/> Oct 23, 2026</span></div>
          <div className="incident-explainer"><div className="accent-line"/><div><b>{healthy?'Service restored after approved rollback.':'Checkout transactions failing after deployment.'}</b><p>{healthy?'The simulator shows the stable release restored. Review the audit trail for the actual operation.':'Production-like telemetry shows a spike in payment gateway timeouts. Let Cominty investigate the evidence before taking action.'}</p></div></div>
          <div className="subheading"><GitBranch size={16}/> Deployment trail</div>
          <div className="releases">{(data?.deployments||[]).map((d,i)=><div className="release" key={d.version}><div className={'release-icon '+(i===0?'warning':'stable')}><GitBranch size={15}/></div><div className="release-data"><b>{d.version} <span className={'tiny-pill '+(d.is_stable?'stable':'warning')}>{d.is_stable?'KNOWN GOOD':'REGRESSION CANDIDATE'}</span></b><small>{d.change_description}</small></div></div>)}</div>
        </section><section className="panel action-panel"><div className="panel-heading"><div><span className="section-overline">COMINTY MANAGED AGENT</span><h2>Agent activity</h2></div><span className={'connected '+(agentConnected?'on':'off')}><span/>{agentConnected?'CONFIGURED':'NOT CONFIGURED'}</span></div>
          <div className="agent-identity"><div className="ai-glyph"><Workflow size={21}/></div><div><b>CloudPilot Investigator</b><small>Tools · Evidence · Controlled actions</small></div></div>
          <div className="status-strip"><span className="label">RUN STATUS</span><span>{busy?'Running':result?'Run completed':healthy?'Incident resolved':'Ready to investigate'}</span></div>
          <div className="timeline">{result?.trace.length?result.trace.slice(0,8).map((t,i)=><div className="timeline-event" key={i}><div className="tl-dot"><CheckCircle2 size={13}/></div><div><b>{t.kind==='tool'?t.name:'Agent reasoning step'}</b><small>{[t.status,t.detail||t.description].filter(Boolean).join(' · ')||'Completed event'}</small></div></div>):<div className="timeline-empty"><div className="empty-symbol"><Search size={24}/></div><b>No investigation yet</b><span>Start the Cominty agent to see real tool activity and evidence here.</span></div>}</div>
          {result&&<div className="summary"><div className="summary-label">AGENT FINDINGS</div><p>{result.summary}</p><span><BadgeCheck size={14}/> {result.source}</span></div>}
          {approved.length>0&&<button className="button primary full" disabled={Boolean(busy)||!showAgent||!token} onClick={()=>run(true)}> <Play size={15}/> Continue approved agent run <ArrowRight size={15}/></button>}
          {!thread&&<p className="helper">Execution will be unavailable until you connect a Cominty agent and its MCP tools.</p>}
        </section></div>
        {data&&data.proposals.length>0&&<section className="approval-section"><div className="section-top"><div><div className="section-overline">ACTION CONTROL</div><h2>Human approval queue</h2></div><div className="security-label"><Shield size={15}/> Approval enforced server-side</div></div>
        {data.proposals.map(p=><div className="proposal" key={p.id}><div className="proposal-symbol"><RotateCcw size={20}/></div><div className="proposal-body"><b>Rollback checkout-api to {p.target_release}</b><p>{p.reason}</p><small>Proposal {p.id} · {p.status.toUpperCase()} · created by {p.created_by}</small></div><div className="proposal-actions">{p.status==='pending'?<><button className="button decline" disabled={Boolean(busy)||!token} onClick={()=>decide(p,false)}><XCircle size={15}/> Reject</button><button className="button approve" disabled={Boolean(busy)||!token} onClick={()=>decide(p,true)}><CheckCircle2 size={15}/> Approve</button></>:<span className={'status-pill '+(p.status==='rejected'?'critical':'resolved')}>{p.status}</span>}</div></div>)}</section>}
        <section className="panel evidence-panel"><div className="tabbar"><button className={tab==='activity'?'active':''} onClick={()=>setTab('activity')}><Activity size={15}/> Activity log</button><button className={tab==='evidence'?'active':''} onClick={()=>setTab('evidence')}><Terminal size={15}/> System logs</button><button className={tab==='deployment'?'active':''} onClick={()=>setTab('deployment')}><GitBranch size={15}/> Releases</button></div>
        <div className="tabcontent">{tab==='activity'?(data?.audit||[]).map(a=><div className="log-row" key={a.id}><span className="log-marker neutral"/><span className="log-main"><b>{a.action.replaceAll('_',' ')}</b><small>{a.detail} · {a.actor}</small></span><span className="log-time">{new Date(a.at).toLocaleTimeString()}</span></div>):tab==='evidence'?(data?.logs||[]).map((l,i)=><div className="log-row" key={i}><span className={'log-marker '+l.severity}/><span className="log-main"><b>{l.severity.toUpperCase()}</b><small>{l.message}</small></span>{l.at&&<span className="log-time">{new Date(l.at).toLocaleTimeString()}</span>}</div>):(data?.deployments||[]).map(d=><div className="log-row" key={d.version}><span className="log-marker neutral"/><span className="log-main"><b>{d.version}</b><small>{d.change_description}</small></span><span className="log-time">{d.deployed_at.substring(0,10)}</span></div>)}</div></section>
        <section className="access-panel"><div><div className="access-title"><LockKeyhole size={17}/> Demo access token</div><p>Required for agent runs, human approvals, and resets. Store only in memory; never commit a token to Git or embed one into public JavaScript.</p></div><div className="token-control"><KeyRound size={17}/><input aria-label="Demo access token" type="password" value={token} placeholder="Enter reviewer token" onChange={e=>setToken(e.target.value)}/><span>{token?'Entered':'Required'}</span></div></section>
        {import.meta.env.DEV&&<div className="dev-tools"><span>LOCAL UI TEST ONLY · DOES NOT USE COMINTY</span><button className="button secondary" disabled={Boolean(busy)||!token} onClick={devSeed}>Create sample proposal for interface testing</button></div>}
        <footer><span>CloudPilot AI · Recruitment POC · Simulated environment, real actions</span><span><ShieldCheck size={14}/> Human-controlled remediation</span></footer>
      </div>
    </main>
  </div>
}
