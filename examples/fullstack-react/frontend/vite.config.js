import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// /api is proxied to the Spanstack backend (spanstack dev on :8000), so the
// frontend can use a relative baseUrl and avoid CORS in development.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://localhost:8000',
      '/ws': { target: 'ws://localhost:8000', ws: true },
    },
  },
});
