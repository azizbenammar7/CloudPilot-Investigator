import {defineConfig} from 'vite';
import {resolve} from 'node:path';

export default defineConfig({
  root: resolve(__dirname, 'reviewer'),
  build: {outDir: resolve(__dirname, 'dist-reviewer'), emptyOutDir: true},
  server: {host: '127.0.0.1', proxy: {'/api': process.env.CLOUDPILOT_API_PROXY_TARGET || 'http://127.0.0.1:8000'}},
});
