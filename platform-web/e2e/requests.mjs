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
  const post = (page, path, body, key) => page.evaluate(async ({ path, body, key }) => {
    const csrf = decodeURIComponent((document.cookie.match(/(?:^|; )__Host-csrf=([^;]*)/) || [])[1] || '')
    const r = await fetch('/api/v1/' + path, { method: 'POST', body: JSON.stringify(body), headers: {
      'Content-Type': 'application/json', 'X-CSRF-Token': csrf, ...(key ? { 'Idempotency-Key': key } : {}) } })
    return { status: r.status, body: await r.json() }
  }, { path, body, key })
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
  // a draft without lines is not submitted: the server says why, in the question
  await submit.click()
  await writer.getByRole('dialog').getByRole('button', { name: 'Submit' }).click()
  const refusal = writer.getByRole('dialog').getByRole('alert')
  await refusal.waitFor()
  check('lines: a draft without a line is not submitted, and the reason is said', (await refusal.innerText()).includes('Add at least one line'))
  await writer.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
  await writer.getByRole('dialog').waitFor({ state: 'detached' })
  await writer.getByLabel('Details').fill('For the trial')
  check('draft: submitting waits until the change is saved', await submit.isDisabled() && await writer.getByText('Save your changes first.').isVisible())
  // lines are written in the same form and saved with the request
  const lines = writer.getByRole('group', { name: 'Lines' })
  await lines.getByRole('button', { name: 'Add line' }).click()
  const first = lines.getByRole('listitem', { name: 'Line 1' })
  check('lines: a new line takes the focus', await first.getByLabel('Description').evaluate((e) => e === document.activeElement))
  await first.getByLabel('Description').fill('Pallet, oak')
  await first.getByLabel('Quantity').fill('2.5555')
  await writer.getByRole('button', { name: 'Save' }).click()
  await first.getByText('Enter a number with at most 3 decimals').waitFor()
  check('lines: a wrong line is refused on the page, on its own field', await first.getByLabel('Unit').evaluate((e) => e.getAttribute('aria-invalid') === 'true')
    && await first.getByLabel('Quantity').evaluate((e) => e === document.activeElement))
  await axe(writer, 'draft with a wrong line')
  await first.getByLabel('Quantity').fill('2.5')
  await first.getByLabel('Unit').fill('each')
  await lines.getByRole('button', { name: 'Add line' }).click()
  const second = lines.getByRole('listitem', { name: 'Line 2' })
  await second.getByLabel('Description').fill('Strap')
  await second.getByLabel('Quantity').fill('10')
  await second.getByLabel('Unit').fill('m')
  await writer.getByRole('button', { name: 'Save' }).click()
  await writer.getByText('Saved.').waitFor()
  await lines.getByRole('button', { name: 'Remove Line 2' }).click()
  const removed = writer.waitForResponse((r) => r.request().method() === 'PATCH' && r.url().includes('/requests.request/'))
  await writer.getByRole('button', { name: 'Save' }).click()
  check('lines: removing a line is saved', (await removed).status() === 200 && (await (await removed).request().postDataJSON()).lines.remove.length === 1)
  check('lines: saved lines come back from the server, a removed one is gone',
    (await lines.getByRole('listitem').count()) === 1 && await first.getByLabel('Quantity').inputValue() === '2.5')
  check('draft: after saving it can be submitted', await submit.isEnabled())
  await axe(writer, 'draft page')
  await submit.click()
  await writer.getByRole('dialog').getByRole('button', { name: 'Submit' }).click()
  await writer.getByText('Submit: done.').waitFor()
  const facts = writer.locator('.details').first()
  check('submitted: it is read only, with its category by name',
    (await writer.getByLabel('Title').count()) === 0 && (await facts.innerText()).includes(CATEGORY) && (await facts.innerText()).includes('Waiting for a decision'))
  check('submitted: without the approve key there is no button', (await writer.getByRole('button', { name: /Approve|Reject/ }).count()) === 0)
  const table = writer.getByRole('grid', { name: 'Lines' })
  check('submitted: the lines are a table to read', (await table.innerText()).includes('Pallet, oak') && (await writer.getByRole('group', { name: 'Lines' }).count()) === 0)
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
  // returned for edit: the writer reads who returned it and why, and submits it again
  await admin.getByRole('button', { name: 'Return for edit' }).click()
  await admin.getByRole('dialog').getByLabel('Reason').fill('Say which oak')
  await admin.getByRole('dialog').getByRole('button', { name: 'Return for edit' }).click()
  await admin.getByText('Return for edit: done.').waitFor()
  check('return: the approver no longer has a step on it', (await admin.getByRole('button', { name: /Approve|Reject|Return/ }).count()) === 0)
  await writer.reload()
  await writer.getByText('Returned for edit by Dev Admin: Say which oak').waitFor()
  check('return: the writer reads why, and the request is a form again', await writer.getByLabel('Title').isVisible())
  await writer.getByRole('button', { name: 'Submit', exact: true }).click()
  await writer.getByRole('dialog').getByRole('button', { name: 'Submit' }).click()
  await writer.getByText('Submit: done.').waitFor()
  await admin.reload()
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
  const ownBody = { title: `Own ${stamp}`, categoryId: category.id,
    lines: { add: [{ _key: 'a', description: 'Pallet', quantity: '1', unit: 'each' }] } }
  const [own, twice] = (await Promise.all([1, 2].map(() => post(admin, 'requests.request', ownBody, `own-${stamp}`)))).map((r) => r.body)
  check('idempotency: one create sent twice at once with one key makes one request', own.id && own.id === twice.id, JSON.stringify([own.id, twice.id]))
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
