import {defineConfig} from 'vite';
import {resolve} from 'node:path';

export default defineConfig({
  root: resolve(__dirname, 'explorer'),
  base: '/',
  build: {outDir: resolve(__dirname, 'dist-explorer'), emptyOutDir: true},
  server: {host: '127.0.0.1'},
});
