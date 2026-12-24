import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { RouterOpenRecord } from '@/app/RouterOpenRecord'
import { PermissionProvider, ToastProvider } from '@/platform-ui'
import { takeViewRequest } from '@/platform-ui/resource/viewRequests'
import type { Measures, RollupLevel, RollupRow } from './rollupApi'

// Sales by customer group / place (design step 3 P3b): a row opens to its children (read once), the % of the row
// above, and an order count opens the Orders list filtered `under` that node on the same days.

const m = (orders: number, value: string, ea = 0): Measures => ({ orders, ea, value, values: { CAD: value }, channels: { online: 0, retail: orders } })
const row = (id: number, name: string, kind: string, child_count: number, orders: number, value: string): RollupRow => (
  { id, name, kind, child_count, ...m(orders, value) })
const level = (rows: RollupRow[], totals: Measures, parent: RollupLevel['parent'] = null): RollupLevel => ({
  tree: 'customer-groups', from: '2026-01-01', to: '2026-12-01', currencies: ['CAD'],
  received_between: ['2026-01-01T00:00:00-05:00', '2026-12-01T23:59:59.999999-05:00'], excluded_statuses: ['Draft', 'Cancelled'],
  parent, totals, here: parent ? m(1, '75.00') : null, unfiled: m(2, '5.00'), rows })
const ROOT = level([row(1, 'Retail EDI', 'channel', 1, 3, '300.00'), row(2, 'Online D2C', 'channel', 0, 1, '100.00')], m(4, '400.00'))
const RETAIL = level([row(10, 'Walmart', 'account', 0, 2, '225.00')], m(3, '300.00'), { id: 1, name: 'Retail EDI', kind: 'channel' })

const h = vi.hoisted(() => ({ fetch: vi.fn() }))
vi.mock('./rollupApi', async (orig) => ({ ...(await orig<typeof import('./rollupApi')>()), fetchRollup: h.fetch }))
const { default: SalesRollupPage } = await import('./SalesRollupPage')

function Where() { return <p>at {useLocation().pathname}</p> }
function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><ToastProvider><PermissionProvider can={(k) => k === 'sales.read'}>
    <MemoryRouter initialEntries={['/reports/sales-by-group']}><RouterOpenRecord><Routes>
      <Route path="/reports/sales-by-group" element={<SalesRollupPage />} /><Route path="*" element={<Where />} />
    </Routes></RouterOpenRecord></MemoryRouter>
  </PermissionProvider></ToastProvider></QueryClientProvider>)
}
const cells = (name: string) => within(screen.getByText(name).closest('tr')!).getAllByRole('gridcell').map((c) => c.textContent)

beforeEach(() => {
  h.fetch.mockReset()
  h.fetch.mockImplementation(async (_t: string, _d: unknown, parent?: number) => (parent === 1 ? RETAIL : ROOT))
})

describe('Sales by customer group / place', () => {
  it('shows each root with its share of the whole, and a row opened shows its share of the row above, read once', async () => {
    renderPage()
    expect(await screen.findByText('Retail EDI')).toBeInTheDocument()
    expect(h.fetch).toHaveBeenCalledWith('customer-groups', null)  // the server's default days (Toronto)
    expect(screen.getByRole('button', { name: 'Received: 2026-01-01 – 2026-12-01' })).toBeInTheDocument()
    expect(cells('Retail EDI').at(-1)).toBe('75.0%')   // 300 of 400
    expect(cells('Online D2C').at(-1)).toBe('25.0%')
    fireEvent.click(screen.getByRole('button', { name: 'Open Retail EDI' }))
    expect(await screen.findByText('Walmart')).toBeInTheDocument()
    expect(h.fetch).toHaveBeenCalledWith('customer-groups', { from: '2026-01-01', to: '2026-12-01' }, 1)
    // what is filed at Retail EDI itself is a row of its own: the rows under it add up to it (100%)
    expect(cells('(at Retail EDI itself)').slice(1)).toEqual(['1', '0', '75.00', '25.0%'])
    expect(cells('Walmart').at(-1)).toBe('75.0%')       // 225 of Retail EDI's 300
    expect(screen.queryByRole('button', { name: /orders under \(at Retail EDI itself\)/ })).toBeNull()  // not a node: no link
    fireEvent.click(screen.getByRole('button', { name: 'Close Retail EDI' }))
    fireEvent.click(screen.getByRole('button', { name: 'Open Retail EDI' }))
    expect(h.fetch.mock.calls.filter((c) => c[2] === 1)).toHaveLength(1)
    const unfiled = screen.getAllByText('No customer group').map((e) => e.closest('tr')).find(Boolean)
    expect(unfiled).toHaveTextContent(/^No customer group2/)  // the unfiled line, under the rows
  })

  it("a node's order count opens the Orders list under that node on the same days, with the chips' words", async () => {
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Open the 3 orders under Retail EDI' }))
    expect(await screen.findByText('at /orders')).toBeInTheDocument()
    expect(takeViewRequest('orders')).toEqual({ name: 'Retail EDI · Received 2026-01-01 – 2026-12-01', state: { filters: [
      { field: 'customer_group', op: 'under', value: ['1'], label: 'Customer group under Retail EDI' },
      { field: 'first_received_at', op: 'between', value: ROOT.received_between, label: 'Received 2026-01-01 – 2026-12-01' },
      { field: 'order_status', op: 'not_in', value: ['Draft', 'Cancelled'], label: 'Status not Draft or Cancelled' }] } })
  })

  it('the orders filed nowhere open as "No customer group" on the same days', async () => {
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Open the 2 orders: No customer group' }))
    expect(await screen.findByText('at /orders')).toBeInTheDocument()
    const req = takeViewRequest('orders') as { state: { filters: { field: string; op: string }[] } }
    expect(req.state.filters.map((f) => [f.field, f.op])).toEqual([['customer_group', 'is_null'], ['first_received_at', 'between'],
      ['order_status', 'not_in']])
  })

  it('several currencies are said, and each value is shown per currency, never added together', async () => {
    const mixed = { ...m(2, '0'), value: null, values: { CAD: '10.00', USD: '7.00' } }
    h.fetch.mockResolvedValue({ ...ROOT, currencies: ['CAD', 'USD'], totals: mixed,
      rows: [{ ...row(1, 'Retail EDI', 'channel', 0, 2, '0'), value: null, values: { CAD: '10.00', USD: '7.00' } }] })
    renderPage()
    expect(await screen.findByText('Several currencies')).toBeInTheDocument()
    expect(cells('Retail EDI').slice(3)).toEqual(['10.00 CAD · 7.00 USD', ''])  // no share of a sum of two currencies
  })
})
