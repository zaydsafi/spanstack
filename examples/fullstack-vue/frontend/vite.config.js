import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';

// /api is proxied to the Spanstack backend (spanstack dev on :8000), so the
// frontend can use a relative baseUrl and avoid CORS in development.
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://localhost:8000',
      '/ws': { target: 'ws://localhost:8000', ws: true },
    },
  },
});
