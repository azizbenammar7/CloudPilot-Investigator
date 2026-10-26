// @vitest-environment jsdom
import {afterEach, expect, it, vi} from 'vitest';
import {cleanup, fireEvent, render, screen} from '@testing-library/react';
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
