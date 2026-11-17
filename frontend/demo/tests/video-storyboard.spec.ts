// Static checks on the private LinkedIn candidate storyboard. No browser, network or rendering.
import {test, expect} from '@playwright/test';
import {spawnSync} from 'node:child_process';
import {mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';

const frontend = resolve(import.meta.dirname, '../..');
const storyboardPath = join(frontend, 'demo/video/linkedin-storyboard.json');
const storyboard = JSON.parse(readFileSync(storyboardPath, 'utf8'));
const TEXT_FIELDS = ['section', 'title', 'body', 'callout', 'caption', 'source', 'narration'];
// Any URL, bare host name or public-hosting domain. A future public URL must be verified before it is named.
const LINK = /https?:\/\/|www\.|pages\.dev|\b[a-z0-9-]+\.(?:com|dev|app|io|net|org|ai)\b/i;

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
  for (const [index, scene] of storyboard.scenes.entries()) {
    for (const field of TEXT_FIELDS) expect(scene[field], `scene ${index + 1} ${field}`).not.toMatch(LINK);
  }
  expect(storyboard.scenes.at(-1).source).toContain('new public URL pending');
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
