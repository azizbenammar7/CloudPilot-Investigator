import {useEffect, useState} from 'react';
import {Download, Printer, ShieldCheck} from 'lucide-react';
const API = (import.meta.env.VITE_API_URL || '').replace(/\/$/, '');

export default function Postmortem({token}:{token:string}) {
  const [html,setHtml] = useState('');
  const [error,setError] = useState('');
  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    fetch(API + '/api/recorded-postmortem.html',{headers:{'X-Demo-Token':token},signal:controller.signal})
      .then(async response => {if (!response.ok) throw new Error(`Report access failed (${response.status})`);return response.text();})
      .then(report => {setHtml(report);setError('');})
      .catch(failure => {if (!controller.signal.aborted) setError((failure as Error).message);});
    return () => controller.abort();
  },[token]);
  const download = async (format:'md'|'html') => {
    try {
      const response = await fetch(`${API}/api/recorded-postmortem.${format}`,{headers:{'X-Demo-Token':token}});
      if (!response.ok) throw new Error(`Download failed (${response.status})`);
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a'); anchor.href = url; anchor.download = `INC-1042-postmortem.${format}`; anchor.click();
      setTimeout(() => URL.revokeObjectURL(url),1000);
    } catch (failure) {setError((failure as Error).message);}
  };
  return <section className="postmortem-workspace"><div className="workspace-intro"><div className="section-overline">SOURCE-BACKED DRAFT · HUMAN REVIEW ADVISED</div><h1>Incident Postmortem</h1><p>A report generated from the committed sanitized October 25 evidence. It separates verified observations, the agent’s recommendation, and unresolved causality.</p></div>
    {!token && <div className="panel replay-gate"><ShieldCheck size={20}/><p>Enter the reviewer token in Incident Command to access the report.</p></div>}
    {error && <p role="alert" className="errorbox">{error}</p>}
    {token && !html && !error && <p role="status">Preparing source-backed report…</p>}
    {html && <><div className="report-actions"><button className="button primary" onClick={() => void download('md')}><Download size={15}/> Download Markdown</button><button className="button secondary" onClick={() => void download('html')}><Download size={15}/> Download HTML</button><button className="button secondary" onClick={() => (document.getElementById('report-preview') as HTMLIFrameElement | null)?.contentWindow?.print()}><Printer size={15}/> Print / save PDF</button></div><iframe id="report-preview" title="Postmortem report preview" sandbox="allow-same-origin allow-modals" srcDoc={html}/></>}
  </section>;
}
