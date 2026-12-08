import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// CSP_FALLBACK=1 builds the documented Base UI CSP path: <CSPProvider disableStyleElements>
// (see src/main.tsx); the scrollbar rule it would inject lives in src/app.css.
const fallback = process.env.CSP_FALLBACK === '1';

export default defineConfig({
  plugins: [react()],
  define: { __CSP_FALLBACK__: JSON.stringify(fallback) },
  build: { assetsInlineLimit: 0, outDir: fallback ? 'dist-csp' : 'dist' },
});
