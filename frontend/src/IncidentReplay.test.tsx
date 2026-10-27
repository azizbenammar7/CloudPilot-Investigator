// @vitest-environment jsdom
import {afterEach, expect, it, vi} from 'vitest';
import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';
import IncidentReplay, {type ReplayData} from './IncidentReplay';

afterEach(() => {cleanup();vi.unstubAllGlobals();});
const data:ReplayData = {scope:'Recorded simulated workflow',snapshot_sha256:'123456789abcdef',events:[
  {id:'one',at:'2026-10-23T17:04:16.080Z',title:'Deployment',detail:'The initial deployment.',provenance:'SQLite',references:['deployments:v2.4.1'],kind:'deployment'},
  {id:'two',at:'2026-10-25T15:52:53.018669+00:00',title:'Human approval',detail:'One reviewer approved.',provenance:'MCP audit',references:['audit:18'],kind:'approval'}
],comparison:{before:{release:'v2.4.1',error_rate_pct:38,p95_ms:4800,source:'logs:5'},after:{release:'v2.4.0',error_rate_pct:0.3,p95_ms:720,source:'service snapshot'}},limitations:['No nested MCP trace entries.']};

it('selects steps, moves previous and next, and expands provenance with GET only',async () => {
  const fetchMock = vi.fn(async (_path:string,_options?:RequestInit) => ({ok:true,json:async () => data}));
  vi.stubGlobal('fetch',fetchMock);
  render(<IncidentReplay token="reviewer"/>);
  await screen.findByText('The initial deployment.');
  fireEvent.click(screen.getByRole('button',{name:/Next/}));
  await screen.findByText('One reviewer approved.');
  fireEvent.click(screen.getByText('Sanitized event details and source references'));
  expect(screen.getByText('audit:18')).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:/Previous/}));
  expect(screen.getByText('The initial deployment.')).toBeTruthy();
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(fetchMock.mock.calls[0][0]).toBe('/api/recorded-replay');
  expect(fetchMock.mock.calls.every(([,options]) => !options?.method)).toBe(true);
});

it('does not fetch without reviewer access',() => {
  const fetchMock = vi.fn();vi.stubGlobal('fetch',fetchMock);
  render(<IncidentReplay token=""/>);
  expect(screen.getByText(/Enter the reviewer token/)).toBeTruthy();
  expect(fetchMock).not.toHaveBeenCalled();
});

it('hides protected replay immediately when the token is removed or changed', async () => {
  const fetchMock = vi.fn(async () => ({ok:true,json:async () => data}));
  vi.stubGlobal('fetch',fetchMock);
  const view = render(<IncidentReplay token="first"/>);
  await screen.findByText('The initial deployment.');
  view.rerender(<IncidentReplay token=""/>);
  expect(screen.getByText(/Enter the reviewer token/)).toBeTruthy();
  expect(screen.queryByText('The initial deployment.')).toBeNull();
  view.rerender(<IncidentReplay token="second"/>);
  expect(screen.queryByText('The initial deployment.')).toBeNull();
  await screen.findByText('The initial deployment.');
});

it('does not show old replay after a replacement request fails', async () => {
  const fetchMock = vi.fn(async (_path:string,options?:RequestInit) => options?.headers &&
    (options.headers as Record<string,string>)['X-Demo-Token'] === 'first'
      ? {ok:true,json:async () => data} : {ok:false,status:403,json:async () => ({})});
  vi.stubGlobal('fetch',fetchMock);
  const view = render(<IncidentReplay token="first"/>);
  await screen.findByText('The initial deployment.');
  view.rerender(<IncidentReplay token="second"/>);
  await screen.findByRole('alert');
  expect(screen.getByText(/Replay access failed \(403\)/)).toBeTruthy();
  expect(screen.queryByText('The initial deployment.')).toBeNull();
});

it('ignores late replay responses after access changes even if abort is ignored', async () => {
  let resolveFirst!: (value:{ok:boolean;json:()=>Promise<ReplayData>})=>void;
  const first = new Promise<{ok:boolean;json:()=>Promise<ReplayData>}>(resolve => {resolveFirst=resolve;});
  const replacement = {...data,events:[{...data.events[0],detail:'Second token evidence.'}]};
  const fetchMock = vi.fn((_path:string,options?:RequestInit) =>
    (options?.headers as Record<string,string>)['X-Demo-Token'] === 'first'
      ? first : Promise.resolve({ok:true,json:async () => replacement}));
  vi.stubGlobal('fetch',fetchMock);
  const view = render(<IncidentReplay token="first"/>);
  view.rerender(<IncidentReplay token="second"/>);
  await screen.findByText('Second token evidence.');
  resolveFirst({ok:true,json:async () => data});
  await waitFor(() => expect(screen.getByText('Second token evidence.')).toBeTruthy());
  expect(screen.queryByText('The initial deployment.')).toBeNull();
  view.rerender(<IncidentReplay token=""/>);
  expect(screen.queryByText('Second token evidence.')).toBeNull();
});
