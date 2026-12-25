// The page's headers (review #4): who may frame the page, and the dev server's exceptions kept to the dev server.
import { describe, expect, it } from 'vitest'
import { contentSecurityPolicy, pageHeaders } from './index.js'

const directive = (csp: string, name: string) => csp.split('; ').find((d) => d.startsWith(`${name} `))

describe('pageHeaders', () => {
  it('lets only the page itself frame it, unless the app names another origin', () => {
    expect(directive(contentSecurityPolicy(), 'frame-ancestors')).toBe("frame-ancestors 'self'")
    expect(directive(contentSecurityPolicy({ frameAncestors: ['https://portal.example.com'] }), 'frame-ancestors'))
      .toBe("frame-ancestors 'self' https://portal.example.com")
  })

  it('keeps the inline script and the websocket to the dev server', () => {
    const served = contentSecurityPolicy(), dev = contentSecurityPolicy({ dev: true })
    expect(directive(served, 'script-src')).toBe("script-src 'self'")                       // deny: no inline script
    expect(directive(dev, 'script-src')).toBe("script-src 'self' 'unsafe-inline'")           // admit: the refresh preamble
    expect(directive(served, 'connect-src')).toBe("connect-src 'self'")
    expect(directive(dev, 'connect-src')).toBe("connect-src 'self' ws: wss:")
    expect(directive(dev, 'frame-ancestors')).toBe("frame-ancestors 'self'")                 // dev is framed no wider
  })

  it('refuses anything but an origin, so nothing can be added to the policy through an option', () => {
    for (const bad of ['*', "'unsafe-inline'", 'https://a.example; script-src *', 'portal.example.com', 'https://a.example/path']) {
      expect(() => contentSecurityPolicy({ frameAncestors: [bad] }), bad).toThrow(/takes origins/)
      expect(() => contentSecurityPolicy({ connect: [bad] }), bad).toThrow(/takes origins/)
    }
    expect(directive(contentSecurityPolicy({ connect: ['https://api.example.com:8443'] }), 'connect-src'))
      .toBe("connect-src 'self' https://api.example.com:8443")
  })

  it('is one header: the policy', () => {
    expect(pageHeaders()).toEqual({ 'Content-Security-Policy': contentSecurityPolicy() })
    expect(contentSecurityPolicy()).toContain("object-src 'none'")
    expect(contentSecurityPolicy()).toContain("base-uri 'self'")
  })
})
