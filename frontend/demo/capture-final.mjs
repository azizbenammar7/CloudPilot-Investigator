// Capture the built, local static reviewer demo. No backend or agent connection.
// Usage: node demo/capture-final.mjs [video-frames-dir] [--screenshots-dir DIR] [--print-paths]
// Screenshots go to docs/portfolio/phase-8a/screenshots unless --screenshots-dir names another
// directory. docs/screenshots holds the frozen submission screenshots and is always refused.
// --print-paths prints the planned output files as JSON and captures nothing.
import {chromium} from '@playwright/test';
import {mkdir} from 'node:fs/promises';
import {resolve} from 'node:path';
import {assertWritable, screenshotDir} from './screenshot-output.mjs';

const args = process.argv.slice(2);
const takeOption = name => {
  const index = args.indexOf(name);
  if (index < 0) return undefined;
  const value = args[index + 1];
  if (!value || value.startsWith('--')) throw new Error(`${name} needs a directory`);
  args.splice(index, 2);
  return value;
};
const requestedScreenshots = takeOption('--screenshots-dir');
const printOnly = args.includes('--print-paths');
const positional = args.filter(arg => arg !== '--print-paths');
if (positional.length > 1 || positional.some(arg => arg.startsWith('--'))) {
  throw new Error('Usage: node demo/capture-final.mjs [video-frames-dir] [--screenshots-dir DIR] [--print-paths]');
}
const docs = screenshotDir(requestedScreenshots);
const video = positional[0] ? assertWritable(resolve(positional[0]), 'video frames') : null;

const desktopShots = [
  ['overview','overview'], ['scenario-a','scenario-a'], ['replay','replay?step=24'],
  ['scenario-b','scenario-b'], ['safety','safety'],
].map(([name, route]) => ({route, path: resolve(docs, `final-${name}-desktop.png`)}));
const mobileShots = [['overview','overview'], ['scenario-b','scenario-b']]
  .map(([name, route]) => ({route, path: resolve(docs, `final-${name}-mobile.png`)}));
const frameShots = video ? [
  ['01-overview','overview'], ['02-scenario-a','scenario-a'],
  ['03-a-evidence','replay?step=20'], ['04-a-approval','replay?step=24'],
  ['05-a-execution','replay?step=32'], ['06-b-incident','scenario-b'],
  ['07-b-calls','scenario-b','.call-panel'],
  ['08-b-policy','scenario-b','.decision-detail'],
  ['09-b-unchanged','scenario-b','.b-comparison'],
  ['10-safety','safety'], ['11-postmortem','postmortem'],
  // Phase 8A LinkedIn cut: workflow strip, proposal, health check and evidence-status panel.
  ['12-how-it-works','overview','.pipeline'], ['13-a-proposal','replay?step=21'],
  ['14-a-health','replay?step=33'], ['15-evidence-status','overview','.overview-principle'],
].map(([name, route, selector]) => ({route, selector, path: resolve(video, `${name}.png`)})) : [];

if (printOnly) {
  console.log(JSON.stringify({
    screenshots: [...desktopShots, ...mobileShots].map(shot => shot.path),
    frames: frameShots.map(shot => shot.path),
  }, null, 2));
  process.exit(0);
}

await mkdir(docs, {recursive:true});
if (video) await mkdir(video, {recursive:true});
const base = 'http://127.0.0.1:4173/#/';
const browser = await chromium.launch({channel:'chrome'});
try {
  const desktop = await browser.newPage({viewport:{width:1440,height:900},deviceScaleFactor:1});
  for (const {route, path} of desktopShots) {
    await desktop.goto(base+route, {waitUntil:'networkidle'});
    await desktop.screenshot({path, fullPage:true});
  }
  await desktop.close();

  const mobile = await browser.newPage({viewport:{width:390,height:844},deviceScaleFactor:1});
  for (const {route, path} of mobileShots) {
    await mobile.goto(base+route, {waitUntil:'networkidle'});
    await mobile.screenshot({path, fullPage:true});
  }
  await mobile.close();

  if (frameShots.length) {
    const page = await browser.newPage({viewport:{width:1920,height:1080},deviceScaleFactor:1});
    for (const {route, selector, path} of frameShots) {
      await page.goto(base+route,{waitUntil:'networkidle'});
      if (selector) await page.locator(selector).evaluate(element => {
        document.documentElement.style.scrollBehavior = 'auto';
        window.scrollTo(0, window.scrollY + element.getBoundingClientRect().top - 135);
      });
      await page.screenshot({path});
    }
    await page.close();
  }
} finally {
  await browser.close();
}
