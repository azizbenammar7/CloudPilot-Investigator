// Capture local static-demo motion using browser frames, then encode with system FFmpeg.
// Usage: node demo/record-final-clips.mjs /absolute/path/to/video-final
import {chromium} from '@playwright/test';
import {mkdir} from 'node:fs/promises';
import {resolve} from 'node:path';
import {spawnSync} from 'node:child_process';

if (!process.argv[2]) throw new Error('Pass an output directory');
const output = resolve(process.argv[2], 'screen-clips');
await mkdir(output,{recursive:true});
const base = 'http://127.0.0.1:4173/#/';
const browser = await chromium.launch({channel:'chrome'});
try {
  const capture = async (name, route, action) => {
    const frames = resolve(output,`${name}-frames`);
    await mkdir(frames,{recursive:true});
    const page = await browser.newPage({viewport:{width:1920,height:1080},deviceScaleFactor:1});
    await page.goto(base+route,{waitUntil:'networkidle'});
    for (let frame=0;frame<144;frame++) {
      await action(page,frame);
      await page.screenshot({path:resolve(frames,`${String(frame).padStart(4,'0')}.jpg`),type:'jpeg',quality:88});
    }
    await page.close();
    const encoded = spawnSync('ffmpeg',['-y','-hide_banner','-loglevel','error','-framerate','12',
      '-i',resolve(frames,'%04d.jpg'),'-c:v','libx264','-preset','veryfast','-crf','20',
      '-pix_fmt','yuv420p','-r','24',resolve(output,`${name}.mp4`)],{stdio:'inherit'});
    if (encoded.status!==0) throw new Error(`FFmpeg failed for ${name}`);
  };
  await capture('scenario-a-replay','replay?step=20',async (page,frame) => {
    if (frame===48) await page.goto(base+'replay?step=24',{waitUntil:'networkidle'});
    if (frame===96) await page.goto(base+'replay?step=32',{waitUntil:'networkidle'});
  });
  await capture('scenario-b-evidence','scenario-b',async (page,frame) => {
    const selectors = {24:'.call-panel',68:'.decision-detail',108:'.b-comparison'};
    const selector=selectors[frame];
    if (selector) await page.locator(selector).evaluate(element => {
      window.scrollTo({top:window.scrollY+element.getBoundingClientRect().top-155,behavior:'smooth'});
    });
  });
} finally {
  await browser.close();
}
