#!/usr/bin/env node
// The style hashes of the deployment CSP (DECISIONS row 58: strict `style-src 'self'`, hashes as the fallback,
// never 'unsafe-inline'; owner 2026-12-08 for React Aria).
//
// React Aria creates two fixed <style> elements: `usePress` (touch-action, every browser) and `usePreventScroll`
// (overscroll-behavior, iOS WebKit only). Their text is fixed in the locked version, so each is allowed by its
// SHA-256 and index.html stays static (no nonce, no copy of the package's CSS).
//
//   node scripts/csp-hashes.mjs           prints the hashes read from node_modules
//   node scripts/csp-hashes.mjs --check   fails when csp.json differs, or when the installed packages create a
//                                         <style> anywhere else (an upgrade that changes or adds one is caught)
import { createHash } from 'node:crypto'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'

const ROOT = new URL('..', import.meta.url).pathname
const SOURCES = {
  'react-aria/usePress': 'node_modules/react-aria/dist/private/interactions/usePress.mjs',
  'react-aria/usePreventScroll': 'node_modules/react-aria/dist/private/overlays/usePreventScroll.mjs',
}

function styleText(file) {
  const src = readFileSync(join(ROOT, file), 'utf8')
  const m = [...src.matchAll(/style\.textContent = `([\s\S]*?)`\.trim\(\)/g)]
  if (m.length !== 1) throw new Error(`csp.style_source_changed: ${file} has ${m.length} style texts`)
  return m[0][1].replace(/\$\{([^}]+)\}/g, (_, name) => {
    const c = src.match(new RegExp(`const ${name.replace(/\$/g, '\\$')} = '([^']*)'`))
    if (!c) throw new Error(`csp.style_source_changed: ${file} interpolates ${name}`)
    return c[1]
  }).trim()
}

function* walk(dir) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    if (statSync(p).isDirectory()) yield* walk(p)
    else if (p.endsWith('.mjs')) yield p
  }
}

const hashes = Object.fromEntries(Object.entries(SOURCES).map(([k, f]) => [k,
  `sha256-${createHash('sha256').update(styleText(f), 'utf8').digest('base64')}`]))

if (process.argv.includes('--check')) {
  const injectors = []
  for (const pkg of ['react-aria', 'react-aria-components', 'react-stately', '@react-aria', '@react-stately']) {
    const dir = join(ROOT, 'node_modules', pkg)
    try { statSync(dir) } catch { continue }
    for (const f of walk(dir)) if (/createElement\(['"]style['"]\)/.test(readFileSync(f, 'utf8'))) injectors.push(f.slice(ROOT.length))
  }
  const known = new Set(Object.values(SOURCES))
  const unknown = injectors.filter((f) => !known.has(f))
  const csp = JSON.parse(readFileSync(join(ROOT, 'csp.json'), 'utf8'))
  const listed = csp.styleHashes ?? {}
  const differs = JSON.stringify(listed) !== JSON.stringify(hashes)
  if (unknown.length || differs) {
    if (unknown.length) console.error(`[csp] unknown <style> injector(s): ${unknown.join(', ')}`)
    if (differs) console.error(`[csp] csp.json styleHashes differ from the installed packages:\n${JSON.stringify(hashes, null, 2)}`)
    process.exit(1)
  }
  console.log('[csp] ok: two known injectors, hashes match csp.json')
} else {
  console.log(JSON.stringify(hashes, null, 2))
}
