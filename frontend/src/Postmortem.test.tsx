// @vitest-environment jsdom
import {afterEach, expect, it, vi} from 'vitest';
import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';
import Postmortem from './Postmortem';

afterEach(() => {cleanup();vi.unstubAllGlobals();});
const report = (label:string) => `<!doctype html><html><body><h1>${label}</h1></body></html>`;
const preview = () => screen.queryByTitle('Postmortem report preview');

it('removes protected report and actions immediately when token is removed', async () => {
  vi.stubGlobal('fetch',vi.fn(async () => ({ok:true,text:async () => report('First report')})));
  const view = render(<Postmortem token="first"/>);
  await screen.findByTitle('Postmortem report preview');
  view.rerender(<Postmortem token=""/>);
  expect(screen.getByText(/Enter the reviewer token/)).toBeTruthy();
  expect(preview()).toBeNull();
  expect(screen.queryByRole('button',{name:'Download Markdown'})).toBeNull();
});

it('hides old report during token replacement and after authentication failure', async () => {
  const fetchMock = vi.fn(async (_path:string,options?:RequestInit) =>
    (options?.headers as Record<string,string>)['X-Demo-Token'] === 'first'
      ? {ok:true,text:async () => report('First report')} : {ok:false,status:403,text:async () => ''});
  vi.stubGlobal('fetch',fetchMock);
  const view = render(<Postmortem token="first"/>);
  await screen.findByTitle('Postmortem report preview');
  view.rerender(<Postmortem token="second"/>);
  expect(preview()).toBeNull();
  await screen.findByRole('alert');
  expect(screen.getByText(/Report access failed \(403\)/)).toBeTruthy();
  expect(preview()).toBeNull();
});

it('ignores stale report responses after token replacement and removal', async () => {
  let resolveFirst!: (value:{ok:boolean;text:()=>Promise<string>})=>void;
  const first = new Promise<{ok:boolean;text:()=>Promise<string>}>(resolve => {resolveFirst=resolve;});
  vi.stubGlobal('fetch',vi.fn((_path:string,options?:RequestInit) =>
    (options?.headers as Record<string,string>)['X-Demo-Token'] === 'first'
      ? first : Promise.resolve({ok:true,text:async () => report('Second report')})));
  const view = render(<Postmortem token="first"/>);
  view.rerender(<Postmortem token="second"/>);
  await screen.findByTitle('Postmortem report preview');
  expect(preview()?.getAttribute('srcdoc')).toContain('Second report');
  resolveFirst({ok:true,text:async () => report('First report')});
  await waitFor(() => expect(preview()?.getAttribute('srcdoc')).toContain('Second report'));
  view.rerender(<Postmortem token=""/>);
  expect(preview()).toBeNull();
});

it('cancels an in-flight protected download when access is removed', async () => {
  let resolveDownload!: (value:{ok:boolean;blob:()=>Promise<Blob>})=>void;
  const pending = new Promise<{ok:boolean;blob:()=>Promise<Blob>}>(resolve => {resolveDownload=resolve;});
  vi.stubGlobal('fetch',vi.fn((path:string) => path.endsWith('.md') ? pending :
    Promise.resolve({ok:true,text:async () => report('First report')})));
  const createObjectURL = vi.fn(() => 'blob:report');
  vi.stubGlobal('URL',{createObjectURL,revokeObjectURL:vi.fn()});
  const view = render(<Postmortem token="first"/>);
  await screen.findByTitle('Postmortem report preview');
  fireEvent.click(screen.getByRole('button',{name:'Download Markdown'}));
  view.rerender(<Postmortem token=""/>);
  resolveDownload({ok:true,blob:async () => new Blob(['old report'])});
  await Promise.resolve();await Promise.resolve();
  expect(preview()).toBeNull();
  expect(createObjectURL).not.toHaveBeenCalled();
});
