import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Dev server proxies /api to the backend so the SPA stays same-origin (ARCHITECTURE 7.8, 10).
// API_PROXY_TARGET is set by compose.yaml (http://api:8000); it is read here on the server
// only and is not a VITE_* variable, so it never reaches the client bundle.
const apiProxyTarget = process.env.API_PROXY_TARGET ?? 'http://127.0.0.1:8000'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      '/api/': { target: apiProxyTarget },
    },
  },
})
