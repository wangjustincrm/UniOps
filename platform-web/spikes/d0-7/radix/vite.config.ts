import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';

// RADIX_SHIM=1 builds the documented fallback: react-style-singleton is replaced
// by a CSSOM implementation that toggles a class on <html> (see src/shim).
const shim = process.env.RADIX_SHIM === '1';

export default defineConfig({
  plugins: [react()],
  resolve: shim
    ? { alias: { 'react-style-singleton': fileURLToPath(new URL('./src/shim/react-style-singleton.ts', import.meta.url)) } }
    : {},
  build: { assetsInlineLimit: 0, outDir: shim ? 'dist-shim' : 'dist' },
});
