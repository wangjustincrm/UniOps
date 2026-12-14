// Sales customers on the core (rows 9a, 9d), against the real API and the dev stack's invented sample (40 customers,
// devstack/sample_sales.py). The admin (sales.operator) reads the list, filters it, keeps it in the URL, and reveals
// one personal value; the viewer (sales.viewer: sales.read only) is offered no Customers and is refused by the API.
import { chromium } from 'playwright-core'

import { API, axe, check, finish, newContext, signIn, violations } from './lib.mjs'

const browser = await chromium.launch()
try {
  const ctx = await newContext(browser)
  const admin = await ctx.newPage()
  await signIn(admin, 'admin@example.test', process.env.ADMIN_PASSWORD)
  await admin.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Customers' }).click()
  await admin.getByRole('heading', { name: 'Customers', level: 1 }).waitFor()
  const table = admin.getByRole('grid')
  await table.getByRole('row').nth(1).waitFor()
  const rowCount = async () => (await table.getByRole('row').count()) - 1
  // polls through locators: the page's CSP refuses the string evaluation a page-side wait would use
  const rowsBecome = async (n) => {
    for (let i = 0; i < 100 && await rowCount() !== n; i++) await admin.waitForTimeout(100)
    return rowCount()
  }
  const all = await rowsBecome(40)
  check('list: every customer on one page of 50', all === 40, `rows ${all}`)
  const hidden = await table.getByRole('gridcell', { name: 'Hidden' }).count()
  check('list: the email column is hidden for everyone in a list', hidden === 40 && !(await admin.content()).includes('@example.test'), `hidden ${hidden}`)
  await axe(admin, 'customers list')

  // the filter bar: orders from 5 → n % 6 == 5 → 6 customers
  const bar = admin.getByRole('form', { name: 'Filter' })
  await bar.getByRole('group', { name: 'Orders' }).getByLabel('From').fill('5')
  const listed = admin.waitForResponse((r) => r.url().includes('/api/v1/sales.customer?') && r.request().method() === 'GET')
  await bar.getByRole('button', { name: 'Apply' }).click()
  const sent = new URL((await listed).url())
  check('filter: the rule is sent as the API reads it', sent.searchParams.getAll('filter').includes('orderCount:>=:5'))
  await rowsBecome(6)
  check('filter: six customers have five orders', await rowCount() === 6)
  check('url: the page URL keeps the filter', new URL(admin.url()).searchParams.getAll('filter').includes('orderCount:>=:5'))
  await bar.getByRole('group', { name: 'Net spent' }).getByLabel('To').fill('12,5')
  await bar.getByRole('button', { name: 'Apply' }).click()
  check('filter: a wrong number is said, and nothing is sent', await bar.getByRole('alert').innerText() === 'Enter a number, like 12 or 2.5.'
    && await rowCount() === 6)
  await axe(admin, 'filter bar with an error')
  await bar.getByRole('group', { name: 'Net spent' }).getByLabel('To').fill('')
  await admin.reload()
  await rowsBecome(6)
  check('url: a reload opens the same list, with the filter shown', await rowCount() === 6
    && await admin.getByRole('form', { name: 'Filter' }).getByRole('group', { name: 'Orders' }).getByLabel('From').inputValue() === '5')
  await admin.getByRole('form', { name: 'Filter' }).getByRole('button', { name: 'Clear' }).click()
  await rowsBecome(40)
  check('filter: Clear shows everyone again, and the URL is plain', await rowCount() === 40 && !admin.url().includes('?'))
  await admin.getByLabel('Rows per page').selectOption('25')
  await admin.getByText('Page 1 of 2').waitFor()
  check('page size: 25 per page, kept in the URL', await rowCount() === 25 && new URL(admin.url()).searchParams.get('size') === '25')

  // a customer: search by name, open, reveal the email
  await admin.getByRole('searchbox').fill('Ben Martin')
  await admin.getByRole('searchbox').press('Enter')
  await rowsBecome(1)
  await table.getByRole('link', { name: 'Ben Martin' }).click()
  const sheet = admin.getByRole('dialog', { name: 'Ben Martin' })
  await sheet.waitFor()
  const openId = new URL(admin.url()).searchParams.get('open')
  check('record: the row opens a sheet beside the list, the URL names it', Boolean(openId)
    && await table.isVisible() && await sheet.getByRole('tab', { name: 'Details', selected: true }).isVisible())
  await sheet.getByRole('tab', { name: 'Orders' }).click()
  await sheet.getByRole('tab', { name: 'Details' }).click()
  // a reload opens the same list with the same record
  await admin.reload()
  await sheet.waitFor()
  check('record: a reload (or a copied link) opens the same record', new URL(admin.url()).searchParams.get('open') === openId)
  check('record: "Open as page" links to its own page', await sheet.getByRole('link', { name: 'Open as page' })
    .getAttribute('href') === `/sales/customers/${openId}`)
  const email = admin.getByRole('button', { name: 'Show Email' })
  check('record: email and phone come hidden, each with Show', await email.isVisible()
    && await admin.getByRole('button', { name: 'Show Phone' }).isVisible() && !(await admin.content()).includes('@example.test'))
  const revealed = admin.waitForResponse((r) => r.url().endsWith('/reveal'))
  await email.click()
  const answer = await revealed
  await admin.getByText('ben.martin1@example.test').waitFor()
  check('record: Show asks the server once and shows the value', answer.status() === 200
    && (await answer.headerValue('cache-control'))?.includes('no-store') && await email.count() === 0)
  await axe(admin, 'customer sheet with a revealed value')
  await admin.keyboard.press('Escape')
  await sheet.waitFor({ state: 'hidden' })
  // the record's row, or its link in it (React Aria's grid keeps focus on the row; the arrow keys go on from there)
  const focus = await admin.evaluate(() => { const a = document.activeElement
    const row = a?.closest('[role="row"]'); return row && row.querySelector('a')?.textContent === 'Ben Martin' ? 'row' : `${a?.tagName} ${a?.textContent?.slice(0, 30)}` })
  check('record: Escape closes the sheet, the URL forgets it, focus is back on the row',
    !new URL(admin.url()).searchParams.has('open') && focus === 'row', `${admin.url()} | ${focus}`)
  // the record's own page: the same view, its name as the page heading
  await admin.goto(new URL(`/sales/customers/${openId}`, admin.url()).href)
  await admin.getByRole('heading', { name: 'Ben Martin', level: 1 }).waitFor()
  check('record page: the same view on its own page, email hidden again', await admin.getByRole('button', { name: 'Show Email' }).isVisible())
  check('customers: zero CSP violations', (await violations(admin)).length === 0)
  console.log(JSON.stringify({ revealed: { id: new URL(answer.url()).pathname.split('/').at(-2) } }))
  await ctx.close()

  // the viewer: no Customers, and the API agrees
  const vctx = await newContext(browser)
  const viewer = await vctx.newPage()
  await signIn(viewer, 'viewer@example.test', process.env.VIEWER_PASSWORD)
  check('viewer: no Customers link', await viewer.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Customers' }).count() === 0
    && await viewer.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Requests' }).count() === 1)
  const status = await viewer.evaluate(async () => (await fetch('/api/v1/sales.customer')).status)
  check('viewer: the API refuses the list', status === 403)
  await vctx.close()
} finally {
  await browser.close()
}
finish()
