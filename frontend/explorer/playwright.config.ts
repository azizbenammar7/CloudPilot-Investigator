import {defineConfig} from '@playwright/test';
import {dirname, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const python = process.env.CLOUDPILOT_TEST_PYTHON || 'python';
process.env.CLOUDPILOT_EXPLORER_TEST_TOKEN = 'offline-browser-fixture';

export default defineConfig({
  testDir: './tests', timeout: 30_000,
  use: {baseURL: 'http://127.0.0.1:4186', browserName: 'chromium', channel: 'chrome'},
  webServer: {command: `${python} ../scripts/launch_trace_explorer.py --demo --port 4186`,
    cwd: resolve(here, '..'), url: 'http://127.0.0.1:4186/view/offline-browser-fixture',
    reuseExistingServer: !process.env.CI, timeout: 30_000},
});
