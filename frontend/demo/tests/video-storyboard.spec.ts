// Static checks on the private LinkedIn candidate storyboard. No browser, network or rendering.
import {test, expect} from '@playwright/test';
import {spawnSync} from 'node:child_process';
import {mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {linkFindings, NAMED_LINK} from '../video/link-guard.mjs';

const frontend = resolve(import.meta.dirname, '../..');
const storyboardPath = join(frontend, 'demo/video/linkedin-storyboard.json');
const storyboard = JSON.parse(readFileSync(storyboardPath, 'utf8'));

test('storyboard keeps the disclosure, duration and recorded-scenario facts', () => {
  expect(storyboard.disclosure).toBe('Recorded AI agent execution · Simulated infrastructure');
  const total = storyboard.scenes.reduce((sum: number, scene: {duration: number}) => sum + scene.duration, 0);
  expect(total).toBe(storyboard.total_seconds);
  expect(total).toBeGreaterThanOrEqual(60);
  expect(total).toBeLessThanOrEqual(90);
  const text = JSON.stringify(storyboard.scenes);
  expect(text).toContain('24.8 seconds');
  expect(text).toContain('0 PROPOSALS · 0 EXECUTIONS');
  expect(text).toContain('needs_more_evidence');
});

test('storyboard names no public URL or domain', () => {
  expect(linkFindings(storyboard)).toEqual([]);
  expect(storyboard.scenes.at(-1).source).toContain('new public URL pending');
});

test('link guard catches hosts and addresses but not versions or figures', () => {
  for (const text of ['cloudpilot-investigator-demo.pages.dev', 'https://example.com/x', 'demo.example.co',
    'www.example', 'see localhost:4173', '127.0.0.1:4173/#/overview', 'cloudpilot.site']) {
    expect(text, text).toMatch(NAMED_LINK);
  }
  for (const text of ['v2.4.0', '24.8 seconds', '0.3 percent errors', '4,800 MS P95', 'needs_more_evidence',
    'OAuth-protected MCP tools', 'Portfolio demo preview — new public URL pending · static, read-only']) {
    expect(text, text).not.toMatch(NAMED_LINK);
  }
  const bad = structuredClone(storyboard);
  bad.disclosure = 'Recorded AI agent execution · demo.example.dev';
  expect(linkFindings(bad)).toEqual(['disclosure']);
});

test('card renderer refuses a storyboard that names a URL before launching a browser', () => {
  const scratch = mkdtempSync(join(tmpdir(), 'cloudpilot-storyboard-'));
  try {
    const bad = structuredClone(storyboard);
    bad.scenes[bad.scenes.length - 1].source = 'cloudpilot-investigator-demo.pages.dev · static, read-only';
    const path = join(scratch, 'storyboard.json');
    writeFileSync(path, JSON.stringify(bad));
    const result = spawnSync(process.execPath, [join(frontend, 'demo/render-video-cards.mjs'), scratch, path],
      {cwd: frontend, encoding: 'utf8', timeout: 20_000});
    expect(result.status).not.toBe(0);
    expect(result.stderr).toMatch(/must not name a URL/);
  } finally {
    rmSync(scratch, {recursive: true, force: true});
  }
});
