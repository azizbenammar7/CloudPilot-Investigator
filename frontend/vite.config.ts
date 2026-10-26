import { defineConfig } from 'vite';
export default defineConfig({server: {proxy: {'/api':process.env.CLOUDPILOT_API_PROXY_TARGET || 'http://localhost:8000'}}});
