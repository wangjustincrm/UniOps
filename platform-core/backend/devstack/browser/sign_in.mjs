// PR 3a browser check (run by scripts/dev_browser.sh inside the Playwright image, --network host).
// A real Chromium signs in through the dev stack's Dex over HTTPS and exercises the cookie session the way the
// SPA will: Secure/HttpOnly cookies, CSRF on unsafe methods, logout, idle expiry and background requests.
// Prints one JSON line per check and a final {"summary": ...}; exits 1 when a check fails.
// The certificate is the stack's private CA, so the context sets ignoreHTTPSErrors; nothing else is relaxed.
import { chromium } from 'playwright-core'

const API = process.env.API_URL
const IDLE = Number(process.env.IDLE_SECONDS)
const results = []
const check = (name, ok, detail = '') => {
  results.push({ name, ok: Boolean(ok) })
  console.log(JSON.stringify({ check: name, ok: Boolean(ok), detail }))
}
const sleep = (s) => new Promise((r) => setTimeout(r, s * 1000))

// fetch from inside the page: same origin, cookies attached by the browser itself.
const call = (page, path, { method = 'GET', csrf = false, headers = {}, body } = {}) =>
  page.evaluate(async ({ path, method, csrf, headers, body }) => {
    const h = { ...headers }
    if (csrf) h['X-CSRF-Token'] = (document.cookie.match(/(?:^|; )__Host-csrf=([^;]*)/) || [])[1] || ''
    if (body !== undefined) h['Content-Type'] = 'application/json'
    const res = await fetch(path, { method, headers: h, body: body === undefined ? undefined : JSON.stringify(body) })
    const text = await res.text()
    let json = null
    try { json = JSON.parse(text) } catch { /* not JSON */ }
    return { status: res.status, json, actor: res.headers.get('x-actor'), compat: res.headers.get('x-api-compat') }
  }, { path, method, csrf, headers, body })

async function signIn(browser, email, password) {
  const context = await browser.newContext({ ignoreHTTPSErrors: true })
  const page = await context.newPage()
  await page.goto(API + '/')
  await page.click('#sign-in')
  await page.waitForURL((u) => u.href.startsWith(API + '/') || u.pathname.startsWith('/dex/auth'))
  if (!page.url().startsWith(API)) {
    await page.fill('#login', email)
    await page.fill('#password', password)
    await page.click('#submit-login')
  }
  await page.waitForURL((u) => u.href.startsWith(API + '/'))
  return { context, page }
}

const browser = await chromium.launch({ executablePath: process.env.CHROME })
try {
  // 1. Sign-in through Dex; the cookies the browser actually stored.
  let { context, page } = await signIn(browser, 'admin@example.test', process.env.ADMIN_PASSWORD)
  const cookies = await context.cookies(API)
  const session = cookies.find((c) => c.name === '__Host-session')
  const csrf = cookies.find((c) => c.name === '__Host-csrf')
  check('sign-in: __Host-session is Secure, HttpOnly, SameSite=Lax, Path=/, host-only',
    session && session.secure && session.httpOnly && session.sameSite === 'Lax' && session.path === '/' &&
    !session.domain.startsWith('.'), JSON.stringify(session && { ...session, value: '<hidden>' }))
  check('sign-in: __Host-csrf is Secure, readable, SameSite=Strict',
    csrf && csrf.secure && !csrf.httpOnly && csrf.sameSite === 'Strict')
  check('sign-in: login-state cookie is gone', !cookies.some((c) => c.name === '__Host-login'))
  const visible = await page.evaluate(() => document.cookie)
  check('page script sees the CSRF cookie but not the session cookie',
    visible.includes('__Host-csrf=') && !visible.includes('__Host-session='))
  let me = await call(page, '/api/v1/app-config')
  check('GET /api/v1/app-config as the signed-in admin: actor, X-Actor, X-Api-Compat',
    me.status === 200 && me.json.actor.displayName === 'Dev Admin' && /^[0-9a-f]{16}$/.test(me.actor || '') &&
    me.compat === '1', `${me.status} ${me.actor} ${me.compat}`)

  // 2. CSRF on an unsafe method.
  let r = await call(page, '/api/v1/dev/echo', { method: 'POST' })
  check('POST without X-CSRF-Token → 403 auth.csrf', r.status === 403 && r.json.code === 'auth.csrf', `${r.status}`)
  r = await call(page, '/api/v1/dev/echo', { method: 'POST', headers: { 'X-CSRF-Token': 'forged' } })
  check('POST with a foreign token → 403 auth.csrf', r.status === 403 && r.json.code === 'auth.csrf', `${r.status}`)
  r = await call(page, '/api/v1/dev/echo', { method: 'POST', csrf: true })
  check('POST with the CSRF cookie echoed → 200', r.status === 200, `${r.status}`)

  // 3. Logout: CSRF required; then cookies cleared and the session refused.
  r = await call(page, '/auth/logout', { method: 'POST' })
  check('logout without CSRF → 403, still signed in',
    r.status === 403 && (await call(page, '/api/v1/app-config')).status === 200, `${r.status}`)
  // Chromium consumes Clear-Site-Data and hides it from fetch(); the network layer still shows the header.
  const [wire] = await Promise.all([
    page.waitForResponse((res) => res.url() === API + '/auth/logout' && res.request().method() === 'POST'),
    (async () => { r = await call(page, '/auth/logout', { method: 'POST', csrf: true }) })(),
  ])
  const clear = (await wire.allHeaders())['clear-site-data']
  const left = (await context.cookies(API)).map((c) => c.name)
  check('logout → 204 + Clear-Site-Data "cache", both cookies removed from the browser',
    r.status === 204 && clear === '"cache"' && !left.includes('__Host-session') &&
    !left.includes('__Host-csrf'), `${r.status} ${clear} ${left}`)
  me = await call(page, '/api/v1/app-config')
  check('after logout GET /api/v1/app-config → 401 auth.required', me.status === 401 && me.json.code === 'auth.required')
  await context.close()

  // 4. The real catalog API: the viewer's create is refused, the admin's is stored (the shell checks the database).
  ;({ context, page } = await signIn(browser, 'viewer@example.test', process.env.VIEWER_PASSWORD))
  const refused = { cid: 'browser-v-' + Date.now(), code: 'BV' + Date.now().toString(36).toUpperCase() }
  r = await call(page, '/api/v1/catalog.category',
    { method: 'POST', csrf: true, headers: { 'X-Correlation-ID': refused.cid }, body: { code: refused.code, name: 'refused' } })
  check('viewer create → 403 permission.denied, correlationId = X-Correlation-ID',
    r.status === 403 && r.json.code === 'permission.denied' && r.json.correlationId === refused.cid, `${r.status}`)
  r = await call(page, '/api/v1/catalog.category')
  check('viewer list → 200', r.status === 200, `${r.status}`)
  await context.close()
  ;({ context, page } = await signIn(browser, 'admin@example.test', process.env.ADMIN_PASSWORD))
  const stored = { cid: 'browser-a-' + Date.now(), code: 'BA' + Date.now().toString(36).toUpperCase() }
  r = await call(page, '/api/v1/catalog.category',
    { method: 'POST', csrf: true, headers: { 'X-Correlation-ID': stored.cid }, body: { code: stored.code, name: 'stored' } })
  check('admin create → 201 with version 1', r.status === 201 && r.json.version === 1 && r.json.code === stored.code,
    `${r.status}`)
  console.log(JSON.stringify({ writes: { refused, stored } }))
  await context.close()

  // 5. Idle expiry: background requests do not keep the session alive; interactive ones do.
  ;({ context, page } = await signIn(browser, 'admin@example.test', process.env.ADMIN_PASSWORD))
  const step = IDLE / 4
  let alive = true
  for (let t = 0; t < IDLE + 2; t += step) {
    await sleep(step)
    const b = await call(page, '/api/v1/app-config', { headers: { 'X-Request-Kind': 'background' } })
    if (t + step < IDLE - 1) alive = alive && b.status === 200
  }
  me = await call(page, '/api/v1/app-config')
  check(`idle ${IDLE}s with only background requests → 401`, alive && me.status === 401, `${me.status}`)
  await context.close()

  ;({ context, page } = await signIn(browser, 'admin@example.test', process.env.ADMIN_PASSWORD))
  let kept = true
  for (let t = 0; t < IDLE * 1.5; t += IDLE / 2) {
    await sleep(IDLE / 2)
    kept = kept && (await call(page, '/api/v1/app-config')).status === 200
  }
  check(`interactive requests every ${IDLE / 2}s keep the session past ${IDLE}s`, kept)
  await sleep(IDLE + 1)
  check('then idle → 401', (await call(page, '/api/v1/app-config')).status === 401)
  await context.close()
} finally {
  await browser.close()
}
const failed = results.filter((x) => !x.ok).length
console.log(JSON.stringify({ summary: { checks: results.length, failed } }))
process.exit(failed ? 1 : 0)
