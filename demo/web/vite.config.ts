import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// The base UI and the shell are served as live source (not pre-bundled), as Sales serves the shell.
// /api goes to the demo backend (DEMO_API_URL), so the page and the API share one origin.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  optimizeDeps: { exclude: ['@uniops/shell', '@uniops/base-ui'] },
  server: {
    host: true,
    allowedHosts: true,
    port: Number(process.env.DEMO_WEB_PORT ?? 5199),
    strictPort: true,
    // xfwd: the browser's address in X-Forwarded-For (the api trusts it from this stack's network only: dev.sh)
    proxy: { '/api': { target: process.env.DEMO_API_URL ?? 'http://localhost:8799', changeOrigin: true, xfwd: true } },
  },
})
