// PR 4 browser test (DELIVERY_PLAN PR 4 + the owner's review of 2026-12-08), run by scripts/e2e.sh inside the
// Playwright image (--network host) against a running dev stack that serves platform-web/dist.
//
// Prints one JSON line per check, then {"writes": …} for the shell's database check and {"summary": …}.
import { chromium, firefox, webkit, devices } from 'playwright-core'
import { readFileSync } from 'node:fs'

const API = process.env.API_URL
const AXE = readFileSync(new URL('./node_modules/axe-core/axe.min.js', import.meta.url), 'utf8')
const results = []
const check = (name, ok, detail = '') => {
  results.push({ name, ok: Boolean(ok) })
  console.log(JSON.stringify({ check: name, ok: Boolean(ok), detail: String(detail).slice(0, 400) }))
}
const stamp = Date.now().toString(36).toUpperCase()

// CSP violations are counted from before any page script runs (init scripts are not subject to the CSP).
const WATCH = `window.__csp = []; document.addEventListener('securitypolicyviolation', (e) =>
  window.__csp.push(e.violatedDirective + ' ' + (e.blockedURI || 'inline') + ' ' + (e.sample || '')))`

async function newContext(browser, options = {}) {
  const context = await browser.newContext({ ignoreHTTPSErrors: true, ...options })
  await context.addInitScript(WATCH)
  return context
}

async function signIn(page, email, password) {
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

async function violations(page) {
  return page.evaluate(() => window.__csp ?? ['no watcher'])
}

async function axe(page, label) {
  const r = await page.evaluate(async (src) => {
    // evaluated through the DevTools protocol: not an inline script, so the CSP is not involved
    if (!window.axe) (0, eval)(src)
    const out = await window.axe.run(document, { resultTypes: ['violations'] })
    return out.violations.map((v) => `${v.id}×${v.nodes.length}`)
  }, AXE)
  check(`axe 0 violations: ${label}`, r.length === 0, r.join(', '))
}

function countRequests(page, method, pathPart) {
  const seen = []
  page.on('request', (req) => {
    if (req.method() === method && new URL(req.url()).pathname.startsWith(pathPart)) seen.push(req)
  })
  return seen
}

const browser = await chromium.launch()
const writes = {}
let created = null
try {
  // ── 1. admin: list, create in the dialog (one click after the last correction = one request) ──────────────
  let context = await newContext(browser)
  let page = await context.newPage()
  const docResponse = page.waitForResponse((r) => r.url() === API + '/' && r.request().resourceType() === 'document')
  await signIn(page, 'admin@example.test', process.env.ADMIN_PASSWORD)
  const policy = (await (await docResponse).allHeaders())['content-security-policy'] ?? ''
  const hashes = JSON.parse(readFileSync(new URL('../csp.json', import.meta.url), 'utf8')).styleHashes
  check('the SPA is served with the csp.json policy (style-src self + the two React Aria hashes, no unsafe-inline)',
    /style-src 'self' 'sha256-[^']+' 'sha256-[^']+'/.test(policy) && Object.values(hashes).every((h) => policy.includes(h)) &&
    !policy.includes('unsafe-inline'), policy)
  await axe(page, 'category list (admin)')

  await page.getByRole('button', { name: 'New category' }).click()
  const dialog = page.getByRole('dialog', { name: 'New category' })
  await dialog.waitFor()
  check('the generated form gives Code and Name text inputs',
    await dialog.getByRole('textbox', { name: 'Code' }).getAttribute('type') === 'text' &&
    await dialog.getByRole('textbox', { name: 'Name' }).getAttribute('type') === 'text')
  check('dialog: focus moved into the form', await page.evaluate(() =>
    document.activeElement?.getAttribute('name') === 'code'))
  await axe(page, 'create dialog open')
  const posts = countRequests(page, 'POST', '/api/v1/catalog.category')
  await dialog.getByRole('button', { name: 'Create' }).click()
  check('dialog: empty submit shows both errors and sends nothing',
    (await dialog.getByText('Enter a value.').count()) === 2 && posts.length === 0)
  const code = 'E' + stamp
  await dialog.getByRole('textbox', { name: 'Code' }).fill(code)
  await dialog.getByRole('textbox', { name: 'Name' }).fill('Created ' + stamp)
  // the mouse click right after correcting the last field (the spike's lost-click case)
  await dialog.getByRole('button', { name: 'Create' }).click()
  await page.waitForURL((u) => u.pathname.startsWith('/catalog/categories/') && !u.pathname.endsWith('/categories/'))
  await page.getByText('Saved.').waitFor()
  check('dialog: the first click after the last correction sends exactly one create', posts.length === 1, posts.length)
  created = page.url().split('/').pop()
  writes.created = { id: created, code }

  // ── 2. admin: edit on the page; one click = one PATCH with the read version and the changed field only ───────
  await page.getByRole('heading', { name: 'Created ' + stamp }).waitFor()
  await axe(page, 'category record page (admin)')
  const patches = countRequests(page, 'PATCH', '/api/v1/catalog.category/')
  const name = page.getByRole('textbox', { name: 'Name' })
  await name.fill('')
  await page.getByRole('button', { name: 'Save' }).click()
  check('page: a cleared required field is refused before any request',
    (await page.getByText('Enter a value.').count()) === 1 && patches.length === 0)
  await name.fill('Edited ' + stamp)
  await page.getByRole('button', { name: 'Save' }).click()
  await page.getByRole('heading', { name: 'Edited ' + stamp }).waitFor()
  check('page: the first click after the last correction sends exactly one PATCH', patches.length === 1, patches.length)
  const sent = patches[0] ? JSON.parse(patches[0].postData() ?? '{}') : {}
  check('page: the PATCH body is the read version plus the changed field only',
    JSON.stringify(sent) === JSON.stringify({ version: 1, name: 'Edited ' + stamp }), JSON.stringify(sent))
  await page.reload()
  await page.getByRole('heading', { name: 'Edited ' + stamp }).waitFor()
  const reread = await page.evaluate(async (id) => (await fetch(`/api/v1/catalog.category/${id}`)).json(), created)
  check('after a reload the edit persists (UI and API)', reread.name === 'Edited ' + stamp && reread.version === 2,
    JSON.stringify({ name: reread.name, version: reread.version }))
  writes.edited = { id: created, name: 'Edited ' + stamp }
  check('admin pages: zero CSP violations (Chromium)', (await violations(page)).length === 0, (await violations(page)).join(' | '))
  await context.close()

  // ── 3. viewer: no create button, no form, a direct call is refused by the API ───────────────────────────
  context = await newContext(browser)
  page = await context.newPage()
  await signIn(page, 'viewer@example.test', process.env.VIEWER_PASSWORD)
  await page.getByRole('link', { name: code }).waitFor()
  check('viewer: the list shows the record but no "New category" button',
    (await page.getByRole('button', { name: 'New category' }).count()) === 0)
  await axe(page, 'category list (viewer)')
  await page.getByRole('link', { name: code }).click()
  await page.getByRole('heading', { name: 'Edited ' + stamp }).waitFor()
  check('viewer: the record page shows details, not a form', (await page.getByRole('textbox').count()) === 0)
  await axe(page, 'category record page (viewer)')
  const direct = await page.evaluate(async () => {
    const csrf = (document.cookie.match(/(?:^|; )__Host-csrf=([^;]*)/) || [])[1] || ''
    const cid = 'e2e-viewer-' + Date.now()
    const r = await fetch('/api/v1/catalog.category', { method: 'POST', body: JSON.stringify({ code: 'VX' + Date.now(), name: 'x' }),
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf, 'X-Correlation-ID': cid } })
    return { status: r.status, code: (await r.json()).code, cid }
  })
  check('viewer: a direct API create is 403 permission.denied', direct.status === 403 && direct.code === 'permission.denied',
    JSON.stringify(direct))
  writes.refused = { cid: direct.cid }
  check('viewer pages: zero CSP violations (Chromium)', (await violations(page)).length === 0, (await violations(page)).join(' | '))
  await context.close()

  // ── 4. account switch with a late answer of the previous account ─────────────────────────────────────
  context = await newContext(browser)
  const tab1 = await context.newPage()
  await signIn(tab1, 'admin@example.test', process.env.ADMIN_PASSWORD)
  const adminTag = await tab1.locator('[data-actor-tag]').getAttribute('data-actor-tag')
  await tab1.goto(`${API}/catalog/categories/${created}`)
  await tab1.getByRole('textbox', { name: 'Name' }).waitFor()
  let held = null
  let release
  const released = new Promise((r) => { release = r })
  await tab1.route('**/api/v1/catalog.category/*', async (route) => {
    if (route.request().method() !== 'PATCH') return route.continue()
    const response = await route.fetch()          // the server answers the admin's PATCH now ...
    held = { tag: response.headers()['x-actor'] }
    await released                                 // ... but the tab receives it only after the switch
    await route.fulfill({ response })
  })
  await tab1.getByRole('textbox', { name: 'Name' }).fill('Late ' + stamp)
  await tab1.getByRole('button', { name: 'Save' }).click()
  while (!held) await tab1.waitForTimeout(50)
  const tab2 = await context.newPage()             // another tab of the same browser signs in as the viewer
  await tab2.goto(`${API}/auth/login?return_to=/`)
  await tab2.waitForURL((u) => u.href.startsWith(API + '/') || u.pathname.startsWith('/dex/auth'))
  if (!tab2.url().startsWith(API)) {
    await tab2.fill('#login', 'viewer@example.test')
    await tab2.fill('#password', process.env.VIEWER_PASSWORD)
    await tab2.click('#submit-login')
  }
  await tab2.getByRole('heading', { name: 'Categories' }).waitFor()
  const viewerTag = await tab2.locator('[data-actor-tag]').getAttribute('data-actor-tag')
  await tab1.evaluate(() => window.dispatchEvent(new Event('focus')))   // focus revalidation of /app-config
  await tab1.locator(`[data-actor-tag="${viewerTag}"]`).waitFor()
  // From here on every DOM change is checked: a brief flash of the admin's form or of "Saved." would pass an
  // end-state check, so each mutation records whether either was on the page at that moment.
  await tab1.evaluate(() => {
    window.__flash = { saved: 0, form: 0, mutations: 0 }
    const note = (observed) => {
      if (observed) window.__flash.mutations += 1                // counts only what the observer saw
      if (document.body.innerText.includes('Saved.')) window.__flash.saved += 1
      if (document.querySelector('input:not([type]), input[type="text"], textarea, [role="textbox"]')) window.__flash.form += 1
    }
    note(false)                                                 // the state at release time
    new MutationObserver(() => note(true)).observe(document, { subtree: true, childList: true, characterData: true, attributes: true })
  })
  release()
  await tab1.waitForTimeout(1500)
  // Proof that the observer is live: a marker added now must be counted (else zero flashes proves nothing).
  const flash = await tab1.evaluate(async () => {
    const before = window.__flash.mutations
    document.body.appendChild(Object.assign(document.createElement('i'), { hidden: true }))
    await new Promise((r) => setTimeout(r, 50))
    return { ...window.__flash, observerLive: window.__flash.mutations > before }
  })
  check('switch: neither the admin form nor "Saved." appears, not even for a moment, after the late answer lands',
    flash.saved === 0 && flash.form === 0 && flash.observerLive, JSON.stringify(flash))
  check('switch: the held answer belongs to the previous account', held.tag === adminTag && adminTag !== viewerTag,
    JSON.stringify({ held: held.tag, adminTag, viewerTag }))
  const after = { viewer: await tab1.getByText('Dev Viewer').count(), textboxes: await tab1.getByRole('textbox').count(),
    saved: await tab1.getByText('Saved.').count(), url: tab1.url(), text: (await tab1.locator('main').innerText()).slice(0, 200) }
  check('switch: tab 1 now shows the viewer, with no form and no "Saved." from the late answer',
    after.viewer === 1 && after.textboxes === 0 && after.saved === 0, JSON.stringify(after))
  // Without the fence the late answer would land in the viewer's cache (an admin record whose _allowed.update is
  // true: the form would come back) and the still-mounted page would show "Saved.": both are checked above.
  await context.close()

  // ── 4b. the fence itself: the tab still believes it is the admin; the next answer is the viewer's ─────────
  // (no focus revalidation here: only the X-Actor check can tell the tab that the account changed)
  context = await newContext(browser)
  const t1 = await context.newPage()
  await signIn(t1, 'admin@example.test', process.env.ADMIN_PASSWORD)
  await t1.getByRole('button', { name: 'New category' }).waitFor()
  const t2 = await context.newPage()
  await t2.goto(`${API}/auth/login?return_to=/`)
  await t2.waitForURL((u) => u.href.startsWith(API + '/') || u.pathname.startsWith('/dex/auth'))
  if (!t2.url().startsWith(API)) {
    await t2.fill('#login', 'viewer@example.test')
    await t2.fill('#password', process.env.VIEWER_PASSWORD)
    await t2.click('#submit-login')
  }
  await t2.getByRole('heading', { name: 'Categories' }).waitFor()
  const before = await t1.getByText('Dev Admin').count()
  await t1.getByRole('button', { name: 'Refresh' }).click()       // an interactive list read, answered for the viewer
  await t1.getByText('Dev Viewer').waitFor({ timeout: 10000 }).catch(() => {})
  const fenced = { before, viewer: await t1.getByText('Dev Viewer').count(), admin: await t1.getByText('Dev Admin').count(),
    create: await t1.getByRole('button', { name: 'New category' }).count() }
  check('fence: an answer for another account switches the tab to that account (no mixed admin header with viewer data)',
    fenced.before === 1 && fenced.viewer === 1 && fenced.admin === 0 && fenced.create === 0, JSON.stringify(fenced))
  await context.close()

  // ── 4c. a late /app-config answer of the previous account (review of d3c26121, finding 1) ──────────
  // tab 1's admin revalidation is answered by the server but held; the viewer's revalidation answers first; then the
  // held admin answer is released: the tab must stay the viewer (tag, header and permissions).
  context = await newContext(browser)
  const c1 = await context.newPage()
  await signIn(c1, 'admin@example.test', process.env.ADMIN_PASSWORD)
  const adminTag4c = await c1.locator('[data-actor-tag]').getAttribute('data-actor-tag')
  let heldConfig = null
  let releaseConfig
  const configReleased = new Promise((r) => { releaseConfig = r })
  let armed = true
  await c1.route('**/api/v1/app-config', async (route) => {
    if (!armed) return route.continue()
    armed = false
    const response = await route.fetch()           // answered now, as the admin ...
    heldConfig = { tag: response.headers()['x-actor'] }
    await configReleased                           // ... delivered only after the viewer's answer
    await route.fulfill({ response })
  })
  await c1.evaluate(() => window.dispatchEvent(new Event('focus')))
  while (!heldConfig) await c1.waitForTimeout(50)
  const c2 = await context.newPage()
  await c2.goto(`${API}/auth/login?return_to=/`)
  await c2.waitForURL((u) => u.href.startsWith(API + '/') || u.pathname.startsWith('/dex/auth'))
  if (!c2.url().startsWith(API)) {
    await c2.fill('#login', 'viewer@example.test')
    await c2.fill('#password', process.env.VIEWER_PASSWORD)
    await c2.click('#submit-login')
  }
  await c2.getByRole('heading', { name: 'Categories' }).waitFor()
  const viewerTag4c = await c2.locator('[data-actor-tag]').getAttribute('data-actor-tag')
  await c1.evaluate(() => window.dispatchEvent(new Event('focus')))      // the newer bootstrap: the viewer
  await c1.locator(`[data-actor-tag="${viewerTag4c}"]`).waitFor()
  // Every actor tag the tab shows from now on is recorded: an old client switches back to the admin for a moment
  // and then heals itself on the next request, so the end state alone would not show the bug.
  await c1.evaluate(() => {
    window.__tags = []
    const note = () => { for (const el of document.querySelectorAll('[data-actor-tag]')) window.__tags.push(el.getAttribute('data-actor-tag')) }
    new MutationObserver(note).observe(document, { subtree: true, childList: true, attributes: true, attributeFilter: ['data-actor-tag'] })
  })
  releaseConfig()
  await c1.waitForTimeout(1500)
  const late4c = { held: heldConfig.tag, adminTag: adminTag4c, viewerTag: viewerTag4c,
    tag: await c1.locator('[data-actor-tag]').getAttribute('data-actor-tag'),
    viewer: await c1.getByText('Dev Viewer').count(), admin: await c1.getByText('Dev Admin').count(),
    create: await c1.getByRole('button', { name: 'New category' }).count(),
    shown: [...new Set(await c1.evaluate(() => window.__tags))] }
  check('late /app-config: the held answer is the admin\'s', late4c.held === adminTag4c && adminTag4c !== viewerTag4c,
    JSON.stringify(late4c))
  check('late /app-config: the tab never shows the admin again, not even for a moment, after the admin answer lands',
    !late4c.shown.includes(adminTag4c), JSON.stringify(late4c.shown))
  check('late /app-config: the tab stays the viewer (tag, header, no create button) after the admin answer lands',
    late4c.tag === viewerTag4c && late4c.viewer === 1 && late4c.admin === 0 && late4c.create === 0, JSON.stringify(late4c))
  await context.close()

  // ── 4d. a late 401 of the previous account (review of 9bf719b9, case 2) ────────────────────────────
  // the admin's PATCH is held and answered 401 without X-Actor only after the tab became the viewer: the tab must
  // stay signed in as the viewer.
  context = await newContext(browser)
  const d1 = await context.newPage()
  await signIn(d1, 'admin@example.test', process.env.ADMIN_PASSWORD)
  await d1.goto(`${API}/catalog/categories/${created}`)
  await d1.getByRole('textbox', { name: 'Name' }).waitFor()
  let patchHeld = false
  let release401
  const released401 = new Promise((r) => { release401 = r })
  await d1.route('**/api/v1/catalog.category/*', async (route) => {
    if (route.request().method() !== 'PATCH') return route.continue()
    patchHeld = true
    await released401
    await route.fulfill({ status: 401, contentType: 'application/problem+json',
      body: JSON.stringify({ type: 'about:blank', title: 'Signed out', status: 401, code: 'auth.session_expired' }) })
  })
  await d1.getByRole('textbox', { name: 'Name' }).fill('Late401 ' + stamp)
  await d1.getByRole('button', { name: 'Save' }).click()
  while (!patchHeld) await d1.waitForTimeout(50)
  const d2 = await context.newPage()
  await d2.goto(`${API}/auth/login?return_to=/`)
  await d2.waitForURL((u) => u.href.startsWith(API + '/') || u.pathname.startsWith('/dex/auth'))
  if (!d2.url().startsWith(API)) {
    await d2.fill('#login', 'viewer@example.test')
    await d2.fill('#password', process.env.VIEWER_PASSWORD)
    await d2.click('#submit-login')
  }
  await d2.getByRole('heading', { name: 'Categories' }).waitFor()
  const viewerTag4d = await d2.locator('[data-actor-tag]').getAttribute('data-actor-tag')
  await d1.evaluate(() => window.dispatchEvent(new Event('focus')))
  await d1.locator(`[data-actor-tag="${viewerTag4d}"]`).waitFor()
  release401()
  await d1.waitForTimeout(1000)
  const late401 = { tag: await d1.locator('[data-actor-tag]').getAttribute('data-actor-tag').catch(() => null),
    signIn: await d1.locator('#sign-in').count(), viewer: await d1.getByText('Dev Viewer').count() }
  check('late 401: the previous account\'s 401 does not sign the viewer out of the tab',
    late401.tag === viewerTag4d && late401.signIn === 0 && late401.viewer === 1, JSON.stringify(late401))
  await context.close()

  // ── 5. CSP on the other engines: Firefox, and WebKit as an iPhone (the usePreventScroll <style> branch) ───
  for (const [label, engine, options, ios] of [
    ['Firefox', firefox, {}, false],
    ['WebKit as iPhone', webkit, { ...devices['iPhone 13'] }, true],
  ]) {
    const b = await engine.launch()
    try {
      const ctx = await newContext(b, options)
      if (ios) {
        await ctx.addInitScript(() => {
          Object.defineProperty(Navigator.prototype, 'platform', { get: () => 'iPhone' })
          window.__styles = []
          new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach((n) => {
            if (n.nodeName === 'STYLE') window.__styles.push(n.textContent)
          }))).observe(document, { childList: true, subtree: true })
        })
      }
      const p = await ctx.newPage()
      await signIn(p, 'admin@example.test', process.env.ADMIN_PASSWORD)
      await p.getByRole('button', { name: 'New category' }).click()
      await p.getByRole('dialog', { name: 'New category' }).waitFor()
      await p.keyboard.press('Escape')
      await p.getByRole('dialog').waitFor({ state: 'detached' })
      const v = await violations(p)
      if (ios) {
        const styles = await p.evaluate(() => window.__styles)
        check('WebKit as iPhone: the iOS-only overscroll <style> was created (the branch ran)',
          styles.some((s) => s.includes('overscroll-behavior')), styles.join(' | '))
      }
      check(`${label}: zero CSP violations (list, dialog open and closed)`, v.length === 0, v.join(' | '))
      await ctx.close()
    } finally {
      await b.close()
    }
  }
} finally {
  await browser.close()
}
console.log(JSON.stringify({ writes }))
const failed = results.filter((r) => !r.ok).length
console.log(JSON.stringify({ summary: { checks: results.length, failed } }))
process.exit(failed ? 1 : 0)
