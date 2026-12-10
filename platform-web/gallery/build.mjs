// `npm run gallery`: builds the gallery into dist-gallery/ as two self-contained pages (index.html, and phone.html,
// the phone samples index.html frames). No server is needed to open them.
import { readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import { build } from 'vite'

const root = fileURLToPath(new URL('..', import.meta.url))
const out = join(root, 'dist-gallery')
await build({ configFile: join(root, 'vite.config.ts'), root: join(root, 'gallery'), base: './', logLevel: 'warn',
  build: { outDir: out, emptyOutDir: true, chunkSizeWarningLimit: 2000 } })
const assets = readdirSync(join(out, 'assets'))
const one = (ext) => {
  const found = assets.filter((f) => f.endsWith(ext))
  if (found.length !== 1) throw new Error(`gallery: expected one ${ext} file, found ${found.length}`)
  return readFileSync(join(out, 'assets', found[0]), 'utf8')
}
const js = one('.js').replaceAll('</script', '<\\/script')
const css = one('.css')
let page = readFileSync(join(out, 'index.html'), 'utf8')
  .replace(/<script type="module"[^>]*><\/script>\s*/, '').replace(/<link rel="stylesheet"[^>]*>\s*/, '')
if (/\.\/assets\//.test(page)) throw new Error('gallery: a file reference was left in the page')
page = page.replace('</head>', () => `<style>${css}</style>\n  </head>`).replace('</body>', () => `<script type="module">${js}</script>\n  </body>`)
writeFileSync(join(out, 'index.html'), page)
writeFileSync(join(out, 'phone.html'), page.replace('<html lang="en">', '<html lang="en" data-view="phone">').replace('<title>Component Gallery', '<title>Phone Samples'))
rmSync(join(out, 'assets'), { recursive: true })
console.log(`[gallery] dist-gallery/index.html and phone.html (${Math.round(page.length / 1024)} KB each)`)
