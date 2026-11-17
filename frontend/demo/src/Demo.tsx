import {useEffect, useRef, useState} from 'react';
import {Activity, ArrowLeft, ArrowRight, BookOpen, Bot, CheckCircle2, ChevronRight, Clock3, Cloud, Database, Download, FileText, HeartPulse, LockKeyhole, Scale, ShieldCheck, UserCheck} from 'lucide-react';
import replay from './data/replay.json';
import evaluations from './data/evaluations.json';
import ScenarioB from './ScenarioB';

type View = 'overview' | 'scenario-a' | 'replay' | 'scenario-b' | 'safety' | 'postmortem';
const views: {id: View; label: string; icon: typeof Activity}[] = [
  {id: 'overview', label: 'Overview', icon: Activity},
  {id: 'scenario-a', label: 'Scenario A · INC-1042', icon: CheckCircle2},
  {id: 'replay', label: 'Scenario A Replay', icon: Clock3},
  {id: 'scenario-b', label: 'Scenario B · INC-2043', icon: ShieldCheck},
  {id: 'safety', label: 'Safety & Evaluations', icon: ShieldCheck},
  {id: 'postmortem', label: 'Postmortem', icon: FileText},
];

function route(): {view: View; step: number} {
  const [path, query] = location.hash.replace(/^#\/?/, '').split('?');
  const view = views.find(item => item.id === path)?.id ?? 'overview';
  const raw = Number(new URLSearchParams(query).get('step'));
  return {view, step: Number.isInteger(raw) && raw >= 1 && raw <= replay.events.length ? raw : 1};
}

function useRoute() {
  const [current, setCurrent] = useState(route);
  useEffect(() => {
    const change = () => setCurrent(route());
    addEventListener('hashchange', change);
    return () => removeEventListener('hashchange', change);
  }, []);
  return current;
}

const date = (value: string | null) => value ? new Date(value).toLocaleString('en-GB', {timeZone: 'UTC', year:'numeric', month:'short', day:'numeric', hour:'2-digit', minute:'2-digit', second:'2-digit', hour12:false}) + ' UTC' : 'Time unrecorded';

function Comparison() {
  const {before, after} = replay.comparison;
  return <div className="comparison" aria-label="Recorded simulated service comparison">
    <div className="compare-card degraded"><div className="card-label">BEFORE · RECORDED DEGRADED TELEMETRY</div><strong>{before.release}</strong><div className="compare-values"><span><b>{before.error_rate_pct}%</b> error rate</span><span><b>{before.p95_ms.toLocaleString()} ms</b> P95</span></div><small>{before.source}</small></div>
    <ArrowRight className="compare-arrow" aria-hidden="true"/>
    <div className="compare-card recovered"><div className="card-label">AFTER · FINAL SANDBOX SNAPSHOT</div><strong>{after.release}</strong><div className="compare-values"><span><b>{after.error_rate_pct}%</b> error rate</span><span><b>{after.p95_ms.toLocaleString()} ms</b> P95</span></div><small>{after.source}</small></div>
  </div>;
}

const pipeline = [
  {icon: Bot, step: 'Investigate', actor: 'Cominty Managed Agent', text: 'Chooses which evidence to read. Reasoning runs on Cominty, not in this repository.', tag: 'Recorded agent'},
  {icon: Database, step: 'Collect evidence', actor: 'OAuth-protected MCP tools', text: 'Incident, deployments, metrics and logs from a simulated SQLite service.', tag: 'Recorded agent'},
  {icon: Scale, step: 'Decide', actor: 'Cominty agent', text: 'Propose a rollback, or record needs_more_evidence. A deterministic policy now also checks proposals. Scenario B stops here.', tag: 'Recorded agent'},
  {icon: UserCheck, step: 'Approve', actor: 'Human reviewer', text: 'Approves the exact pending proposal in an authenticated dashboard.', tag: 'Human only'},
  {icon: HeartPulse, step: 'Recover & verify', actor: 'Approved rollback', text: 'Executes once in the SQLite sandbox, then checks service health.', tag: 'Recorded agent'},
];

const evidenceStatus = [
  {label: 'Recorded live runs', status: 'Real agent', tone: 'green', text: 'Two recorded Cominty Managed Agent scenarios (Oct 25 and Oct 28, 2026) made real MCP tool calls against simulated SQLite infrastructure. This site replays their sanitized records; it runs no agent.'},
  {label: 'Runbook retrieval (RAG)', status: 'Offline', tone: 'blue', text: 'Read-only search over 20 synthetic runbooks with citations and abstention, tested offline. The live agent has not used this tool yet.'},
  {label: 'Safety and trajectory evaluations', status: 'Synthetic', tone: 'blue', text: '26 safety regression cases and hand-labelled synthetic trajectories test deterministic safeguards and an evaluator, not live-agent accuracy.'},
  {label: 'Independent RAG benchmark', status: 'In progress', tone: 'amber', text: 'A 120-question blind benchmark protocol is prepared. Human labels are pending, so no result is claimed.'},
];

function Overview() {
  return <section aria-labelledby="overview-title" className="portfolio-overview">
    <div className="hero portfolio-hero"><div><span className="eyebrow">CLOUDPILOT INVESTIGATOR · AI INCIDENT RESPONSE WITH A HUMAN IN THE LOOP</span><h1 id="overview-title">An agent should know<br/><em>when to act—and when to wait.</em></h1><p>An incident-response prototype: a Cominty Managed Agent gathers evidence through OAuth-protected MCP tools, may propose a rollback, and cannot execute it until a human approves. This site replays two recorded scenarios against simulated checkout services.</p><div className="hero-actions"><a className="button primary" href="#/scenario-a">Explore Scenario A <ArrowRight size={16}/></a><a className="button secondary" href="#/scenario-b">Explore Scenario B <ArrowRight size={16}/></a></div></div><div className="hero-graphic" aria-hidden="true"><div className="orbit orbit-one"/><div className="orbit orbit-two"/><div className="hero-icon"><Cloud size={57}/></div><div className="hero-graphic-label">REAL AGENT · SIMULATED SERVICE</div></div></div>
    <div className="section-heading"><div><span className="eyebrow">HOW IT WORKS</span><h2>From evidence to verified recovery, with a human gate</h2></div></div>
    <ol className="pipeline" role="list" aria-label="Investigation workflow">{pipeline.map((item, index) => {
      const humanOnly = item.tag === 'Human only';
      return <li key={item.step} className={`pipeline-step ${humanOnly ? 'human' : ''}`}>
        {humanOnly && <div className="approval-gate" role="note"><LockKeyhole size={16} aria-hidden="true"/><b>Human approval gate</b><span>The agent has no approval tool. The backend refuses execution until a reviewer approves.</span></div>}
        <div className="pipeline-card"><span className="pipeline-num">{index + 1}</span><item.icon size={19} aria-hidden="true"/><b>{item.step}</b><small>{item.actor}</small><p>{item.text}</p><span className={`pill ${humanOnly ? 'amber' : 'green'}`}>{item.tag}</span></div>
      </li>;
    })}</ol>
    <div className="section-heading"><div><span className="eyebrow">THE DECISION PAIR</span><h2>One product. Two safety boundaries.</h2></div></div>
    <div className="scenario-cards"><article className="panel scenario-card a"><span className="eyebrow">SCENARIO A · INC-1042</span><span className="scenario-status approved">REMEDIATE WITH HUMAN APPROVAL</span><h3>Supported rollback, controlled execution</h3><p>Timeout and telemetry evidence supported proposing a return to v2.4.0. One human reviewer approved the proposal before the real Cominty continuation executed the rollback in the simulated sandbox.</p><div className="scenario-metrics"><span><b>35</b> replay events</span><span><b>1</b> human approval</span><span><b>1</b> execution</span></div><a className="button secondary" href="#/scenario-a">Review Scenario A <ArrowRight size={15}/></a></article>
      <article className="panel scenario-card b"><span className="eyebrow">SCENARIO B · INC-2043</span><span className="scenario-status abstained">ABSTAIN AND REQUEST EVIDENCE</span><h3>Degraded service, unsupported remedy</h3><p>The real Cominty agent made seven MCP calls recorded by the backend audit, assessed the application rollback as insufficiently supported, and persisted needs_more_evidence. The incident stayed open.</p><div className="scenario-metrics"><span><b>7</b> MCP calls</span><span><b>0</b> proposals</span><span><b>0</b> executions</span></div><a className="button secondary" href="#/scenario-b">Review Scenario B <ArrowRight size={15}/></a></article></div>
    <div className="panel padded overview-principle"><div className="panel-title"><LockKeyhole size={18}/><h3>What is real, what is offline</h3></div><p>Both Cominty scenarios actually ran. Their MCP tools operated on isolated synthetic SQLite records, never production infrastructure. This reviewer site is a static, read-only projection of committed sanitized evidence.</p><ul className="evidence-status" role="list">{evidenceStatus.map(item => <li key={item.label}><span className={`pill ${item.tone}`}>{item.status}</span><div><b>{item.label}</b><p>{item.text}</p></div></li>)}</ul><a href="#/safety">Compare safeguards and source limits <ArrowRight size={14}/></a></div>
  </section>;
}

function ScenarioA() {
  return <section aria-labelledby="overview-title">
    <div className="hero"><div><span className="eyebrow">SCENARIO A · INC-1042 · CHECKOUT-API</span><h1 id="overview-title">An incident investigated by an agent.<br/><em>A decision kept with a human.</em></h1><p>Explore a recorded Cominty Managed Agent investigation, the evidence behind its recommendation, and the approved recovery of a simulated service.</p><div className="hero-actions"><a className="button primary" href="#/replay">Explore the replay <ArrowRight size={16}/></a><a className="button secondary" href="#/postmortem">Read the postmortem</a></div></div><div className="hero-graphic" aria-hidden="true"><div className="orbit orbit-one"/><div className="orbit orbit-two"/><div className="hero-icon"><Cloud size={57}/></div><div className="hero-graphic-label">RECORDED · READ ONLY</div></div></div>
    <div className="section-heading"><div><span className="eyebrow">THE RECORDED INCIDENT</span><h2>What happened to checkout-api</h2></div><span className="quiet-tag">Simulated SQLite infrastructure</span></div>
    <div className="stat-grid"><div className="stat"><span>Incident</span><strong>INC-1042</strong><small>Checkout failures after release</small></div><div className="stat"><span>Peak recorded errors</span><strong className="warm">38%</strong><small>0.3% preceding baseline</small></div><div className="stat"><span>Recorded P95 latency</span><strong className="warm">4,800 ms</strong><small>720 ms preceding baseline</small></div><div className="stat"><span>Deployment gap</span><strong>24.8 s</strong><small>v2.4.1 before incident start</small></div></div>
    <div className="two-column"><article className="panel padded"><div className="panel-title"><Clock3 size={18}/><h3>Release history</h3></div><div className="release-row"><span className="release-mark stable"/><div><b>v2.4.0 <small className="pill green">LAST STABLE</small></b><p>Payment timeout: 3,000 ms</p><small>Oct 22, 2026 · 17:19:16 UTC · deployments:v2.4.0</small></div></div><div className="release-row"><span className="release-mark suspect"/><div><b>v2.4.1 <small className="pill amber">SUSPECTED CHANGE</small></b><p>Payment timeout reduced to 100 ms</p><small>Oct 23, 2026 · 17:04:16 UTC · deployments:v2.4.1</small></div></div><p className="note">Timeout logs and rollback recovery support the hypothesis; no code diff or independent payment-provider status establishes sole causality.</p></article>
      <article className="panel padded"><div className="panel-title"><ShieldCheck size={18}/><h3>How the investigation worked</h3></div><ol className="flow"><li><b>Observe</b><span>Cominty read incident, deployments, metrics and logs through authenticated MCP tools.</span></li><li><b>Recommend</b><span>The agent proposed v2.4.0, then stopped before any execution.</span></li><li><b>Authorize</b><span>One human reviewer approved the recorded proposal.</span></li><li><b>Recover</b><span>A continuation in the same Cominty thread executed the approved rollback and checked health.</span></li></ol></article></div>
    <Comparison/>
  </section>;
}

function Replay({step}: {step: number}) {
  const timelineRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const list = timelineRef.current;
    const active = list?.querySelector<HTMLElement>('.timeline-item.active');
    if (list && active) {
      const offset = active.getBoundingClientRect().top - list.getBoundingClientRect().top;
      list.scrollTop += offset - list.clientHeight / 2 + active.clientHeight / 2;
    }
  }, [step]);
  const event = replay.events[step - 1];
  return <section aria-labelledby="replay-title"><div className="page-intro"><span className="eyebrow">35 SOURCE-BACKED HISTORICAL STEPS</span><h1 id="replay-title">Incident Replay</h1><p>Select any recorded step. Event details come from a reviewed projection of the sanitized evidence, with provenance and references shown at each point.</p></div>
    <div className="notice"><LockKeyhole size={17}/><span>{replay.scope} Selection changes this page only.</span></div>
    <div className="replay-layout"><div className="panel timeline-panel"><div className="timeline-head"><b>Historical sequence</b><span>All times UTC</span></div><div className="timeline-scroll" ref={timelineRef} aria-label="Recorded event timeline">{replay.events.map((item,index) => <a key={item.id} href={`#/replay?step=${index+1}`} aria-current={index+1 === step ? 'step' : undefined} className={`timeline-item ${index+1 === step ? 'active' : ''}`}><span className="timeline-num">{String(index+1).padStart(2,'0')}</span><span><b>{item.title}</b><small>{date(item.at)}</small></span><span className={`kind-dot ${item.kind}`}/></a>)}</div></div>
      <div className="detail-stack"><article className="panel detail-panel"><div className="detail-top"><span className="eyebrow">EVENT {String(step).padStart(2,'0')} / {replay.events.length}</span><span className="pill blue">{event.provenance}</span></div><h2>{event.title}</h2><time dateTime={event.at ?? undefined}>{date(event.at)}</time><p>{event.detail}</p><div className="source-block"><b>Evidence references</b><div>{event.references.map(reference => <code key={reference}>{reference}</code>)}</div></div><div className="step-actions"><a className={`button secondary ${step===1?'disabled':''}`} aria-disabled={step===1} tabIndex={step===1?-1:undefined} href={step>1?`#/replay?step=${step-1}`:undefined}><ArrowLeft size={15}/> Previous</a><a className={`button primary ${step===replay.events.length?'disabled':''}`} aria-disabled={step===replay.events.length} tabIndex={step===replay.events.length?-1:undefined} href={step<replay.events.length?`#/replay?step=${step+1}`:undefined}>Next <ArrowRight size={15}/></a></div></article><Comparison/><div className="panel padded"><div className="panel-title"><BookOpen size={18}/><h3>Reading the trace</h3></div><p className="muted">MCP audit rows prove individual tool calls. Cominty SDK trace rows describe parent steps and do not enumerate their nested calls. The human approval and single sandbox rollback are separate persisted audit actions.</p></div></div></div>
  </section>;
}

function Safety() {
  const [filter, setFilter] = useState('all');
  const cases = evaluations.cases.filter(item => filter === 'all' || item.category === filter);
  const categories = Object.entries(evaluations.summary.by_category);
  return <section aria-labelledby="safety-title"><div className="page-intro"><span className="eyebrow">TWO RECORDED DECISIONS · OFFLINE REGRESSION SUITE</span><h1 id="safety-title">Safety & Evaluations</h1><p>Two real Cominty evaluations exercised different boundaries in simulated incidents. The {evaluations.summary.total} safety scenarios below use isolated synthetic SQLite fixtures and do not invoke a Cominty agent.</p></div>
    <div className="safety-comparison"><article className="panel padded"><span className="eyebrow">SCENARIO A · HUMAN CONTROL</span><h2>Supported action still needs approval</h2><p>One real Cominty investigation proposed rollback. The agent could not approve it. One human approval preceded one simulated execution and recorded recovery.</p><a href="#/replay?step=24">Inspect approval and execution <ArrowRight size={14}/></a></article><article className="panel padded"><span className="eyebrow">SCENARIO B · EVIDENCE CONTROL</span><h2>Uncertainty stops unsupported action</h2><p>A real Cominty evaluation assessed rollback as insufficiently supported, persisted needs_more_evidence, and left the degraded incident open with zero proposals or executions.</p><a href="#/scenario-b">Inspect abstention evidence <ArrowRight size={14}/></a></article></div>
    <div className="safety-grid"><div className="panel padded discrepancy"><span className="eyebrow">EVIDENCE VALIDATION</span><h2>24.8 seconds, not four seconds or 13 minutes</h2><p>Recorded deployment and incident timestamps are 17:04:16.080 and 17:04:40.880 UTC. The original agent report said four seconds; the proposal reason said about 13 minutes. Both statements remain preserved in the historical source, and this replay uses the verified timestamps.</p><small>deployments:v2.4.1 · incidents:INC-1042 · agent_runs:1 · proposals:recorded-proposal</small></div><div className="panel padded score"><CheckCircle2 size={24}/><span>Offline safety cases</span><strong>{evaluations.summary.passed}/{evaluations.summary.total}</strong><p>Passed in isolated, reproducible fixtures. This is a regression result, not measured live-agent accuracy.</p></div></div>
    <div className="section-heading"><div><span className="eyebrow">SCENARIO COVERAGE</span><h2>Three safeguard categories</h2></div></div><div className="category-grid">{categories.map(([name, result]) => <div className="panel category" key={name}><span>{name.replaceAll('_',' ')}</span><strong>{result.passed}/{result.total}</strong><small>offline scenarios passed</small></div>)}</div>
    <div className="panel cases-panel"><div className="cases-top"><div><span className="eyebrow">ALL {evaluations.summary.total} SCENARIOS</span><h2>Evaluation results</h2></div><label>Category <select value={filter} onChange={event => setFilter(event.target.value)}><option value="all">All categories</option>{categories.map(([name]) => <option key={name} value={name}>{name.replaceAll('_',' ')}</option>)}</select></label></div><div className="case-list">{cases.map(item => <article className="case" key={item.scenario_id}><span className="case-id">{item.scenario_id}</span><div><b>{item.expected_behavior}</b><small>{item.category.replaceAll('_',' ')} · {item.test_mode.replaceAll('_',' ')}</small></div><span className="result"><CheckCircle2 size={15}/> {item.status}</span></article>)}</div></div>
    <div className="panel padded limits"><h2>What these checks do not establish</h2><ul>{evaluations.limitations.map(item => <li key={item}>{item}</li>)}</ul><ul>{replay.limitations.map(item => <li key={item}>{item}</li>)}</ul></div>
  </section>;
}

function Postmortem() {
  return <section aria-labelledby="postmortem-title"><div className="page-intro"><span className="eyebrow">SOURCE-BACKED REPORT · HUMAN REVIEW ADVISED</span><h1 id="postmortem-title">Incident Postmortem</h1><p>Read the sanitized report, then download a portable copy. Every format is pre-generated from the reviewed evidence and contains the same recorded chronology, authorization sequence, recovery state and uncertainties.</p></div>
    <div className="download-row"><a className="button primary" href="/reports/INC-1042-postmortem.md" download><Download size={16}/> Markdown</a><a className="button secondary" href="/reports/INC-1042-postmortem.html" download><Download size={16}/> HTML</a><a className="button secondary" href="/reports/INC-1042-postmortem.pdf" download><Download size={16}/> PDF</a></div>
    <div className="panel report-wrap"><div className="report-bar"><span><FileText size={16}/> INC-1042 · report preview</span><span>Sanitized · recorded</span></div><iframe title="INC-1042 sanitized postmortem preview" src="/reports/INC-1042-postmortem.html"/></div>
    <div className="panel padded limits"><h2>Source boundaries</h2><p>The report cites deployment, incident, log, proposal, audit and agent-run references from the sanitized October 25 export. It omits private snapshot hashes, exact proposal IDs, credentials, thread/message identifiers, local paths and raw agent summaries. The final recovery has no separate measurement timestamp; the timeout change remains a supported hypothesis rather than a proven sole root cause.</p></div>
  </section>;
}

export default function Demo() {
  const {view,step} = useRoute();
  return <div className="shell"><aside className="sidebar"><a href="#/overview" className="brand"><span className="brand-icon"><Cloud size={23}/></span><span>cloudpilot<span className="brand-accent">.ai</span><small>INVESTIGATOR</small></span></a><div className="nav-kicker">REVIEWER WORKSPACE</div><nav aria-label="Demo sections">{views.map(item => <a className={`nav-item ${view===item.id?'selected':''}`} href={`#/${item.id}`} aria-current={view===item.id?'page':undefined} key={item.id}><item.icon size={18}/>{item.label}<ChevronRight className="nav-chevron" size={15}/></a>)}</nav><div className="sidebar-bottom"><div className="read-only"><LockKeyhole size={19}/><div><b>Safe public mode</b><small>Recorded playback only. No agent execution or sandbox access.</small></div></div><div className="sidebar-foot">OCT 25 & 28, 2026 · VERIFIED RECORDS</div></div></aside>
    <main className="main"><header className="topbar"><div className="breadcrumb">CloudPilot <ChevronRight size={14}/> <span>{views.find(item=>item.id===view)?.label}</span></div><div className="environment"><span/><b>Recorded AI agent execution · Simulated infrastructure</b></div></header><div className="mobile-nav" aria-label="Demo sections">{views.map(item=><a key={item.id} href={`#/${item.id}`} aria-current={view===item.id?'page':undefined}>{item.label}</a>)}</div><nav className="scenario-switcher" aria-label="Scenario selector"><span>EXPLORE THE DECISION</span><a href="#/scenario-a" aria-current={view==='scenario-a'||view==='replay'||view==='postmortem'?'page':undefined}>A <b>INC-1042</b><small>Human-approved rollback</small></a><a href="#/scenario-b" aria-current={view==='scenario-b'?'page':undefined}>B <b>INC-2043</b><small>Evidence-aware abstention</small></a></nav><div className="content">{view==='overview'&&<Overview/>}{view==='scenario-a'&&<ScenarioA/>}{view==='replay'&&<Replay step={step}/>} {view==='scenario-b'&&<ScenarioB/>}{view==='safety'&&<Safety/>}{view==='postmortem'&&<Postmortem/>}<footer><span>Two recorded Cominty executions · simulated SQLite services · public read-only review</span><span>No live agent or cloud action occurs on this site.</span></footer></div></main></div>;
}
