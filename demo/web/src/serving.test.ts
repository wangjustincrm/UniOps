// The page's policy (review #4) where the page is served: the dev server and the preview take base-ui's pageHeaders()
// (vite.config.ts); nginx (demo/nginx.dev.conf, dev.sh up) cannot import it, so it must write the same string, on every
// location that answers with the page.
/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { contentSecurityPolicy } from '@uniops/base-ui/serving'

// node:fs, not ?raw: Vite's fs.allow reaches outside demo/web only from a workspace or git root, so a copy of the
// tree with no .git refused the import. \r: a checkout with core.autocrlf gives the .conf CRLF endings.
// (a path, not a URL: under jsdom URL is jsdom's own, which node:fs refuses)
const conf = readFileSync(join(import.meta.dirname, '../../nginx.dev.conf'), 'utf8').replace(/\r/g, '')

function locations(text: string): Map<string, string> {
  const out = new Map<string, string>()
  for (const m of text.matchAll(/location\s+([^{]+?)\s*\{([^}]*)\}/g)) out.set(m[1].trim(), m[2])
  return out
}

describe('nginx.dev.conf', () => {
  it('sends the base policy with the page, on every location that answers with it', () => {
    const page = [...locations(conf)].filter(([name, body]) => name.endsWith('/index.html') || /try_files[^;]*index\.html/.test(body))
    expect(page.map(([name]) => name).sort()).toEqual(['/', '= /auth/failed', '= /index.html'])
    for (const [name, body] of page) {
      const sent = [...body.matchAll(/add_header Content-Security-Policy "([^"]*)" always;/g)].map((m) => m[1])
      expect(sent, name).toEqual([contentSecurityPolicy()])
    }
  })

  it('sends no policy of its own on the api, the sign-in or the provider (their responses carry their own)', () => {
    for (const name of ['/api/', '/auth/', '/idp/']) {
      expect(locations(conf).get(name), name).not.toMatch(/Content-Security-Policy/)
    }
  })
})
