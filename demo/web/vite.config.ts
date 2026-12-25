import { readFileSync } from 'node:fs'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { pageHeaders } from '@uniops/base-ui/serving'

// The base UI and the shell are served as live source (not pre-bundled), as Sales serves the shell.
// /api and /auth go to the demo backend (DEMO_API_URL), so the page, the API and the sign-in's cookies share one
// origin; /auth/failed is the page's own screen (P1.3 §6.5); /idp is the provider the api hosts. DEMO_TLS_DIR: https
// with a certificate there (the sign-in's __Host- cookies need it; dev.sh's dev header does not set it).
const tls = process.env.DEMO_TLS_DIR
const api = process.env.DEMO_API_URL ?? 'http://localhost:8799'
export default defineConfig({
  plugins: [react(), tailwindcss()],
  // React Flow (behind the diagrams) needs a CommonJS module, which the dev server can only serve pre-bundled; found
  // through base-ui it is not, and the page went blank there (a build never had this).
  optimizeDeps: { exclude: ['@uniops/shell', '@uniops/base-ui'], include: ['@xyflow/react'] },
  server: {
    host: true,
    allowedHosts: true,
    port: Number(process.env.DEMO_WEB_PORT ?? 5199),
    strictPort: true,
    // the page's policy (review #4: only the page frames itself); dev: the refresh preamble and hot reload's socket
    headers: pageHeaders({ dev: true }),
    https: tls ? { cert: readFileSync(`${tls}/server.crt`), key: readFileSync(`${tls}/server.key`) } : undefined,
    // xfwd: the browser's address in X-Forwarded-For (the api trusts it from this stack's network only: dev.sh)
    proxy: {
      '/api': { target: api, changeOrigin: true, xfwd: true },
      '/auth': { target: api, changeOrigin: true, xfwd: true,
        bypass: (req) => (req.url?.startsWith('/auth/failed') ? '/index.html' : undefined) },
      '/idp': { target: api, changeOrigin: true, xfwd: true },
    },
  },
  preview: { headers: pageHeaders() },
})
