import React, {useMemo, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Activity, ArrowUpRight, CircleAlert, CircleCheck, Clock3, Database, GitBranch,
  LockKeyhole, Search, ShieldCheck, Workflow} from 'lucide-react';
import './style.css';

type Association = {kind: string; run_id?: number; audit_event_id?: number; target_span_id?: string; reason?: string};
type Span = {name: string; lane: string; trace_id: string; span_id: string; parent_span_id: string | null;
  clock_domain: string | null; start_offset_ms: number | null; end_offset_ms: number | null;
  duration_ms: number | null; status: string; attributes: Record<string, string | number>; associations: Association[]};
type Run = {id: number; kind: string; status: string; outcome: string; cost: Record<string, string | number>};
type Audit = {id: number; action: string; run_id: number | null; confidence: string;
  tool_name?: string; proposal_label?: string; proposal_confidence?: string};
type Projection = {schema_version: number; mode: string; reviewer_scoped: boolean; runs: Run[];
  spans: Span[]; audit_events: Audit[]; proposals: {label: string; status: string; origin: string}[];
  summary: {span_count: number; audit_count: number; error_spans: number; interrupted_runs: number}; limits: string[]};

function readProjection(): Projection {
  const encoded = document.getElementById('trace-snapshot')?.textContent;
  if (!encoded) throw new Error('No local trace snapshot was provided. Launch with the local explorer script.');
  return JSON.parse(atob(encoded)) as Projection;
}

const data = readProjection();
const pretty = (value: string) => value.replaceAll('.', ' / ').replaceAll('_', ' ');
const ms = (value: number | null) => value === null ? 'Unknown' : `${value.toFixed(3)} ms`;
const shortId = (value: string) => `${value.slice(0, 8)}…${value.slice(-4)}`;
const confidenceLabel: Record<string, string> = {
  verified_local_parent_child: 'Verified local parent',
  verified_application_identity: 'Verified local identity',
  best_effort_run_window: 'Best-effort run window',
  uncorrelated: 'Uncorrelated',
};

function SpanCard({span, range, selectedRun}: {span: Span; range: [number, number] | null; selectedRun: number | 'all'}) {
  const attrs = span.attributes;
  const runLink = span.associations.find(a => typeof a.run_id === 'number' &&
    (selectedRun === 'all' || a.run_id === selectedRun));
  const confidence = (selectedRun !== 'all' && !runLink ? {kind: 'uncorrelated'} : null) ??
    span.associations.find(a => a.kind === 'best_effort_run_window') ??
    span.associations.find(a => a.kind === 'verified_application_identity') ??
    span.associations.find(a => a.kind === 'verified_local_parent_child') ??
    span.associations.find(a => a.kind === 'uncorrelated');
  const width = range && span.start_offset_ms !== null && span.end_offset_ms !== null
    ? Math.max(1.5, ((span.end_offset_ms - span.start_offset_ms) / Math.max(0.001, range[1] - range[0])) * 100) : null;
  const left = range && span.start_offset_ms !== null
    ? ((span.start_offset_ms - range[0]) / Math.max(0.001, range[1] - range[0])) * 100 : 0;
  return <article className={`span-card ${span.status === 'ERROR' ? 'is-error' : ''}`}>
    <div className="span-head">
      <span className="span-icon">{span.status === 'ERROR' ? <CircleAlert size={16}/> : <Activity size={16}/>}</span>
      <div className="span-title"><strong>{pretty(span.name)}</strong>
        <span>{attrs.tool_name ? `Tool · ${pretty(String(attrs.tool_name))}` : attrs.decision ? `Policy · ${pretty(String(attrs.decision))}` :
          attrs.outcome ? `Outcome · ${pretty(String(attrs.outcome))}` : 'Local operation'}</span></div>
      <span className={`status ${span.status === 'ERROR' ? 'bad' : 'good'}`}>{span.status}</span>
      <b className="duration">{ms(span.duration_ms)}</b>
    </div>
    {range && width !== null ? <div className="bar-track" role="img" aria-label={`Measured offset ${ms(span.start_offset_ms)}; duration ${ms(span.duration_ms)}`}>
      <div className={`bar ${span.status === 'ERROR' ? 'bar-error' : ''}`} style={{left: `${left}%`, width: `${width}%`}} /></div> :
      <div className="duration-only">Duration only · temporal position unavailable</div>}
    <div className="span-meta"><span>Trace {shortId(span.trace_id)}</span>
      {runLink ? <span>Run #{runLink.run_id}</span> : null}
      {typeof attrs.missing_count === 'number' ? <span>{attrs.missing_count} missing evidence item{attrs.missing_count === 1 ? '' : 's'}</span> : null}
      {typeof attrs.evidence_count === 'number' ? <span>{attrs.evidence_count} evidence reference{attrs.evidence_count === 1 ? '' : 's'}</span> : null}
      {confidence ? <span className="confidence">{selectedRun !== 'all' && !runLink ? 'Uncorrelated to selected run' : confidenceLabel[confidence.kind] ?? 'Uncorrelated'}</span> : null}
    </div>
  </article>;
}

function Lane({title, subtitle, spans, icon, selectedRun}: {title: string; subtitle: string; spans: Span[]; icon: React.ReactNode; selectedRun: number | 'all'}) {
  const domains = new Set(spans.map(s => s.clock_domain).filter(Boolean));
  const timed = spans.filter(s => s.start_offset_ms !== null && s.end_offset_ms !== null);
  const range: [number, number] | null = domains.size === 1 && timed.length === spans.length && spans.length > 0
    ? [Math.min(...timed.map(s => s.start_offset_ms!)), Math.max(...timed.map(s => s.end_offset_ms!))] : null;
  const ordered = [...spans].sort((a, b) => (a.start_offset_ms ?? Infinity) - (b.start_offset_ms ?? Infinity));
  return <section className="lane panel"><div className="lane-header"><div className="lane-mark">{icon}</div>
    <div><h3>{title}</h3><p>{subtitle}</p></div><span className="lane-count">{spans.length} spans</span></div>
    {range ? <div className="scale"><span>Local relative start · {ms(range[0])}</span><span>{ms(range[1])}</span></div> :
      <div className="scale"><span>Duration-only view · clock alignment unavailable</span></div>}
    <div className="span-list">{ordered.length ? ordered.map(s => <SpanCard key={`${s.trace_id}-${s.span_id}`} span={s} range={range} selectedRun={selectedRun}/>) :
      <div className="empty">No observed spans in this lane.</div>}</div>
  </section>;
}

function App() {
  const [runFilter, setRunFilter] = useState<number | 'all'>('all');
  const [query, setQuery] = useState('');
  const [tab, setTab] = useState<'all' | 'sdk' | 'mcp' | 'review' | 'local'>('all');
  const selected = useMemo(() => data.spans.filter(s => {
    const linkedRuns = s.associations.filter(a => typeof a.run_id === 'number');
    const matchesRun = runFilter === 'all' || linkedRuns.some(a => a.run_id === runFilter) || linkedRuns.length === 0;
    const matchesText = !query || `${s.name} ${s.attributes.tool_name ?? ''} ${s.attributes.decision ?? ''}`.toLowerCase().includes(query.toLowerCase());
    return matchesRun && matchesText;
  }), [runFilter, query]);
  const lanes = [
    {id: 'sdk', title: 'Local API & SDK', subtitle: 'Request, reservation, Cominty invocation and locally received progress', icon: <Workflow size={19}/>},
    {id: 'mcp', title: 'Inbound MCP', subtitle: 'Tool dispatch and deterministic policy inside this server', icon: <GitBranch size={19}/>},
    {id: 'review', title: 'Human & audit', subtitle: 'Approval, simulated remediation and local persistence', icon: <ShieldCheck size={19}/>},
    {id: 'local', title: 'Local persistence', subtitle: 'SQLite append and state recording spans', icon: <Database size={19}/>},
  ];
  const policy = selected.filter(s => s.name === 'policy.assess' &&
    (runFilter === 'all' || s.associations.some(a => a.run_id === runFilter)));
  const latest = runFilter === 'all' ? data.runs.at(-1) : data.runs.find(r => r.id === runFilter);
  const visibleAudit = data.audit_events.filter(a => runFilter === 'all' || a.run_id === runFilter || a.run_id === null);
  const tokenSpan = [...data.spans].reverse().find(s => s.name === 'cominty.chat.stream' &&
    (runFilter === 'all' || s.associations.some(a => a.kind === 'verified_application_identity' && a.run_id === runFilter)) &&
    (typeof s.attributes.input_tokens === 'number' || typeof s.attributes.cost_total === 'string'));
  const cost = tokenSpan?.attributes.cost_total ?? latest?.cost.cost_total;
  return <div className="app-shell">
    <header className="topbar"><div className="brand"><div className="brand-symbol"><Activity size={20}/></div>
      <div><strong>CloudPilot</strong><span>Investigator</span></div></div>
      <div className="top-context"><span className="live-dot"/> LOCAL TRACE EXPLORER <span className="top-divider"/> OFFLINE</div>
      <div className="top-secure"><LockKeyhole size={14}/> Private session</div></header>
    <main className="main-content">
      <div className="eyebrow">OBSERVABILITY / INVESTIGATION</div>
      <div className="page-heading"><div><h1>Agent trace explorer</h1><p>Inspect what the local system observed. Every link carries its evidence boundary.</p></div>
        <span className="capture-badge"><span/> SANITIZED LOCAL CAPTURE</span></div>
      <div className="summary-grid">
        <div className="metric panel"><div className="metric-label"><Activity size={15}/> OBSERVED SPANS</div><strong>{selected.length}</strong><p>Including explicitly uncorrelated evidence</p></div>
        <div className="metric panel"><div className="metric-label"><Database size={15}/> AUDIT EVENTS</div><strong>{visibleAudit.length}</strong><p>Selected private SQLite source</p></div>
        <div className="metric panel"><div className="metric-label"><CircleAlert size={15}/> ERRORS & INTERRUPTIONS</div><strong>{selected.filter(s => s.status === 'ERROR').length + (runFilter === 'all' ? data.summary.interrupted_runs : latest?.status === 'interrupted' ? 1 : 0)}</strong><p>Observed errors and interrupted runs</p></div>
        <div className="metric panel"><div className="metric-label"><Clock3 size={15}/> POLICY EVIDENCE</div><strong>{policy.length ? policy.at(-1)?.attributes.missing_count ?? '—' : '—'}</strong><p>Missing items in latest observed decision</p></div>
      </div>
      <div className="content-grid"><div className="primary-column">
        <section className="investigation panel"><div><span className="section-kicker">INVESTIGATION SUMMARY</span>
          <h2>{latest ? `${pretty(latest.kind)} · Run #${latest.id}` : 'No local run selected'}</h2>
          <p>Agent status <b className={latest?.status === 'interrupted' || latest?.status === 'failed' ? 'text-bad' : 'text-good'}>{latest?.status ?? 'unknown'}</b>
            <span className="dot-separator">·</span> Run-end sandbox outcome <b>{latest?.outcome ? pretty(latest.outcome) : 'unknown'}</b></p></div>
          <div className="decision-pill"><CircleCheck size={16}/>{policy.at(-1)?.attributes.decision ? pretty(String(policy.at(-1)?.attributes.decision)) : 'No linked policy span'}</div></section>
        <section className="trace-section"><div className="section-header"><div><span className="section-kicker">EXECUTION TRACE</span><h2>Local activity</h2></div>
          <div className="filter-controls"><label className="search"><Search size={15}/><input aria-label="Filter safe span names" placeholder="Filter safe names..." value={query} onChange={e => setQuery(e.target.value)}/></label>
            <select aria-label="Filter run" value={runFilter} onChange={e => setRunFilter(e.target.value === 'all' ? 'all' : Number(e.target.value))}>
              <option value="all">All runs</option>{data.runs.map(r => <option key={r.id} value={r.id}>Run #{r.id}</option>)}</select></div></div>
          <div className="tabs" role="tablist" aria-label="Trace lane filter">{(['all', 'sdk', 'mcp', 'review', 'local'] as const).map(value =>
            <button key={value} role="tab" aria-selected={tab === value} className={tab === value ? 'active' : ''} onClick={() => setTab(value)}>
              {value === 'all' ? 'All lanes' : value === 'sdk' ? 'API & SDK' : value === 'mcp' ? 'MCP tools' : value === 'review' ? 'Review & audit' : 'Persistence'}</button>)}</div>
          <div className="lane-stack">{lanes.filter(l => tab === 'all' || l.id === tab).map(l =>
            <Lane key={l.id} title={l.title} subtitle={l.subtitle} icon={l.icon} spans={selected.filter(s => s.lane === l.id)} selectedRun={runFilter}/>)}</div>
        </section>
      </div><aside className="side-column">
        <section className="panel side-panel"><span className="section-kicker">EVIDENCE BOUNDARY</span><h3>Hosted visibility gap</h3>
          <p>Cominty hosts planning, model calls and its own internal timing. This capture observes the local SDK boundary and inbound MCP server separately.</p>
          <div className="gap-diagram"><div><span>01</span> Local API & SDK</div><div className="gap-line">Hosted execution <span>unknown</span></div><div><span>02</span> Inbound MCP</div></div>
          <small>Separate traces never imply a distributed parent-child relationship.</small></section>
        <section className="panel side-panel"><span className="section-kicker">USAGE & COST</span><h3>Provider observations</h3>
          <div className="usage-row"><span>Input tokens</span><strong>{tokenSpan?.attributes.input_tokens ?? latest?.cost.input_tokens ?? 'Unknown'}</strong></div>
          <div className="usage-row"><span>Cached tokens</span><strong>{tokenSpan?.attributes.cached_tokens ?? latest?.cost.cached_tokens ?? 'Unknown'}</strong></div>
          <div className="usage-row"><span>Output tokens</span><strong>{tokenSpan?.attributes.output_tokens ?? latest?.cost.output_tokens ?? 'Unknown'}</strong></div>
          <div className="usage-row"><span>Reported total cost</span><strong>{cost ?? 'Unknown'}</strong></div>
          <small>Currency is unspecified by the SDK. Missing values remain unknown.</small></section>
        <section className="panel side-panel"><span className="section-kicker">HUMAN & REMEDIATION</span><h3>Decision trail</h3>
          {data.proposals.length ? data.proposals.map(p => <div className="proposal" key={p.label}><span>{p.label}<small>{p.origin}</small></span><b>{pretty(p.status)}</b></div>) : <p>No proposal record observed.</p>}
          <p className="subtle">Proposal records are local evidence; no link to the selected run is claimed without evidence.</p></section>
        <section className="panel side-panel"><span className="section-kicker">CORRELATION KEY</span><h3>How links are classified</h3>
          <div className="legend-row"><span className="legend-dot verified"/><div><b>Verified local parent</b><p>Same trace ID and recorded parent span ID.</p></div></div>
          <div className="legend-row"><span className="legend-dot identity"/><div><b>Verified local identity</b><p>Matching run or audit row ID in the selected database.</p></div></div>
          <div className="legend-row"><span className="legend-dot inferred"/><div><b>Best-effort run window</b><p>MCP audit selected the latest running run; causality is unproven.</p></div></div>
          <div className="legend-row"><span className="legend-dot missing"/><div><b>Uncorrelated</b><p>Missing or ambiguous evidence stays unlinked.</p></div></div></section>
      </aside></div>
      <section className="panel audit-section"><div className="section-header"><div><span className="section-kicker">DURABLE LOCAL RECORD</span><h2>Local audit events</h2></div><span className="audit-note"><Database size={14}/> Allowlisted fields only</span></div>
        <div className="audit-list">{visibleAudit.length ? visibleAudit.map(a => <div className="audit-item" key={a.id}>
          <span className="audit-num">#{a.id}</span><div><strong>{pretty(a.action)}</strong><small>{a.tool_name ? `Tool: ${pretty(a.tool_name)}` : a.proposal_label ?? 'Local event'}</small></div>
          <span className="audit-run">{a.run_id ? `Run #${a.run_id}` : 'No run link'}</span><span className={`audit-confidence ${a.confidence === 'best_effort_run_window' ? 'inferred' : ''}`}>{a.proposal_confidence && a.confidence === 'uncorrelated' ? 'Verified proposal identity' : confidenceLabel[a.confidence]}</span>
        </div>) : <div className="empty">No allowlisted audit events in this capture.</div>}</div></section>
      <footer><span><LockKeyhole size={13}/> Local-only · read-only · no collector</span><span>Measured durations only <ArrowUpRight size={13}/></span></footer>
    </main>
  </div>;
}

createRoot(document.getElementById('root')!).render(<App/>);
