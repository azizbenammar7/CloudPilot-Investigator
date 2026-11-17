// Capture the reviewed public static preview after `npm run build:demo` and `python3 demo/serve.py`.
// Usage: node demo/capture.mjs /path/to/output [--print-paths]. The Phase 4D captures in
// docs/screenshots are frozen evidence; this script refuses to write there.
// --print-paths prints the planned output files as JSON and captures nothing.
import {chromium} from '@playwright/test';
import {mkdir} from 'node:fs/promises';
import {resolve} from 'node:path';
import {assertWritable} from './screenshot-output.mjs';

const args = process.argv.slice(2);
const printOnly = args.includes('--print-paths');
const [target, ...extra] = args.filter(arg => arg !== '--print-paths');
if (!target || extra.length) throw new Error('Pass an output directory (docs/screenshots is frozen challenge evidence)');
const output = assertWritable(resolve(target), 'screenshots');

const devices = [['desktop', {width: 1440, height: 900}], ['mobile', {width: 390, height: 844}]];
const views = ['overview', 'replay?step=15', 'safety', 'postmortem'];
const plan = devices.flatMap(([device, viewport]) => views.map(view =>
  ({viewport, view, path: resolve(output, `phase4d-${view.split('?')[0]}-${device}.png`)})));
if (printOnly) {
  console.log(JSON.stringify({screenshots: plan.map(shot => shot.path)}, null, 2));
  process.exit(0);
}

await mkdir(output, {recursive: true});
const browser = await chromium.launch({channel: 'chrome'});
try {
  for (const [, viewport] of devices) {
    const page = await browser.newPage({viewport, deviceScaleFactor: 1});
    for (const {view, path} of plan.filter(shot => shot.viewport === viewport)) {
      await page.goto(`http://127.0.0.1:4173/#/${view}`, {waitUntil: 'networkidle'});
      await page.screenshot({path, fullPage: true});
    }
    await page.close();
  }
} finally {
  await browser.close();
}
