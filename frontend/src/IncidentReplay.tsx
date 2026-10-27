import {useEffect, useState} from 'react';
import {ArrowLeft, ArrowRight, Clock3, Database, ShieldCheck} from 'lucide-react';

export type ReplayEvent = {id:string;at:string|null;title:string;detail:string;provenance:string;references:string[];kind:string};
export type ReplayData = {scope:string;snapshot_sha256:string;events:ReplayEvent[];comparison:{before:{release:string;error_rate_pct:number;p95_ms:number;source:string};after:{release:string;error_rate_pct:number;p95_ms:number;source:string}};limitations:string[]};
const API = (import.meta.env.VITE_API_URL || '').replace(/\/$/, '');

export default function IncidentReplay({token}:{token:string}) {
  const [loaded,setLoaded] = useState<{token:string;data:ReplayData}|null>(null);
  const [failure,setFailure] = useState<{token:string;message:string}|null>(null);
  const [index,setIndex] = useState(0);
  useEffect(() => {
    setLoaded(null);setFailure(null);setIndex(0);
    if (!token) return;
    const controller = new AbortController();
    let active = true;
    fetch(API + '/api/recorded-replay',{headers:{'X-Demo-Token':token},signal:controller.signal})
      .then(async response => {if (!response.ok) throw new Error(`Replay access failed (${response.status})`); return response.json() as Promise<ReplayData>;})
      .then(result => {if (active && !controller.signal.aborted) setLoaded({token,data:result});})
      .catch(error => {if (active && !controller.signal.aborted) {setLoaded(null);setFailure({token,message:(error as Error).message});}});
    return () => {active=false;controller.abort();};
  },[token]);
  // The token check hides previous protected content in the same render as an access change.
  const data = token && loaded?.token === token ? loaded.data : null;
  const error = token && failure?.token === token ? failure.message : '';
  const selected = data?.events[index];
  return <section className="replay-workspace" aria-label="Incident replay">
    <div className="workspace-intro"><div className="section-overline">RECORDED WORKFLOW · OCTOBER 25, 2026</div><h1>Incident Replay</h1><p>Inspect the completed real Cominty workflow against a simulated SQLite service. Playback reads a committed sanitized export; selecting steps makes no agent or sandbox call.</p></div>
    {!token && <div className="panel replay-gate"><ShieldCheck size={20}/><p>Enter the reviewer token in Incident Command to unlock the recorded evidence.</p></div>}
    {error && <p role="alert" className="errorbox">{error}</p>}
    {token && !data && !error && <p role="status">Loading recorded evidence…</p>}
    {data && <>
      <div className="replay-banner"><Database size={18}/><span>{data.scope}</span><small>Snapshot SHA-256 {data.snapshot_sha256.slice(0,16)}…</small></div>
      <div className="comparison" aria-label="Recorded before and after service comparison">
        <div className="comparison-card before"><span>BEFORE · DEGRADED TELEMETRY</span><strong>{data.comparison.before.release}</strong><div><b>{data.comparison.before.error_rate_pct}%</b> errors <b>{data.comparison.before.p95_ms.toLocaleString()} ms</b> P95</div><small>{data.comparison.before.source}</small></div>
        <ArrowRight aria-hidden="true"/>
        <div className="comparison-card after"><span>AFTER · FINAL SANDBOX SNAPSHOT</span><strong>{data.comparison.after.release}</strong><div><b>{data.comparison.after.error_rate_pct}%</b> errors <b>{data.comparison.after.p95_ms.toLocaleString()} ms</b> P95</div><small>{data.comparison.after.source}</small></div>
      </div>
      <div className="replay-layout"><ol className="replay-steps" aria-label="Recorded event timeline">{data.events.map((event,position) => <li key={event.id}><button type="button" aria-current={index === position ? 'step' : undefined} className={'replay-step ' + (index === position ? 'active' : '')} onClick={() => setIndex(position)}><span className="replay-step-no">{String(position+1).padStart(2,'0')}</span><span><b>{event.title}</b><small>{event.at || 'Time not recorded'}</small></span></button></li>)}</ol>
        <article className="panel replay-detail" aria-live="polite"><div className="section-overline">STEP {index+1} / {data.events.length}</div><h2>{selected?.title}</h2><div className="replay-meta"><span><Clock3 size={15}/> {selected?.at || 'Time not recorded'}</span><span>{selected?.provenance}</span></div><p>{selected?.detail}</p><details><summary>Sanitized event details and source references</summary><dl><dt>Recorded source</dt><dd>{selected?.provenance}</dd><dt>Evidence pointers</dt><dd>{selected?.references.join(' · ')}</dd><dt>Event class</dt><dd>{selected?.kind}</dd></dl></details><div className="replay-controls"><button type="button" className="button secondary" disabled={index === 0} onClick={() => setIndex(i => i-1)}><ArrowLeft size={15}/> Previous</button><button type="button" className="button primary" disabled={index === data.events.length-1} onClick={() => setIndex(i => i+1)}>Next <ArrowRight size={15}/></button></div></article>
      </div>
      <div className="replay-limits"><b>Evidence boundaries</b><ul>{data.limitations.map(item => <li key={item}>{item}</li>)}</ul></div>
    </>}
  </section>;
}
