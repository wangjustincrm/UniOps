import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'

export default defineConfig({
  root: 'app',
  plugins: [react(), tailwindcss()],
  resolve: { alias: [
    // exact matches: '@platform/web/generated' must not resolve to 'src/index.ts/generated'
    { find: /^@platform\/web\/generated$/, replacement: fileURLToPath(new URL('./src/generated.ts', import.meta.url)) },
    { find: /^@platform\/web$/, replacement: fileURLToPath(new URL('./src/index.ts', import.meta.url)) },
  ] },
  build: { outDir: '../dist', emptyOutDir: true, assetsInlineLimit: 0, modulePreload: { polyfill: false } },
  test: { root: '.', environment: 'jsdom', environmentOptions: { jsdom: { url: 'https://app.test/' } },
    include: ['src/**/*.test.ts', 'src/**/*.test.tsx'] },
})
