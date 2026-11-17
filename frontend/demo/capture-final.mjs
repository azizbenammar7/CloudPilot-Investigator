// Capture the built, local static reviewer demo. No backend or agent connection.
import {chromium} from '@playwright/test';
import {mkdir} from 'node:fs/promises';
import {resolve} from 'node:path';

const docs = resolve(import.meta.dirname, '../../docs/screenshots');
const video = process.argv[2] ? resolve(process.argv[2]) : null;
await mkdir(docs, {recursive:true});
if (video) await mkdir(video, {recursive:true});
const base = 'http://127.0.0.1:4173/#/';
const browser = await chromium.launch({channel:'chrome'});
try {
  const desktop = await browser.newPage({viewport:{width:1440,height:900},deviceScaleFactor:1});
  for (const [name, route] of [
    ['overview','overview'], ['scenario-a','scenario-a'], ['replay','replay?step=24'],
    ['scenario-b','scenario-b'], ['safety','safety'],
  ]) {
    await desktop.goto(base+route, {waitUntil:'networkidle'});
    await desktop.screenshot({path:resolve(docs,`final-${name}-desktop.png`),fullPage:true});
  }
  await desktop.close();

  const mobile = await browser.newPage({viewport:{width:390,height:844},deviceScaleFactor:1});
  for (const [name, route] of [['overview','overview'],['scenario-b','scenario-b']]) {
    await mobile.goto(base+route, {waitUntil:'networkidle'});
    await mobile.screenshot({path:resolve(docs,`final-${name}-mobile.png`),fullPage:true});
  }
  await mobile.close();

  if (video) {
    const page = await browser.newPage({viewport:{width:1920,height:1080},deviceScaleFactor:1});
    const shots = [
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
    ];
    for (const [name,route,selector] of shots) {
      await page.goto(base+route,{waitUntil:'networkidle'});
      if (selector) await page.locator(selector).evaluate(element => {
        document.documentElement.style.scrollBehavior = 'auto';
        window.scrollTo(0, window.scrollY + element.getBoundingClientRect().top - 135);
      });
      await page.screenshot({path:resolve(video,`${name}.png`)});
    }
    await page.close();
  }
} finally {
  await browser.close();
}
