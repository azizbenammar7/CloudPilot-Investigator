// Output directories for the demo capture scripts.
// docs/screenshots and docs/evidence hold frozen challenge evidence: no capture may write there.
import {existsSync, realpathSync} from 'node:fs';
import {basename, dirname, isAbsolute, relative, resolve, sep} from 'node:path';

const repo = resolve(import.meta.dirname, '../..');
export const FROZEN_EVIDENCE_DIRS = [resolve(repo, 'docs/screenshots'), resolve(repo, 'docs/evidence')];
export const PORTFOLIO_SCREENSHOT_DIR = resolve(repo, 'docs/portfolio/phase-8a/screenshots');

// Canonical path of the nearest existing ancestor plus the missing tail. Resolves symlinks and,
// on case-insensitive file systems, letter case, so an alias of a frozen directory is caught.
function canonical(path) {
  let current = resolve(path);
  const tail = [];
  while (!existsSync(current) && dirname(current) !== current) {
    tail.unshift(basename(current));
    current = dirname(current);
  }
  return resolve(realpathSync.native(current), ...tail);
}

function within(path, parent) {
  const rel = relative(parent, path);
  return rel === '' || (rel !== '..' && !rel.startsWith(`..${sep}`) && !isAbsolute(rel));
}

export function assertWritable(path, label) {
  const target = canonical(path);
  for (const frozen of FROZEN_EVIDENCE_DIRS) {
    if (within(target, canonical(frozen))) {
      throw new Error(`Refusing to write ${label} into frozen challenge evidence (${relative(repo, frozen)}); choose another directory`);
    }
  }
  return resolve(path);
}

export const screenshotDir = requested =>
  assertWritable(requested ? resolve(requested) : PORTFOLIO_SCREENSHOT_DIR, 'screenshots');
