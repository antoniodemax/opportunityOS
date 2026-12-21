import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { devServerHeaders, previewHeaders } from './src/security/csp.ts'

// Dev server proxies /api to the backend so the SPA stays same-origin (ARCHITECTURE 7.8, 10).
// API_PROXY_TARGET is set by compose.yaml (http://api:8000); it is read here on the server
// only and is not a VITE_* variable, so it never reaches the client bundle.
const apiProxyTarget = process.env.API_PROXY_TARGET ?? 'http://127.0.0.1:8000'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Portfolio demo build (VITE_DEMO_MODE=1): in-browser mock API, see src/demo/demoFetch.ts.
  define: { __DEMO__: JSON.stringify(process.env.VITE_DEMO_MODE === '1') },
  build: {
    // Inline assets would become data: URLs; keep everything as same-origin files so the
    // strict CSP (img-src/font-src 'self') is the only policy that matters.
    assetsInlineLimit: 0,
  },
  server: {
    // Dev CSP with the two documented dev-only exceptions (src/security/csp.ts DEV_CSP).
    headers: devServerHeaders(),
    proxy: {
      '/api/': { target: apiProxyTarget },
    },
  },
  preview: {
    // `vite preview` serves the production build under the strict production CSP
    // (P1-T13 item 6a): no 'unsafe-inline' for scripts or styles.
    headers: previewHeaders(),
    proxy: {
      '/api/': { target: apiProxyTarget },
    },
  },
})
