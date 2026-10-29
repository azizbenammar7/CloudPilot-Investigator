import {defineConfig} from '@playwright/test';
import {dirname, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  testDir: './tests',
  timeout: 30_000,
  use: {baseURL: 'http://127.0.0.1:4185', browserName: 'chromium', channel: 'chrome'},
  webServer: {
    command: 'node_modules/.bin/vite preview --config vite.reviewer.config.ts --host 127.0.0.1 --port 4185',
    cwd: resolve(here, '..'),
    url: 'http://127.0.0.1:4185',
    reuseExistingServer: !process.env.CI,
    timeout: 30_000,
  },
});
