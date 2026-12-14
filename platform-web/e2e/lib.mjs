// Shared by the browser tests (scripts/e2e.sh): one JSON line per check, sign-in, axe, CSP watch, request counting.
import { readFileSync } from 'node:fs'

export const API = process.env.API_URL
const AXE = readFileSync(new URL('./node_modules/axe-core/axe.min.js', import.meta.url), 'utf8')
export const results = []
export const check = (name, ok, detail = '') => {
  results.push({ name, ok: Boolean(ok) })
  console.log(JSON.stringify({ check: name, ok: Boolean(ok), detail: String(detail).slice(0, 400) }))
}
export const stamp = Date.now().toString(36).toUpperCase()

// CSP violations are counted from before any page script runs (init scripts are not subject to the CSP).
const WATCH = `window.__csp = []; document.addEventListener('securitypolicyviolation', (e) =>
  window.__csp.push(e.violatedDirective + ' ' + (e.blockedURI || 'inline') + ' ' + (e.sample || '')))`

export async function newContext(browser, options = {}) {
  const context = await browser.newContext({ ignoreHTTPSErrors: true, ...options })
  await context.addInitScript(WATCH)
  return context
}

export async function signIn(page, email, password) {
  await page.goto(API + '/')
  await page.click('#sign-in')
  await page.waitForURL((u) => u.href.startsWith(API + '/') || u.pathname.startsWith('/dex/auth'))
  if (!page.url().startsWith(API)) {
    await page.fill('#login', email)
    await page.fill('#password', password)
    await page.click('#submit-login')
  }
  await page.waitForURL((u) => u.href.startsWith(API + '/catalog/categories'))
  await page.getByRole('heading', { name: 'Categories' }).waitFor()
}

export async function violations(page) {
  return page.evaluate(() => window.__csp ?? ['no watcher'])
}

export async function axe(page, label) {
  // a dialog fades in (the shell's modal-in): measured half-faded, its colours fail contrast that the finished one passes
  await page.evaluate(() => Promise.all(document.getAnimations()
    .filter((a) => a.effect?.getComputedTiming().endTime !== Infinity)   // a spinner never ends
    .map((a) => a.finished.catch(() => {}))))
  const r = await page.evaluate(async (src) => {
    // evaluated through the DevTools protocol: not an inline script, so the CSP is not involved
    if (!window.axe) (0, eval)(src)
    const out = await window.axe.run(document, { resultTypes: ['violations'] })
    return out.violations.map((v) => `${v.id}×${v.nodes.length}`)
  }, AXE)
  check(`axe 0 violations: ${label}`, r.length === 0, r.join(', '))
}

export function countRequests(page, method, pathPart) {
  const seen = []
  page.on('request', (req) => {
    if (req.method() === method && new URL(req.url()).pathname.startsWith(pathPart)) seen.push(req)
  })
  return seen
}

/** Prints the summary and ends the run: 1 when a check failed. */
export function finish() {
  const failed = results.filter((r) => !r.ok).length
  console.log(JSON.stringify({ summary: { checks: results.length, failed } }))
  process.exit(failed ? 1 : 0)
}
