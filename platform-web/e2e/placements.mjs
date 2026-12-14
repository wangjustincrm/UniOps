// Stage 2 browser test: one list definition on the page, in a panel and in two pickers (FE §4.1.6, A-6, A-7), against
// the real API. Runs after pr4.mjs on the same stack.
import { chromium, devices } from 'playwright-core'

import { API, axe, check, finish, newContext, signIn, stamp, violations } from './lib.mjs'

const N = 30                                                      // more than one page of 25
const OFF = `P${stamp}-99`
const browser = await chromium.launch()
try {
  const context = await newContext(browser)
  const page = await context.newPage()
  await signIn(page, 'admin@example.test', process.env.ADMIN_PASSWORD)
  const seeded = await page.evaluate(async ({ stamp, n, off }) => {
    const csrf = decodeURIComponent((document.cookie.match(/(?:^|; )__Host-csrf=([^;]*)/) || [])[1] || '')
    const post = async (path, body) => {
      const r = await fetch('/api/v1/catalog.category' + path, { method: 'POST', body: JSON.stringify(body),
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf } })
      return { status: r.status, body: await r.json() }
    }
    const ids = []
    for (let i = 1; i <= n; i++) {
      const r = await post('', { code: `P${stamp}-${String(i).padStart(2, '0')}`, name: `Place ${stamp} ${i}` })
      if (r.status !== 201) return { error: r }
      ids.push(r.body.id)
    }
    const last = await post('', { code: off, name: `Place ${stamp} off` })
    const done = await post(`/${last.body.id}/deactivate`, { version: last.body.version, _reason: 'placement test' })
    return { ids, off: done.status, active: done.body.active }
  }, { stamp, n: N, off: OFF })
  check('setup: active categories and one inactive', seeded.ids?.length === N && seeded.off === 200 && seeded.active === false,
    JSON.stringify(seeded.error ?? { off: seeded.off }))

  const listCalls = []
  page.on('request', (r) => {
    const u = new URL(r.url())
    if (r.method() === 'GET' && u.pathname === '/api/v1/catalog.category') listCalls.push(Object.fromEntries(u.searchParams))
  })
  const place = (scope, id) => scope.locator(`[data-placement="catalog.category.list.${id}"]`)
  const search = async (list, text) => {
    await list.getByRole('searchbox').fill(text)
    await list.getByRole('searchbox').press('Enter')
  }
  const codes = async (list) => (await list.getByRole('rowheader').allInnerTexts()).map((s) => s.trim())

  // ── the page: every category, rows are links ──────────────────────────────────────────────────────────────
  await page.goto(`${API}/catalog/categories`)
  const main = place(page, 'page')
  await search(main, OFF)
  // the code may already be on the unsearched first page: wait for the searched answer, not only for the link
  await main.getByRole('rowheader').nth(1).waitFor({ state: 'detached' }).catch(() => {})
  await main.getByRole('link', { name: OFF }).waitFor()
  check('page: the main list finds the inactive category too, as a link', (await codes(main)).join() === OFF, (await codes(main)).join())

  // ── the panel beside a record: active only, two columns, its own search and page ──────────────────────────
  await page.goto(`${API}/catalog/categories/${seeded.ids[0]}`)
  const panel = place(page, 'panel')
  await panel.getByRole('rowheader').first().waitFor()
  await search(panel, `P${stamp}`)
  await panel.getByText('Page 1 of 2').waitFor()
  check('panel: two of the list\'s columns', (await panel.getByRole('columnheader').allTextContents()).map((s) => s.trim()).join() === 'Code,Name')
  await panel.getByRole('button', { name: 'Next' }).click()
  await panel.getByRole('link', { name: `P${stamp}-30` }).waitFor()
  check('panel: page 2 holds the last five active ones and not the inactive one',
    (await codes(panel)).join() === [26, 27, 28, 29, 30].map((i) => `P${stamp}-${i}`).join(), (await codes(panel)).join())
  check('panel: every request carries the fixed filter', listCalls.filter((c) => c.size === '25').length >= 3 &&
    listCalls.filter((c) => c.size === '25').every((c) => c.filter === 'active:=:true'), JSON.stringify(listCalls.at(-1)))
  await axe(page, 'record page with a panel')
  await panel.getByRole('link', { name: `P${stamp}-30` }).click()
  await page.getByRole('heading', { name: `Place ${stamp} 30` }).waitFor()
  check('panel: a row opens the record', page.url().endsWith(seeded.ids[29]))

  // ── two pickers ───────────────────────────────────────────────────────────────────────────────────────────
  await page.goto(`${API}/catalog/compare`)
  const first = page.getByRole('group', { name: 'First category' })
  const second = page.getByRole('group', { name: 'Second category' })
  const dialog = page.getByRole('dialog')
  const opener = first.getByRole('button', { name: 'Choose… First category' })
  await opener.click()
  const picker = place(dialog, 'picker')
  await picker.getByRole('rowheader').first().waitFor()
  check('picker: focus starts in its search box', await page.evaluate(() => document.activeElement?.getAttribute('type')) === 'search')
  await axe(page, 'picker open')
  await search(picker, OFF)
  await picker.getByText('No records.').waitFor()
  check('picker: an inactive category cannot be chosen', (await picker.getByText(OFF).count()) === 0)
  await search(picker, `P${stamp}-07`)
  await picker.getByRole('rowheader', { name: `P${stamp}-07` }).waitFor()
  check('picker: rows are chosen, not links', (await picker.getByRole('link').count()) === 0)
  await picker.getByRole('rowheader', { name: `P${stamp}-07` }).click()
  await dialog.waitFor({ state: 'detached' })
  await first.getByText(`Place ${stamp} 7`, { exact: true }).waitFor()
  check('picker: choosing closes it and focus returns to its button', await opener.evaluate((b) => b === document.activeElement))

  // the keyboard only: search, arrow to the row, Enter
  await second.getByRole('button', { name: 'Choose… Second category' }).press('Enter')
  await picker.getByRole('rowheader').first().waitFor()
  check('picker: the second one starts with its own empty search and no chosen row',
    (await picker.getByRole('searchbox').inputValue()) === '' && (await picker.locator('tbody [aria-selected="true"]').count()) === 0)
  await page.keyboard.type(`P${stamp}-0`)
  await page.keyboard.press('Enter')
  await picker.getByText('Page 1 of 1').waitFor()
  await picker.getByRole('rowheader', { name: `P${stamp}-09` }).waitFor()
  for (let i = 0; i < 6 && !(await page.evaluate(() => Boolean(document.activeElement?.closest('[role="grid"]')))); i++) await page.keyboard.press('Tab')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowDown')
  const focused = await page.evaluate(() => document.activeElement?.closest('tbody [role="row"]')?.querySelector('[role="rowheader"]')?.textContent)
  check('picker: the arrows move between rows without choosing', Boolean(focused) && (await dialog.count()) === 1, focused)
  await page.keyboard.press('Enter')
  await dialog.waitFor({ state: 'detached' })
  const chosen = `Place ${stamp} ${Number(String(focused).split('-').pop())}`
  await second.getByText(chosen, { exact: true }).waitFor()
  check('picker: Enter chooses the focused row; the first reference is unchanged',
    (await first.getByText(`Place ${stamp} 7`, { exact: true }).count()) === 1, chosen)

  // Escape changes nothing
  await opener.click()
  await picker.getByRole('rowheader').first().waitFor()
  await page.keyboard.press('Escape')
  await dialog.waitFor({ state: 'detached' })
  check('picker: Escape keeps the value', (await first.getByText(`Place ${stamp} 7`, { exact: true }).count()) === 1)
  await axe(page, 'compare page')

  // ── what module `notes` adds to the category page (composition.ts), and what a user without its keys gets ──
  const noteCalls = []
  const noteRequests = (target) => target.on('request', (r) => {
    const u = new URL(r.url())
    if (u.pathname.startsWith('/api/v1/notes.category_note')) noteCalls.push(r.method())
  })
  noteRequests(page)
  await page.goto(`${API}/catalog/categories`)
  await search(main, `P${stamp}`)
  await main.getByText('Page 1 of 1').waitFor()
  await main.getByRole('rowheader', { name: `P${stamp}-04` }).waitFor()
  await page.waitForLoadState('networkidle')
  noteCalls.length = 0
  await main.getByRole('button', { name: 'Refresh' }).click()
  await page.waitForLoadState('networkidle')
  check('extension: the notes of the whole page are one request', noteCalls.join() === 'GET', noteCalls.join())
  const row4 = main.getByRole('row', { name: new RegExp(`P${stamp}-04`) })
  const edit4 = main.getByRole('button', { name: `Edit note: Place ${stamp} 4`, exact: true })
  const cell = row4.locator('[data-label="Note"]')
  await edit4.click()
  await dialog.getByLabel('Note').fill(`Keep dry ${stamp}`)
  await axe(page, 'note dialog')
  await dialog.getByRole('button', { name: 'Create' }).click()
  await dialog.waitFor({ state: 'detached' })
  await cell.getByText(`Keep dry ${stamp}`).waitFor()
  check('extension: the note appears in the added column and focus returns to its button', await edit4.evaluate((b) => b === document.activeElement))
  await edit4.click()
  check('extension: the second time the same note is edited', (await dialog.getByLabel('Note').inputValue()) === `Keep dry ${stamp}`)
  await dialog.getByLabel('Note').fill(`Keep cold ${stamp}`)
  await dialog.getByRole('button', { name: 'Save' }).click()
  await cell.getByText(`Keep cold ${stamp}`).waitFor()
  await page.reload()
  await search(main, `P${stamp}-04`)
  await cell.getByText(`Keep cold ${stamp}`).waitFor()
  check('extension: the changed note survives a reload', true)
  await page.route('**/api/v1/notes.category_note?*', (route) => route.abort())
  await main.getByRole('button', { name: 'Refresh' }).click()
  await page.waitForLoadState('networkidle')
  await page.reload()
  await main.getByText('Unavailable').first().waitFor()
  check('extension: with module notes down the category list still works', (await main.getByRole('rowheader').count()) > 1)
  await page.unroute('**/api/v1/notes.category_note?*')
  await axe(page, 'extended category page')
  check('placements: zero CSP violations (Chromium)', (await violations(page)).length === 0, (await violations(page)).join(' | '))
  await context.close()

  // ── 360 px wide, touch: the picker fits and a tap chooses ─────────────────────────────────────────────────
  const { defaultBrowserType: _, ...phone } = devices['Pixel 5']
  const small = await newContext(browser, { ...phone, viewport: { width: 360, height: 740 } })
  const p = await small.newPage()
  await signIn(p, 'viewer@example.test', process.env.VIEWER_PASSWORD)
  await p.goto(`${API}/catalog/compare`)
  await p.getByRole('button', { name: 'Choose… First category' }).tap()
  const tapList = place(p.getByRole('dialog'), 'picker')
  await search(tapList, `P${stamp}-03`)
  await tapList.getByRole('rowheader', { name: `P${stamp}-03` }).waitFor()
  const overflow = await p.evaluate(() => {
    const m = document.querySelector('.modal')
    return { doc: document.documentElement.scrollWidth, modal: m.scrollWidth - m.clientWidth }
  })
  check('phone: nothing scrolls sideways at 360 px', overflow.doc <= 360 && overflow.modal <= 0, JSON.stringify(overflow))
  await tapList.getByRole('rowheader', { name: `P${stamp}-03` }).tap()
  await p.getByRole('group', { name: 'First category' }).getByText(`Place ${stamp} 3`, { exact: true }).waitFor()
  check('phone: a viewer chooses with a tap', (await p.getByRole('dialog').count()) === 0)

  // the category page at the same width: rows are cards, every column is there with its name, targets fit a finger
  await p.goto(`${API}/catalog/categories`)
  const cards = place(p, 'page')
  await cards.getByRole('rowheader').first().waitFor()
  const card = await cards.evaluate((el) => {
    const row = el.querySelector('tbody [role="row"]')
    const cells = [...row.children].map((c) => ({ name: c.dataset.label, seen: c.offsetHeight > 0,
      drawn: getComputedStyle(c, '::before').content.includes(c.dataset.label), top: c.offsetTop }))
    const small = [...el.querySelectorAll('button, input, a, th[data-allows-sorting]')].filter((e) => e.offsetHeight < 44).map((e) => e.textContent)
    return { cells, small, doc: document.documentElement.scrollWidth }
  })
  check('phone: a row is a card that shows every column by name',
    card.cells.length > 2 && card.cells.every((c, i) => c.seen && (i === 0 || (c.drawn && c.top > card.cells[i - 1].top))), JSON.stringify(card.cells))
  check('phone: every button, field, link and sort header of the list is at least 44 px high', card.small.length === 0, card.small.join(','))
  check('phone: the list page does not scroll sideways', card.doc <= 360, card.doc)
  await cards.getByRole('columnheader', { name: 'Name' }).tap()
  // the arrow is an icon: React Aria's sort attribute says the direction (aria-sort is left out on Android)
  await cards.locator('th[data-sort-direction="ascending"]', { hasText: 'Name' }).waitFor()
  check('phone: a tap on a header sorts the cards', true)
  await axe(p, 'category page at 360 px')
  check('extension: without its permission there is no column, no button and the server refuses',
    (await cards.locator('[data-label="Note"]').count()) === 0 && (await cards.getByRole('button', { name: /Edit note/ }).count()) === 0
    && (await p.evaluate(async () => (await fetch('/api/v1/notes.category_note')).status)) === 403)
  await small.close()
} finally {
  await browser.close()
}
finish()
