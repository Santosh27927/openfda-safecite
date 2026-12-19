import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

const apiProxy = { '/api': process.env.VITE_API_PROXY_TARGET || 'http://localhost:8000' };

export default defineConfig({
  plugins: [react()],
  server: { proxy: apiProxy },
  preview: { proxy: apiProxy },
  test: { environment: 'jsdom', setupFiles: './src/tests/setup.ts' },
});
