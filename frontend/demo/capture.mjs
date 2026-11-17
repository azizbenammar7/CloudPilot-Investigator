// Capture the reviewed public static preview after `npm run build:demo` and `python3 demo/serve.py`.
// Usage: node demo/capture.mjs /path/to/output. The Phase 4D captures in docs/screenshots are
// frozen evidence; this script refuses to write there.
import {chromium} from '@playwright/test';
import {mkdir} from 'node:fs/promises';
import {resolve} from 'node:path';
import {assertWritable} from './screenshot-output.mjs';

if (!process.argv[2]) throw new Error('Pass an output directory (docs/screenshots is frozen challenge evidence)');
const output = assertWritable(resolve(process.argv[2]), 'screenshots');
await mkdir(output, {recursive: true});
const browser = await chromium.launch({channel: 'chrome'});
try {
  for (const [device, viewport] of [
    ['desktop', {width: 1440, height: 900}],
    ['mobile', {width: 390, height: 844}],
  ]) {
    const page = await browser.newPage({viewport, deviceScaleFactor: 1});
    for (const view of ['overview', 'replay?step=15', 'safety', 'postmortem']) {
      await page.goto(`http://127.0.0.1:4173/#/${view}`, {waitUntil: 'networkidle'});
      const label = view.split('?')[0];
      await page.screenshot({path: resolve(output, `phase4d-${label}-${device}.png`), fullPage: true});
    }
    await page.close();
  }
} finally {
  await browser.close();
}
