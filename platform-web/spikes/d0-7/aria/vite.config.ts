import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';

// CSP_FALLBACK=1: React Aria's usePress injects <style id="react-aria-pressable-style">
// unless an element with that id already exists. The fallback ships the same rule as a
// static stylesheet carrying that id, so the injection is skipped.
const fallback = process.env.CSP_FALLBACK === '1';
const pressableSheet: Plugin = {
  name: 'pressable-sheet',
  transformIndexHtml: () => [
    { tag: 'link', attrs: { rel: 'stylesheet', id: 'react-aria-pressable-style', href: '/react-aria-pressable.css' }, injectTo: 'head' },
  ],
};

export default defineConfig({
  plugins: [react(), ...(fallback ? [pressableSheet] : [])],
  build: { assetsInlineLimit: 0, outDir: fallback ? 'dist-csp' : 'dist' },
});
