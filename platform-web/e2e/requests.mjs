// Stage 3 browser test: the life of a request with two people, against the real API (module `requests`). The viewer
// writes and submits; the admin, who also holds the writer's role, decides, and never their own.
import { chromium, devices } from 'playwright-core'

import { API, axe, check, finish, newContext, signIn, stamp, violations } from './lib.mjs'

const CATEGORY = `Wood ${stamp}`
const browser = await chromium.launch()
try {
  const adminContext = await newContext(browser)
  const admin = await adminContext.newPage()
  await signIn(admin, 'admin@example.test', process.env.ADMIN_PASSWORD)
  const post = (page, path, body) => page.evaluate(async ({ path, body }) => {
    const csrf = decodeURIComponent((document.cookie.match(/(?:^|; )__Host-csrf=([^;]*)/) || [])[1] || '')
    const r = await fetch('/api/v1/' + path, { method: 'POST', body: JSON.stringify(body), headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf } })
    return { status: r.status, body: await r.json() }
  }, { path, body })
  const category = (await post(admin, 'catalog.category', { code: `R${stamp}`, name: CATEGORY })).body

  // ── the writer ────────────────────────────────────────────────────────────────────────────────────────────
  const writerContext = await newContext(browser)
  const writer = await writerContext.newPage()
  await signIn(writer, 'viewer@example.test', process.env.VIEWER_PASSWORD)
  await writer.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Requests' }).click()
  await writer.getByRole('button', { name: 'New request' }).click()
  const form = writer.getByRole('dialog', { name: 'New request' })
  await form.getByLabel('Title').fill(`Pallets ${stamp}`)
  await form.getByRole('button', { name: 'Create' }).click()
  const field = form.getByRole('group', { name: 'Category' })
  await field.getByText('Enter a value.').waitFor()
  check('form: a missing reference is refused and takes the focus', await field.getByRole('button').evaluate((b) => b === document.activeElement))
  await axe(writer, 'new request with an error')
  await field.getByRole('button', { name: 'Choose… Category' }).click()
  const picker = writer.locator('[data-placement="catalog.category.list.picker"]')
  await picker.getByRole('searchbox').fill(`R${stamp}`)
  await picker.getByRole('searchbox').press('Enter')
  await picker.getByRole('rowheader', { name: `R${stamp}` }).click()
  await field.getByText(CATEGORY, { exact: true }).waitFor()
  check('form: the category is chosen from catalog\'s own list, inside the dialog', await form.isVisible())
  await form.getByRole('button', { name: 'Create' }).click()
  await writer.getByRole('heading', { name: `Pallets ${stamp}`, level: 1 }).waitFor()
  const url = writer.url()
  const submit = writer.getByRole('button', { name: 'Submit', exact: true })
  check('draft: the writer can change it and submit it', await submit.isEnabled() && await writer.getByLabel('Title').isVisible())
  await writer.getByLabel('Details').fill('For the trial')
  check('draft: submitting waits until the change is saved', await submit.isDisabled() && await writer.getByText('Save your changes first.').isVisible())
  await writer.getByRole('button', { name: 'Save' }).click()
  await writer.getByText('Saved.').waitFor()
  check('draft: after saving it can be submitted', await submit.isEnabled())
  await axe(writer, 'draft page')
  await submit.click()
  await writer.getByRole('dialog').getByRole('button', { name: 'Submit' }).click()
  await writer.getByText('Submit: done.').waitFor()
  const facts = writer.locator('.details').first()
  check('submitted: it is read only, with its category by name',
    (await writer.getByLabel('Title').count()) === 0 && (await facts.innerText()).includes(CATEGORY) && (await facts.innerText()).includes('Waiting for a decision'))
  check('submitted: without the approve key there is no button', (await writer.getByRole('button', { name: /Approve|Reject/ }).count()) === 0)
  check('submitted: focus stays at the result', await writer.evaluate(() => document.activeElement?.classList.contains('record-actions')))

  // ── the one who decides ───────────────────────────────────────────────────────────────────────────────────
  await admin.goto(`${API}/requests`)
  const list = admin.locator('[data-placement="requests.request.list.page"]')
  await list.getByRole('searchbox').fill(`Pallets ${stamp}`)
  await list.getByRole('searchbox').press('Enter')
  const row = list.getByRole('row', { name: new RegExp(`Pallets ${stamp}`) })
  await row.waitFor()
  check('list: category and status read as words', (await row.innerText()).includes(CATEGORY) && (await row.innerText()).includes('Waiting for a decision'))
  await axe(admin, 'request list')
  await row.getByRole('link').click()
  await admin.getByRole('button', { name: 'Reject' }).click()
  const ask = admin.getByRole('dialog')
  await ask.getByRole('button', { name: 'Reject' }).click()
  await ask.getByText('Enter a value.').waitFor()
  check('reject: a reason is required', true)
  await axe(admin, 'question')
  await admin.keyboard.press('Escape')
  await ask.waitFor({ state: 'detached' })
  check('reject: Escape changes nothing and focus returns', await admin.getByRole('button', { name: 'Reject' }).evaluate((b) => b === document.activeElement))

  // a second window decides first: the open question must not decide again
  const other = await adminContext.newPage()
  await other.goto(url)
  await other.getByRole('button', { name: 'Reject' }).waitFor()
  await admin.getByRole('button', { name: 'Approve' }).click()
  await ask.getByLabel('Reason').fill('Fine')
  await ask.getByRole('button', { name: 'Approve' }).click()
  await admin.getByText('Approve: done.').waitFor()
  const decided = await admin.locator('.details').first().innerText()
  check('approve: the page shows who decided and why', decided.includes('Approved') && decided.includes('Dev Admin') && decided.includes('Fine'))
  await other.getByRole('button', { name: 'Reject' }).click()
  await other.getByRole('dialog').getByLabel('Reason').fill('No')
  await other.getByRole('dialog').getByRole('button', { name: 'Reject' }).click()
  await other.getByRole('dialog').getByRole('alert').waitFor()
  check('conflict: the second decision is refused', (await other.getByRole('dialog').getByRole('alert').innerText()).includes('changed by someone else'))
  await other.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
  await other.locator('.details').getByText('Approved').waitFor()
  check('conflict: the page behind already shows the first decision', (await other.getByRole('button', { name: /Approve|Reject/ }).count()) === 0)

  // ── nobody decides their own ──────────────────────────────────────────────────────────────────────────────
  const own = (await post(admin, 'requests.request', { title: `Own ${stamp}`, categoryId: category.id })).body
  await post(admin, `requests.request/${own.id}/actions/submit`, { version: 1 })
  await admin.goto(`${API}/requests/${own.id}`)
  await admin.getByText('You wrote this request, so someone else must decide it.').waitFor()
  const forced = await post(admin, `requests.request/${own.id}/actions/approve`, { version: 2 })
  check('own request: no button, the reason is shown, and the server refuses a direct call',
    (await admin.getByRole('button', { name: /Approve|Reject/ }).count()) === 0 && forced.status === 422 && forced.body.code === 'sod.same_actor', JSON.stringify(forced))
  check('requests: zero CSP violations', (await violations(admin)).length === 0 && (await violations(writer)).length === 0)
  await adminContext.close()

  // ── 360 px ────────────────────────────────────────────────────────────────────────────────────────────────
  const { defaultBrowserType: _, ...phone } = devices['Pixel 5']
  const small = await newContext(browser, { ...phone, viewport: { width: 360, height: 740 } })
  const p = await small.newPage()
  await signIn(p, 'viewer@example.test', process.env.VIEWER_PASSWORD)
  for (const path of ['/requests', new URL(url).pathname]) {
    await p.goto(API + path)
    await p.getByRole('heading', { level: 1 }).waitFor()
    await p.waitForLoadState('networkidle')
    check(`phone: ${path.length > 10 ? 'the record' : 'the list'} does not scroll sideways`, await p.evaluate(() => document.documentElement.scrollWidth) <= 360)
  }
  await axe(p, 'request page at 360 px')
  await small.close()
} finally {
  await browser.close()
}
finish()
