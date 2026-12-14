// Row 9a: the filter bar, the list state in the URL, and what a list definition may offer as filters.
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { salesCustomer } from '../../app/gen/sales.customer.gen'
import type { CustomerDto } from '../../app/gen/types.gen'
import { MESSAGES } from '../../app/messages'
import type { ResourceDef } from '../defs/types'
import { MessagesProvider } from '../i18n/messages'
import { FilterBar } from './FilterBar'
import { defineList, definePlacement } from './placement'
import { controlsOf, fromParams, toParams, valueFits, type FilterRule, type ListState } from './state'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const RES = salesCustomer as unknown as ResourceDef
const F = (name: string) => RES.fields[name]
const FILTERS = ['orderCount', 'netSpent', 'lastOrderAt', 'currency', 'mixedCurrency']
const DEFAULTS: ListState = { q: '', page: 1, size: 25, filters: [], sort: { column: 'lastOrderAt', direction: 'descending' } }
const none = async () => ({ items: [] as CustomerDto[], totalCount: 0 })

it('a state goes to the URL as the API query string and comes back the same', () => {
  const s: ListState = { q: 'ada', page: 3, size: 50, sort: { column: 'name', direction: 'ascending' },
    filters: [{ field: 'orderCount', op: '>=', value: 2 }, { field: 'lastOrderAt', op: '<=', value: { day: '2026-11-30' } }] }
  const p = toParams(s, DEFAULTS)
  expect(p.toString()).toBe('q=ada&sort=name&page=3&size=50&filter=orderCount%3A%3E%3D%3A2&filter=lastOrderAt%3A%3C%3D%3A%7B%22day%22%3A%222026-11-30%22%7D')
  expect(fromParams(p, RES, FILTERS, DEFAULTS)).toEqual(s)
  expect(toParams(DEFAULTS, DEFAULTS).toString()).toBe('')   // a plain list has a plain URL
})

it('from a URL only what this list offers survives; nothing else is sent', () => {
  const p = new URLSearchParams([['filter', 'email:=:"a@b.c"'], ['filter', 'orderCount:like:2'], ['filter', 'orderCount:>=:"2"'],
    ['filter', 'netSpent:>=:not json'], ['filter', 'netSpent:>=:"1e3"'], ['filter', 'lastPlace:=:"Toronto"'],
    ['filter', 'netSpent:<=:"10.5"'], ['sort', 'email'], ['size', '7'], ['page', '-2'], ['q', 'x'.repeat(300)]])
  const s = fromParams(p, RES, FILTERS, DEFAULTS)
  expect(s.filters).toEqual([{ field: 'netSpent', op: '<=', value: '10.5' }])   // personal, unknown op, wrong form, not offered: dropped
  expect([s.sort, s.size, s.page, s.q.length]).toEqual([DEFAULTS.sort, 25, 1, 200])
})

it('each kind takes only the value form the server reads for it', () => {
  expect([valueFits(F('orderCount'), 2), valueFits(F('orderCount'), 2.5), valueFits(F('orderCount'), '2')]).toEqual([true, false, false])
  expect([valueFits(F('netSpent'), '2.50'), valueFits(F('netSpent'), 2)]).toEqual([true, false])
  expect([valueFits(F('lastOrderAt'), { day: '2026-01-02' }), valueFits(F('lastOrderAt'), { day: '2026-01-02', at: 'x' }),
    valueFits(F('lastOrderAt'), '2026-01-02')]).toEqual([true, false, false])
  expect([valueFits(F('mixedCurrency'), true), valueFits(F('mixedCurrency'), 'true')]).toEqual([true, false])
  expect(controlsOf(F('orderCount')).map((c) => c.op)).toEqual(['>=', '<='])
  expect(controlsOf(F('email'))).toEqual([])
})

it('a list refuses a personal field, a field the server cannot filter, and a page state on a picker', () => {
  const list = (filters: string[]) => defineList(salesCustomer, none, { columns: ['name'], filters })
  expect(() => list(['email'])).toThrow('view.filter_sensitive: sales.customer.email')
  expect(() => list(['shopifyCustomerId'])).toThrow('view.filter_unsupported: sales.customer.shopifyCustomerId')
  expect(() => list(['nope'])).toThrow('view.field_unknown: sales.customer.nope')
  const ok = list(['orderCount'])
  expect(() => definePlacement(ok, { id: 'p', filters: ['netSpent'] })).toThrow('view.prop_unknown: p.netSpent')
  expect(() => definePlacement(ok, { id: 'p', row: 'select', state: 'url' })).toThrow('view.state_url_select: p')
  expect(definePlacement(ok, { id: 'p', state: 'url' })).toMatchObject({ filters: ['orderCount'], state: 'url' })
  expect(definePlacement(ok, { id: 'p', filters: [] }).filters).toEqual([])   // admission: a picker may show no bar
})

let root: Root
let host: HTMLElement
beforeEach(() => { host = document.body.appendChild(document.createElement('div')); root = createRoot(host) })
afterEach(async () => { await act(async () => root.unmount()); host.remove() })

const setValue = (el: HTMLInputElement | HTMLSelectElement, v: string) => act(async () => {
  const proto = el instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype
  Object.getOwnPropertyDescriptor(proto, 'value')!.set!.call(el, v)
  el.dispatchEvent(new Event(el instanceof HTMLSelectElement ? 'change' : 'input', { bubbles: true }))
})
const byLabel = <T extends HTMLElement>(id: string) => host.querySelector<T>(`#f-${id}`)!
const press = (text: string) => act(async () => { [...host.querySelectorAll('button')].find((b) => b.textContent === text)!.click() })

it('the bar sends the rules together on Apply, keeps a wrong number on screen, and clears', async () => {
  const onApply = vi.fn<(r: readonly FilterRule[]) => void>()
  await act(async () => root.render(<MessagesProvider messages={MESSAGES}>
    <FilterBar id="f" resource={RES} fields={FILTERS} applied={[{ field: 'currency', op: '=', value: 'CAD' }]} onApply={onApply} />
  </MessagesProvider>))
  expect(byLabel<HTMLInputElement>('currency-is').value).toBe('CAD')               // what is applied is shown
  expect([...host.querySelectorAll('legend')].map((l) => l.textContent)).toEqual(['Orders', 'Net spent', 'Last order', 'Currency', 'More than one currency'])
  await setValue(byLabel('orderCount-from'), '2')
  await setValue(byLabel('netSpent-to'), '12,5')
  await press('Apply')
  expect(onApply).not.toHaveBeenCalled()
  expect(host.querySelector('[role="alert"]')?.textContent).toBe('Enter a number, like 12 or 2.5.')
  await setValue(byLabel('netSpent-to'), '12.5')
  await setValue(byLabel('lastOrderAt-from'), '2026-11-01')
  await setValue(byLabel('mixedCurrency-is'), 'true')
  await press('Apply')
  expect(onApply).toHaveBeenLastCalledWith([{ field: 'orderCount', op: '>=', value: 2 }, { field: 'netSpent', op: '<=', value: '12.5' },
    { field: 'lastOrderAt', op: '>=', value: { day: '2026-11-01' } }, { field: 'currency', op: '=', value: 'CAD' },
    { field: 'mixedCurrency', op: '=', value: true }])
  expect(host.querySelector('[role="alert"]')).toBeNull()
  await press('Clear')
  expect(onApply).toHaveBeenLastCalledWith([])
  expect(byLabel<HTMLInputElement>('orderCount-from').value).toBe('')
})

it('another placement in the same place of the page is a new list: nothing of the previous one is sent', async () => {
  const { QueryClient, QueryClientProvider } = await import('@tanstack/react-query')
  const { ListView } = await import('./ListView')
  const { catalogCategory } = await import('../../app/gen/catalog.category.gen')
  const sent: unknown[] = []
  const fetcher = async (query: unknown) => { sent.push(query); return { items: [], totalCount: 0 } }
  const a = definePlacement(defineList(catalogCategory, fetcher, { columns: ['code', 'name'] }), { id: 'a', state: 'url' })
  const b = definePlacement(defineList(salesCustomer, fetcher, { columns: ['name'] }), { id: 'b', state: 'url' })
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const at = (placement: typeof a | typeof b) => act(async () => root.render(<QueryClientProvider client={qc}>
    <MessagesProvider messages={MESSAGES}><ListView placement={placement as typeof a} label="L" /></MessagesProvider></QueryClientProvider>))
  await at(a)
  await at(b)
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  expect(sent.at(-1)).toMatchObject({ sort: '-lastOrderAt', size: 50 })
})
