// The page's own response headers (review #4): whatever serves the app's page (the Vite dev server, a preview, nginx,
// the edge) sends these with it. Plain JavaScript so a vite.config.ts loads it without a build.
//
//   import { pageHeaders } from '@uniops/base-ui/serving'
//   server: { headers: pageHeaders({ dev: true }) }, preview: { headers: pageHeaders() }
//
// frame-ancestors: only the page's own origin may frame it (no other site can put it under a click trap), plus the
// origins the app names (a portal that embeds it). The rest keeps the page to its own origin: scripts from itself
// only, no plugins, no <base> elsewhere. `dev`: the dev server's own needs — the React refresh preamble is an inline
// script, and hot reload talks over a websocket. A server that cannot import this (nginx) writes the same string:
// the app's test compares the two.

const ORIGIN = /^https?:\/\/[a-z0-9.-]+(:\d{1,5})?$/i

function origins(list, what) {
  for (const o of list) {
    if (typeof o !== 'string' || !ORIGIN.test(o)) throw new Error(`pageHeaders: ${what} takes origins (https://host[:port]), not ${JSON.stringify(o)}`)
  }
  return list
}

/** The Content-Security-Policy of the app's page. */
export function contentSecurityPolicy({ frameAncestors = [], connect = [], dev = false } = {}) {
  const directives = {
    'default-src': ["'self'"],
    'script-src': ["'self'", ...(dev ? ["'unsafe-inline'"] : [])],
    // Radix's scroll lock and the dev server put <style> elements in the page
    'style-src': ["'self'", "'unsafe-inline'"],
    'img-src': ["'self'", 'data:', 'blob:'],
    'font-src': ["'self'", 'data:'],
    'connect-src': ["'self'", ...origins(connect, 'connect'), ...(dev ? ['ws:', 'wss:'] : [])],
    'frame-src': ["'self'", 'blob:'],   // the file viewer's PDF
    'worker-src': ["'self'", 'blob:'],
    'object-src': ["'none'"],
    'base-uri': ["'self'"],
    'frame-ancestors': ["'self'", ...origins(frameAncestors, 'frameAncestors')],
  }
  return Object.entries(directives).map(([name, values]) => `${name} ${values.join(' ')}`).join('; ')
}

/** The headers the page is served with. */
export function pageHeaders(options = {}) {
  return { 'Content-Security-Policy': contentSecurityPolicy(options) }
}
