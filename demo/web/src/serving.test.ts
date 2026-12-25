// The page's policy (review #4) where the page is served: the dev server and the preview take base-ui's pageHeaders()
// (vite.config.ts); nginx (demo/nginx.dev.conf, dev.sh up) cannot import it, so it must write the same string, on every
// location that answers with the page.
import { describe, expect, it } from 'vitest'
import { contentSecurityPolicy } from '@uniops/base-ui/serving'
import conf from '../../nginx.dev.conf?raw'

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
