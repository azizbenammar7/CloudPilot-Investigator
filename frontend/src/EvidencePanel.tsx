import {CheckCircle2, CircleHelp, Clock3, Database, ShieldCheck, TriangleAlert, XCircle} from 'lucide-react';

type Status = 'pass' | 'warning' | 'failed';
type Source = {table?:string; row_id?:string; fields?:string[]; filters?:Record<string,string|number>; document?:string; section?:string};
type Check = {id:string; title:string; status:Status; detail:string; sources:Source[]};
type Sample = {error_rate_pct:number; p95_latency_ms:number; at?:string; source:Source};
export type Evidence = {
  incident_id:string;
  status:Status;
  timeline:{deployment_version:string; deployed_at:string; incident_started_at:string; elapsed_seconds:number; sources:Source[]}|null;
  metrics:{pre_remediation:Sample|null; baseline:Sample|null; current:(Sample & {status:string; release:string})|null; post_remediation:Sample|null}|null;
  checks:Check[];
  hypotheses:{title:string; status:string; detail:string; sources:Source[]}[];
  unknowns:string[];
  documented_findings:{title:string; status:string; detail:string; sources:Source[]}[];
};

const label:Record<Status,string> = {pass:'Pass', warning:'Warning', failed:'Failed'};
const icon = {pass:CheckCircle2, warning:TriangleAlert, failed:XCircle};

function Sources({items}:{items:Source[]}) {
  if (!items.length) return <span className="ev-no-source">No supporting row recorded</span>;
  return <div className="ev-sources" aria-label="Evidence sources">{items.map((source,index) =>
    <span key={`${source.table || source.document}-${source.row_id || source.section}-${index}`}>
      <Database size={12} aria-hidden="true"/>
      {source.table && source.row_id ? `${source.table} · ${source.row_id} · ${source.fields?.join(', ') || 'record'}` :
        source.table && source.filters ? `${source.table} lookup · ${Object.entries(source.filters).map(([key,value]) => `${key}=${value}`).join(', ') || 'all rows'}` :
        `${source.document} · ${source.section}`}
    </span>)}</div>;
}

function SampleCard({title,sample,empty}:{title:string; sample:Sample|null; empty:string}) {
  return <div className="ev-sample"><span className="ev-sample-label">{title}</span>
    {sample ? <><div className="ev-numbers"><strong>{sample.error_rate_pct}% <small>error</small></strong><strong>{sample.p95_latency_ms.toLocaleString()} ms <small>p95</small></strong></div>
      {sample.at && <small className="ev-sample-time">Sampled {new Date(sample.at).toLocaleString()}</small>}
      <Sources items={[sample.source]}/></> : <p className="ev-empty">{empty}</p>}</div>;
}

export default function EvidencePanel({evidence,loading,error}:{evidence:Evidence|null; loading:boolean; error:string}) {
  return <section className="panel verification-panel" aria-labelledby="evidence-heading">
    <div className="ev-header"><div><span className="section-overline">INDEPENDENT RECORD CHECKS</span><h2 id="evidence-heading">Evidence &amp; Safety</h2><p>CloudPilot checks recorded facts separately from the agent report.</p></div>
      {evidence && <span className={`ev-overall ev-${evidence.status}`}><ShieldCheck size={15} aria-hidden="true"/> Record checks {evidence.status}</span>}
    </div>
    {loading && !evidence && <p className="ev-message" role="status">Checking persisted incident records…</p>}
    {error && <p className="ev-message ev-error" role="alert">Evidence checks unavailable: {error}</p>}
    {!loading && !error && !evidence && <p className="ev-message">No verification result is available.</p>}
    {evidence && <>
      {evidence.documented_findings.length > 0 && <p className="ev-claim-alert" role="note"><TriangleAlert size={16} aria-hidden="true"/><span><strong>Documented agent inaccuracy</strong> Passing record checks do not verify every agent claim. The preserved timing statement conflicts with source timestamps.</span></p>}
      <div className="ev-highlights">
        <div className="ev-timing"><div className="ev-card-title"><Clock3 size={15}/> Deployment → incident</div>
          {evidence.timeline ? <><strong>{evidence.timeline.elapsed_seconds.toLocaleString()} <small>seconds</small></strong>
            <p>{evidence.timeline.deployment_version} deployed before the recorded incident start.</p>
            {evidence.documented_findings.length > 0 && <p className="ev-discrepancy">Recorded agent timing differs; see the documented review finding below.</p>}
            <Sources items={evidence.timeline.sources}/></> :
            <p className="ev-empty">Elapsed time cannot be verified from the stored timestamps.</p>}
        </div>
        <div className="ev-approval"><div className="ev-card-title"><ShieldCheck size={15}/> Authorization boundary</div>
          {evidence.checks.filter(item => item.id.startsWith('authorization-')).length ?
            evidence.checks.filter(item => item.id.startsWith('authorization-')).map(item =>
              <div className="ev-authorization" key={item.id}><span className={`ev-chip ev-${item.status}`}>{label[item.status]}</span><p>{item.detail}</p><Sources items={item.sources}/></div>) :
            <p className="ev-empty">No rollback execution is recorded. Human approval will be checked before any executed action.</p>}
        </div>
      </div>
      <div className="ev-section-head"><h3>Service measurements</h3><span>Persisted log sample → current SQLite state</span></div>
      {evidence.metrics?.post_remediation && <p className="ev-record-note">Recorded rollback execution audit event. The final card shows the current service row; no independent timestamped measurement was stored immediately after execution.</p>}
      <div className="ev-samples"><SampleCard title="Before remediation" sample={evidence.metrics?.pre_remediation || null} empty="No timestamped historical metric sample."/>
        <SampleCard title="24-hour baseline" sample={evidence.metrics?.baseline || null} empty="Baseline evidence is missing."/>
        <SampleCard title={evidence.metrics?.post_remediation ? 'Current post-rollback service state' : 'Current service state'} sample={evidence.metrics?.current || null} empty="Current service metrics are missing."/></div>
      <div className="ev-section-head"><h3>Verified facts &amp; safety checks</h3><span>Pass · Warning · Failed</span></div>
      <div className="ev-checks">{evidence.checks.map(item => {const Icon = icon[item.status]; return <div className="ev-check" key={item.id}>
        <span className={`ev-check-icon ev-${item.status}`}><Icon size={16} aria-hidden="true"/></span><div><div className="ev-check-title"><b>{item.title}</b><span className={`ev-chip ev-${item.status}`}>{label[item.status]}</span></div>
          <p>{item.detail}</p><Sources items={item.sources}/></div></div>;})}</div>
      <div className="ev-bottom-grid"><div><div className="ev-section-head"><h3>Interpretation</h3></div>
        {evidence.hypotheses.length ? evidence.hypotheses.map(item => <div className="ev-note" key={item.title}><span className="ev-note-kind">Plausible hypothesis</span><b>{item.title}</b><p>{item.detail}</p><Sources items={item.sources}/></div>) :
          <p className="ev-empty">No causal hypothesis is supported by the available records.</p>}
        {evidence.documented_findings.map(item => <div className="ev-note ev-finding" key={item.title}><span className="ev-note-kind">Documented review finding</span><b>{item.title}</b><p>{item.detail}</p><Sources items={item.sources}/></div>)}
      </div><div><div className="ev-section-head"><h3>Known uncertainties</h3></div>
        <ul className="ev-unknowns">{evidence.unknowns.map(item => <li key={item}><CircleHelp size={14} aria-hidden="true"/>{item}</li>)}</ul></div></div>
    </>}
  </section>;
}
