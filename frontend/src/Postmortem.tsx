import {useEffect, useRef, useState} from 'react';
import {Download, Printer, ShieldCheck} from 'lucide-react';
const API = (import.meta.env.VITE_API_URL || '').replace(/\/$/, '');

export default function Postmortem({token}:{token:string}) {
  const [loaded,setLoaded] = useState<{token:string;html:string}|null>(null);
  const [failure,setFailure] = useState<{token:string;message:string}|null>(null);
  const [frameHeight,setFrameHeight] = useState(800);
  const frameRef = useRef<HTMLIFrameElement|null>(null);
  const frameObserver = useRef<ResizeObserver|null>(null);
  const tokenRef = useRef(token);
  const downloadController = useRef<AbortController|null>(null);
  tokenRef.current = token;
  useEffect(() => {
    setLoaded(null);setFailure(null);
    downloadController.current?.abort();
    if (!token) return;
    const controller = new AbortController();
    let active = true;
    fetch(API + '/api/recorded-postmortem.html',{headers:{'X-Demo-Token':token},signal:controller.signal})
      .then(async response => {if (!response.ok) throw new Error(`Report access failed (${response.status})`);return response.text();})
      .then(html => {if (active && !controller.signal.aborted) setLoaded({token,html});})
      .catch(error => {if (active && !controller.signal.aborted) {setLoaded(null);setFailure({token,message:(error as Error).message});}});
    return () => {active=false;controller.abort();downloadController.current?.abort();};
  },[token]);
  const html = token && loaded?.token === token ? loaded.html : '';
  const error = token && failure?.token === token ? failure.message : '';
  const measureFrame = () => {
    const body = frameRef.current?.contentDocument?.body;
    if (!body) return;
    const style = body.ownerDocument.defaultView?.getComputedStyle(body);
    const margins = (parseFloat(style?.marginTop || '0') || 0) + (parseFloat(style?.marginBottom || '0') || 0);
    setFrameHeight(Math.max(800,Math.ceil(body.getBoundingClientRect().height + margins + 4)));
  };
  useEffect(() => {
    if (!html) return;
    const resize = () => requestAnimationFrame(measureFrame);
    window.addEventListener('resize',resize);
    return () => {window.removeEventListener('resize',resize);frameObserver.current?.disconnect();};
  },[html]);
  const download = async (format:'md'|'html') => {
    const requestToken = token;
    const controller = new AbortController();
    downloadController.current?.abort();
    downloadController.current = controller;
    try {
      const response = await fetch(`${API}/api/recorded-postmortem.${format}`,{headers:{'X-Demo-Token':requestToken},signal:controller.signal});
      if (controller.signal.aborted || tokenRef.current !== requestToken) return;
      if (!response.ok) throw new Error(`Download failed (${response.status})`);
      const blob = await response.blob();
      if (controller.signal.aborted || tokenRef.current !== requestToken) return;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a'); anchor.href = url; anchor.download = `INC-1042-postmortem.${format}`; anchor.click();
      setTimeout(() => URL.revokeObjectURL(url),1000);
    } catch (error) {if (!controller.signal.aborted && tokenRef.current === requestToken) setFailure({token:requestToken,message:(error as Error).message});}
    finally {if (downloadController.current === controller) downloadController.current=null;}
  };
  return <section className="postmortem-workspace"><div className="workspace-intro"><div className="section-overline">SOURCE-BACKED DRAFT · HUMAN REVIEW ADVISED</div><h1>Incident Postmortem</h1><p>A report generated from the committed sanitized October 25 evidence. It separates verified observations, the agent’s recommendation, and unresolved causality.</p></div>
    {!token && <div className="panel replay-gate"><ShieldCheck size={20}/><p>Enter the reviewer token in Incident Command to access the report.</p></div>}
    {error && <p role="alert" className="errorbox">{error}</p>}
    {token && !html && !error && <p role="status">Preparing source-backed report…</p>}
    {html && <><div className="report-actions"><button className="button primary" onClick={() => void download('md')}><Download size={15}/> Download Markdown</button><button className="button secondary" onClick={() => void download('html')}><Download size={15}/> Download HTML</button><button className="button secondary" onClick={() => frameRef.current?.contentWindow?.print()}><Printer size={15}/> Print / save PDF</button></div><p className="report-hint">The full report continues below. Print / save PDF exports the complete report.</p><iframe ref={frameRef} id="report-preview" title="Postmortem report preview" sandbox="allow-same-origin allow-modals" srcDoc={html} style={{height:frameHeight}} onLoad={() => {frameObserver.current?.disconnect();measureFrame();const body=frameRef.current?.contentDocument?.body;if (body && typeof ResizeObserver !== 'undefined') {frameObserver.current=new ResizeObserver(measureFrame);frameObserver.current.observe(body);}}}/></>}
  </section>;
}
