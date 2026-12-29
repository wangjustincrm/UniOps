// The production nginx snippets (serving/nginx/) send the page policy contentSecurityPolicy() gives, word for word, and
// no dev allowance; the example server block includes them where they belong. nginx cannot import the policy, so
// this test is what keeps the two from drifting (as demo/web/src/serving.test.ts does for nginx.dev.conf).
import { describe, expect, it } from 'vitest'
import { contentSecurityPolicy } from './index.js'

// \r: a checkout with core.autocrlf gives the .conf files CRLF endings
const raw = import.meta.glob<string>('./nginx/*.conf', { query: '?raw', import: 'default', eager: true })
const file = (name: string) => {
  const text = raw[`./nginx/${name}`]
  if (text === undefined) throw new Error(`no serving/nginx/${name}`)
  return text.replace(/\r/g, '')
}
// the lines nginx reads: comments dropped
const code = (text: string) => text.split('\n').map((l) => l.replace(/#.*$/, '').trim()).filter(Boolean)
const headers = (text: string) => code(text).flatMap((l) => {
  const m = /^add_header\s+(\S+)\s+"([^"]*)"\s+always;$/.exec(l)
  return m ? [[m[1], m[2]] as const] : []
})

function locations(text: string): Map<string, string> {
  const out = new Map<string, string>()
  for (const m of code(text).join('\n').matchAll(/location\s+([^{]+?)\s*\{([^}]*)\}/g)) out.set(m[1].trim(), m[2])
  return out
}

describe('serving/nginx/page-headers.conf', () => {
  const page = file('page-headers.conf')

  it('sends the base policy exactly, with HSTS, nosniff and a same-origin referrer, and nothing else', () => {
    expect(headers(page)).toEqual([
      ['Content-Security-Policy', contentSecurityPolicy()],
      ['Strict-Transport-Security', 'max-age=31536000'],
      ['X-Content-Type-Options', 'nosniff'],
      ['Referrer-Policy', 'same-origin'],
    ])
    expect(code(page).length).toBe(4)   // every line nginx reads is one of the four
  })

  it('makes no dev allowance: the dev policy differs, the production one has none of it', () => {
    const csp = headers(page)[0][1]
    expect(csp).not.toBe(contentSecurityPolicy({ dev: true }))           // admit: the dev policy is another string
    const directive = (name: string) => csp.split('; ').find((d) => d.startsWith(`${name} `))
    expect(directive('script-src')).toBe("script-src 'self'")           // no inline script (the refresh preamble)
    expect(directive('connect-src')).toBe("connect-src 'self'")         // no hot-reload websocket
    expect(directive('frame-ancestors')).toBe("frame-ancestors 'self'")
    for (const dev of ['ws:', 'wss:', "'unsafe-eval'", 'localhost', '127.0.0.1', 'http:']) expect(csp, dev).not.toContain(dev)
  })

  it('never sends no-referrer (a browser then posts the sign-in form with Origin: null, which is refused)', () => {
    expect(page).not.toMatch(/Referrer-Policy\s+"no-referrer"/)
  })
})

describe('serving/nginx/proxied-headers.conf', () => {
  it('adds only HSTS to what the api answers (the api sets its own policy and referrer)', () => {
    expect(headers(file('proxied-headers.conf'))).toEqual([['Strict-Transport-Security', 'max-age=31536000']])
    expect(code(file('proxied-headers.conf')).length).toBe(1)
  })
})

describe('serving/nginx/example.conf', () => {
  const all = locations(file('example.conf'))

  it('includes the page headers on every location that answers with the page, and on the assets', () => {
    const page = [...all].filter(([name, body]) => name.endsWith('/index.html') || /try_files[^;]*index\.html/.test(body))
    expect(page.map(([name]) => name).sort()).toEqual(['/', '= /auth/failed', '= /index.html'])
    for (const [name, body] of [...page, ['/assets/', all.get('/assets/') ?? ''] as const]) {
      expect(body, name).toMatch(/include \S+\/serving\/nginx\/page-headers\.conf;/)
      expect(body, name).not.toMatch(/Content-Security-Policy/)    // the policy only from the snippet
    }
  })

  it('includes only the proxied headers on the api, the sign-in and the provider', () => {
    for (const name of ['/api/', '/auth/', '/idp/']) {
      const body = all.get(name) ?? ''
      expect(body, name).toMatch(/include \S+\/serving\/nginx\/proxied-headers\.conf;/)
      expect(body, name).not.toMatch(/page-headers|Content-Security-Policy|Referrer-Policy/)
    }
  })

  it('names every location it has in one of the two lists', () => {
    expect([...all.keys()].sort()).toEqual(['/', '/api/', '/assets/', '/auth/', '/idp/', '= /auth/failed', '= /index.html'])
  })
})
