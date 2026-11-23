import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  base: './', // dist/ is loaded from file:// by Electron
  cacheDir: '/mnt/anvil/cache/vite-app',
  server: { host: '127.0.0.1', port: 5173, strictPort: true },
  test: { environment: 'node', include: ['test/**/*.test.ts'] },
});
