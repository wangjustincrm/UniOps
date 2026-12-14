// Row 6b: a list opens its record in a sheet (the Sales rule of 2026-11-03), and numbers read the same everywhere.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { salesCustomer } from '../../app/gen/sales.customer.gen'
import type { CustomerDto } from '../../app/gen/types.gen'
import { MESSAGES } from '../../app/messages'
import type { ResourceDef } from '../defs/types'
import { MessagesProvider } from '../i18n/messages'
import { ListView } from '../list/ListView'
import { defineList, definePlacement } from '../list/placement'
import { fromParams, toParams, type ListState } from '../list/state'
import { RecordView } from './RecordView'
import { fieldText, numberText } from './value'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const RES = salesCustomer as unknown as ResourceDef
const t = (key: string) => MESSAGES[key as keyof typeof MESSAGES] ?? key

it('numbers keep every digit, group thousands, and money shows its decimals', () => {
  expect(numberText('1267.5', 2)).toBe('1,267.50')
  expect(numberText('-1234567.125', 0)).toBe('-1,234,567.125')
  expect(numberText('12', 2)).toBe('12.00')
  expect(numberText('999', 0)).toBe('999')
  expect(numberText('0.1', 2)).toBe('0.10')
  expect(numberText('1e3', 2)).toBe('1e3')   // not a plain number: shown as it came
  expect(fieldText(RES.fields.netSpent, { netSpent: '98765432109876543.21' }, t)).toBe('98,765,432,109,876,543.21')  // no float
  expect(fieldText(RES.fields.orderCount, { orderCount: 1500 }, t)).toBe('1,500')
  expect(RES.fields.netSpent.precision).toEqual([14, 2])                                  // from the column, through the generator
  expect(fieldText(RES.fields.netSpent, { netSpent: '1267.5' }, t)).toBe('1,267.5')        // a DECIMAL: as sent
  const money = { ...RES.fields.netSpent, kind: 'MONEY' as const }
  expect([fieldText(money, { netSpent: '1267.5' }, t), fieldText({ ...money, precision: [12, 3] }, { netSpent: '3' }, t),
    fieldText({ ...money, precision: null }, { netSpent: '3' }, t)]).toEqual(['1,267.50', '3.000', '3.00'])
  expect(fieldText(RES.fields.name, { name: '1234' }, t)).toBe('1234')   // text stays text
})

it('the open record goes to the URL with the list and comes back; a long key is dropped', () => {
  const D: ListState = { q: '', page: 1, size: 25, filters: [], sort: undefined }
  const p = toParams({ ...D, page: 2, open: '42' }, D)
  expect(p.toString()).toBe('page=2&open=42')
  expect(fromParams(p, RES, [], D)).toEqual({ ...D, page: 2, open: '42' })
  expect(fromParams(new URLSearchParams([['open', 'x'.repeat(201)]]), RES, [], D)).toEqual(D)
  expect(toParams(D, D).toString()).toBe('')   // closed: a plain URL
})

let root: Root
let host: HTMLElement
beforeEach(() => {
  window.history.replaceState(null, '', '/sales/customers')
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(async () => { await act(async () => root.unmount()); host.remove() })

const ROWS = [1, 2, 3].map((n) => ({ id: n, version: 1, name: `Customer ${n}` }) as unknown as CustomerDto)
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)) })
const dialog = () => document.querySelector<HTMLElement>('[role="dialog"]')
const button = (name: string) => document.querySelector<HTMLButtonElement>(`[role="dialog"] button[aria-label="${name}"]`)!
const params = () => new URLSearchParams(window.location.search)

async function renderList(state: 'url' | 'local', withRecord = true) {
  const list = defineList(salesCustomer, async () => ({ items: ROWS, totalCount: 3 }),
    { columns: ['name'], rowHref: (r) => `/sales/customers/${r.id}` })
  const placement = definePlacement(list, { id: `p-${state}`, state })
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const record = (id: string) => (
    <RecordView title={`Customer ${id}`} tabs={[
      { id: 'one', label: 'sales.customer.tab.details', render: () => <p className="shown">details {id}</p> },
      { id: 'two', label: 'sales.customer.orders', render: () => <p className="shown">orders {id}</p> },
    ]} />
  )
  await act(async () => root.render(<QueryClientProvider client={qc}><MessagesProvider messages={MESSAGES}>
    <ListView placement={placement} label="Customers" {...(withRecord ? { record } : {})} />
  </MessagesProvider></QueryClientProvider>))
  await settle()
}
const link = (name: string) => [...host.querySelectorAll<HTMLAnchorElement>('a')].find((a) => a.textContent === name)!

it('a row opens its record in a sheet beside the list; previous / next go through the rows; the tab is kept', async () => {
  await renderList('url')
  expect(link('Customer 2').getAttribute('href')).toBe('/sales/customers?open=2')   // a new tab opens the same
  await act(async () => { link('Customer 2').click() })
  expect(dialog()?.getAttribute('aria-labelledby')).toBeTruthy()
  expect(document.getElementById(dialog()!.getAttribute('aria-labelledby')!)?.textContent).toBe('Customer 2')
  expect(params().get('open')).toBe('2')
  expect(host.querySelector('[role="grid"]')).not.toBeNull()                        // the list stays
  expect(dialog()!.textContent).toContain('2 of 3')
  expect(dialog()!.querySelector('a[aria-label="Open as page"]')?.getAttribute('href')).toBe('/sales/customers/2')
  // the second tab, then the next record: the same tab
  await act(async () => { [...dialog()!.querySelectorAll<HTMLElement>('[role="tab"]')][1].click() })
  expect(dialog()!.querySelector('.shown')?.textContent).toBe('orders 2')
  await act(async () => { button('Next record').click() })
  expect([params().get('open'), dialog()!.querySelector('.shown')?.textContent]).toEqual(['3', 'orders 3'])
  expect(button('Next record').disabled).toBe(true)                                // the last row
  // K goes back (not while typing)
  await act(async () => { dialog()!.querySelector('.record-view')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', bubbles: true })) })
  expect(params().get('open')).toBe('2')
  await act(async () => { button('Close').click() })
  await settle()
  expect(params().has('open')).toBe(false)
  expect(window.location.search).toBe('')
})

it('a link with open= opens the record on load; a local list keeps it out of the URL', async () => {
  window.history.replaceState(null, '', '/sales/customers?open=1')
  await renderList('url')
  expect(dialog()?.textContent).toContain('Customer 1')
  expect(button('Previous record').disabled).toBe(true)
  // no opener to give focus back to: it goes to the record's row
  await act(async () => { button('Close').click() })
  // the record's row (React Aria's grid keeps focus on the row, or on the link in it)
  const onRow = () => document.activeElement?.closest('[role="row"]')?.contains(link('Customer 1')) ?? false
  for (let i = 0; i < 40 && !onRow(); i++) await act(async () => { await new Promise((r) => setTimeout(r, 10)) })
  expect(onRow()).toBe(true)
  await act(async () => root.unmount())
  root = createRoot(host)
  window.history.replaceState(null, '', '/x')
  await renderList('local')
  expect(link('Customer 3').getAttribute('href')).toBe('/sales/customers/3')
  await act(async () => { link('Customer 3').click() })
  expect([dialog()?.textContent?.includes('Customer 3'), window.location.search]).toEqual([true, ''])
})

it('without a record view a row is a link to its page, and a picker cannot open a sheet', async () => {
  await renderList('url', false)
  expect(link('Customer 1').getAttribute('href')).toBe('/sales/customers/1')
  expect(dialog()).toBeNull()
  const picker = definePlacement(defineList(salesCustomer, async () => ({ items: [], totalCount: 0 }), { columns: ['name'] }),
    { id: 'pick', row: 'select' })
  const quiet = vi.spyOn(console, 'error').mockImplementation(() => {})
  await act(async () => root.unmount())
  root = createRoot(host)
  await expect(act(async () => root.render(<QueryClientProvider client={new QueryClient()}><MessagesProvider messages={MESSAGES}>
    <ListView placement={picker} label="L" onSelect={() => {}} record={() => null} /></MessagesProvider></QueryClientProvider>)))
    .rejects.toThrow('view.row_use: pick')
  quiet.mockRestore()
})
