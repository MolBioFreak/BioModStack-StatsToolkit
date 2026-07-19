import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 18180,
    proxy: {
      '/health': 'http://127.0.0.1:18181',
      '/api': 'http://127.0.0.1:18181',
    },
  },
});
