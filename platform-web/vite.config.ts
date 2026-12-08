import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'

export default defineConfig({
  root: 'app',
  plugins: [react()],
  resolve: { alias: { '@platform/web': fileURLToPath(new URL('./src/index.ts', import.meta.url)) } },
  build: { outDir: '../dist', emptyOutDir: true, assetsInlineLimit: 0, modulePreload: { polyfill: false } },
  test: { root: '.', environment: 'jsdom', environmentOptions: { jsdom: { url: 'https://app.test/' } },
    include: ['src/**/*.test.ts', 'src/**/*.test.tsx'] },
})
