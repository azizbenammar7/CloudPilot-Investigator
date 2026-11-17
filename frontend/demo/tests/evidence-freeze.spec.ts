// Negative controls: capture scripts must never write into frozen challenge evidence.
// These tests spawn the real scripts in a planning or refusal mode; no browser capture runs.
import {test, expect} from '@playwright/test';
import {createHash} from 'node:crypto';
import {spawnSync} from 'node:child_process';
import {mkdtempSync, readFileSync, rmSync, symlinkSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {basename, isAbsolute, join, relative, resolve} from 'node:path';

const frontend = resolve(import.meta.dirname, '../..');
const repo = resolve(frontend, '..');
const frozenDir = resolve(repo, 'docs/screenshots');
const portfolioDir = resolve(repo, 'docs/portfolio/phase-8a/screenshots');

// SHA-256 of the submitted screenshots on `main` at 51da172 (git blobs 881ccd4, ab16056, 20dac69, bcb3791, 0b08c13, f199c25, 7ee4a45).
const FROZEN = {
  'final-overview-desktop.png': '2b762844fb56ff99a862f639253c763e922c6b67dbedc564ecfb511e45846d4a',
  'final-overview-mobile.png': 'a0ff5732394d377c082f1daf52797e27e1f7fbad64bb7bf5c473fc6b84878b6d',
  'final-replay-desktop.png': 'bbea5da36949ed6ac3df7f00c50ec5fb1de3122e44f0501e04e11eca06b3615f',
  'final-safety-desktop.png': '2dd91a40b3e83a61f107e968c4ad504b760a8a17e0b3b9f20cb4dd62c52bbee4',
  'final-scenario-a-desktop.png': '8cae6ce8bb2993c63d9b07a519ade8baa2a1801456e774268b84f1f5b7a7ca89',
  'final-scenario-b-desktop.png': '325c54491075f3fbb5e844be058a6d645036a611dcb1d46d97efc300f78fef94',
  'final-scenario-b-mobile.png': 'ef56526a63582bbc2d274296769b07fda9362b1c062ea657eb412e61b9bbbabd',
};

const frozenHashes = () => Object.fromEntries(Object.keys(FROZEN).map(name =>
  [name, createHash('sha256').update(readFileSync(join(frozenDir, name))).digest('hex')]));
const within = (path: string, parent: string) => {
  const rel = relative(parent, path);
  return rel === '' || (!rel.startsWith('..') && !isAbsolute(rel));
};
const run = (script: string, args: string[]) =>
  spawnSync(process.execPath, [join(frontend, 'demo', script), ...args], {cwd: frontend, encoding: 'utf8', timeout: 20_000});

test('frozen challenge screenshots still match the submitted evidence', () => {
  expect(frozenHashes()).toEqual(FROZEN);
});

test('Phase 8A capture targets only the portfolio directory by default', () => {
  const frames = mkdtempSync(join(tmpdir(), 'cloudpilot-frames-'));
  try {
    const result = run('capture-final.mjs', [frames, '--print-paths']);
    expect(result.status, result.stderr).toBe(0);
    const plan = JSON.parse(result.stdout) as {screenshots: string[]; frames: string[]};
    expect(plan.screenshots).toHaveLength(7);
    expect(plan.frames).toHaveLength(15);
    for (const path of plan.screenshots) expect(within(path, portfolioDir), path).toBe(true);
    for (const path of plan.frames) expect(within(path, frames), path).toBe(true);
    for (const path of [...plan.screenshots, ...plan.frames]) expect(within(path, frozenDir), path).toBe(false);
  } finally {
    rmSync(frames, {recursive: true, force: true});
  }
  expect(frozenHashes()).toEqual(FROZEN);
});

test('capture scripts refuse frozen evidence directories before capturing', () => {
  const scratch = mkdtempSync(join(tmpdir(), 'cloudpilot-guard-'));
  const alias = join(scratch, 'alias');
  symlinkSync(frozenDir, alias);
  try {
    // Every case uses --print-paths: the guard runs before that branch, and if it ever regressed the
    // script would only print a plan instead of overwriting the frozen files during the test.
    const refusals: [string, string[]][] = [
      ['capture-final.mjs', ['--screenshots-dir', '../docs/screenshots', '--print-paths']],
      ['capture-final.mjs', ['--screenshots-dir', '../docs/portfolio/../screenshots/nested', '--print-paths']],
      ['capture-final.mjs', ['--screenshots-dir', '../docs/evidence/screenshots', '--print-paths']],
      ['capture-final.mjs', ['--screenshots-dir', alias, '--print-paths']],
      ['capture-final.mjs', ['../docs/screenshots', '--print-paths']],
      ['capture.mjs', ['--print-paths']],
      ['capture.mjs', ['../docs/screenshots', '--print-paths']],
      ['capture.mjs', [alias, '--print-paths']],
    ];
    for (const [script, args] of refusals) {
      const result = run(script, args);
      expect(result.status, `${script} ${args.join(' ')}`).not.toBe(0);
      expect(result.stderr, `${script} ${args.join(' ')}`).toMatch(/frozen challenge evidence|Pass an output directory/);
    }
  } finally {
    rmSync(scratch, {recursive: true, force: true});
  }
  expect(frozenHashes()).toEqual(FROZEN);
});

test('video frames named by the storyboard are all produced by the capture plan', () => {
  const frames = mkdtempSync(join(tmpdir(), 'cloudpilot-frames-'));
  try {
    const plan = JSON.parse(run('capture-final.mjs', [frames, '--print-paths']).stdout) as {frames: string[]};
    const storyboard = JSON.parse(readFileSync(join(frontend, 'demo/video/linkedin-storyboard.json'), 'utf8'));
    const names = new Set(plan.frames.map(path => basename(path)));
    for (const scene of storyboard.scenes) expect(names.has(scene.image), scene.image).toBe(true);
  } finally {
    rmSync(frames, {recursive: true, force: true});
  }
});
