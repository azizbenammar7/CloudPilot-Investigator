import {defineConfig} from 'vite';
import {resolve} from 'node:path';

// A distinct Vite root and public directory keep operational frontend code,
// VITE_API_URL, the dev proxy, and root .env files outside this build graph.
export default defineConfig({
  root: resolve(__dirname, 'demo'),
  publicDir: resolve(__dirname, 'demo/public'),
  build: {outDir: resolve(__dirname, 'dist-demo'), emptyOutDir: true},
});
