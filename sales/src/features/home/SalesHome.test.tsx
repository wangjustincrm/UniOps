import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { RouterOpenRecord } from '@/app/RouterOpenRecord'
import { PermissionProvider, ToastProvider, type Filter } from '@/platform-ui'
import { takeViewRequest } from '@/platform-ui/resource/viewRequests'
import type { Basis, Measures, Overview } from './overviewApi'

const m = (orders: number, ea: number, value: string): Measures => ({ orders, ea, cases: ea / 6, value, values: { CAD: value } })
const on = (orders: number, value: string, customers = orders) => ({ ...m(orders, orders * 2, value), aov: (Number(value) / orders).toFixed(2), ea_per_order: 2, customers, new_customers: 1 })
const week = (start: string, end: string, label: string, inPeriod: boolean, w: string, s: string) => ({
  start, end, label, in_period: inPeriod, channels: { 'node:5': m(1, 60, w), 'partner:LBL': m(1, 6, s) }, online: { ...on(1, '10.00'), items: { CF0092: 2 } },
})
const basis = (over: Partial<Basis> = {}): Basis => ({
  sources: null, channels: ['Walmart', 'Loblaws'], more_channels: 0, unit: 'EA', units: 'ordered', net_of_returns: true,
  day: ['order_date', 'received'], from: '2026-01-01', to: '2026-12-15', excluded_statuses: ['Draft', 'Cancelled'], ...over,
})
const overview: Overview = {
  period: 'ytd', today: '2026-12-15', current: { from: '2026-01-01', to: '2026-12-15' }, previous: null,
  last_year: { from: '2025-01-01', to: '2025-12-15' }, currencies: ['CAD'], excluded_statuses: ['Draft', 'Cancelled'],
  basis: { sell_in: basis(), online: basis({ sources: ['SHOPIFY'], channels: ['Shop'] }) },
  kpis: {
    current: { sell_in: m(10, 600, '1200.00'), online: on(4, '400.00') },
    previous: null,
    last_year: { sell_in: m(8, 500, '1000.00'), online: on(5, '500.00') },
  },
  channel_order: [{ key: 'node:5', name: 'Walmart', node_id: 5, partner_code: null }, { key: 'partner:LBL', name: 'Loblaws', node_id: null, partner_code: 'LBL' }],
  channels: [
    { key: 'node:5', name: 'Walmart', node_id: 5, partner_code: null, current: m(6, 500, '900.00'), last_year: m(5, 400, '600.00'), share: 0.75 },
    { key: 'partner:LBL', name: 'Loblaws', node_id: null, partner_code: 'LBL', current: m(4, 100, '300.00'), last_year: m(0, 0, '0.00'), share: 0.25 },
  ],
  products: [{ item_code: 'CF0092', name: 'NIURISS Stage 1', current: m(9, 580, '1100.00'), last_year: m(8, 500, '1000.00'), share: 0.92 }],
  weeks: [week('2026-12-06', '2026-12-12', '2026 WK50', false, '100.00', '20.00'), week('2026-12-13', '2026-12-19', '2026 WK51', true, '50.00', '0.00')],
  online: {
    products: [{ item_code: 'CF0092', name: 'NIURISS Stage 1', ...on(4, '400.00'), share: 1 }],
    order_sizes: [{ label: '1', min: 1, max: 1, orders: 1 }, { label: '2', min: 2, max: 2, orders: 3 }],
    cities: [{ place_id: 77, name: 'Toronto', province: 'ON', ...m(3, 6, '300.00') }],
  },
}

const h = vi.hoisted(() => ({ overview: vi.fn(), dash: vi.fn(), health: vi.fn() }))
vi.mock('./overviewApi', async (orig) => ({ ...(await orig<typeof import('./overviewApi')>()), fetchOverview: h.overview }))
vi.mock('@/features/health/healthApi', async (orig) => ({
  ...(await orig<typeof import('@/features/health/healthApi')>()), fetchDashboard: h.dash, fetchHealth: h.health }))
vi.mock('@/features/configuration/notifications/notificationsApi', async (orig) => ({
  ...(await orig<typeof import('@/features/configuration/notifications/notificationsApi')>()), fetchEvents: vi.fn(async () => []) }))

const { SalesHome } = await import('./SalesHome')

function Where() { return <p>at {useLocation().pathname}</p> }
function renderHome() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><ToastProvider><PermissionProvider can={() => true}>
    <MemoryRouter initialEntries={['/home']}><RouterOpenRecord><Routes>
      <Route path="/home" element={<SalesHome />} /><Route path="*" element={<Where />} />
    </Routes></RouterOpenRecord></MemoryRouter>
  </PermissionProvider></ToastProvider></QueryClientProvider>)
}

const filtersOf = () => (takeViewRequest('orders') as { state: { filters: Filter[] } }).state.filters
const DAYS = { field: 'order_date', op: 'between', value: ['2026-01-01', '2026-12-15'], label: 'Ordered 2026-01-01 – 2026-12-15' }
const NOT = { field: 'order_status', op: 'not_in', value: ['Draft', 'Cancelled'], label: 'Status not Draft or Cancelled' }

beforeEach(() => {
  Object.values(h).forEach((f) => f.mockReset())
  h.overview.mockResolvedValue(overview)
  h.dash.mockResolvedValue({ cards: [], open_tasks: [], needs_review: 2, waiting_delivery: 0, runs: [] })
  h.health.mockResolvedValue({ result: 'PASSED', cards: { critical: 0, warnings: 0 } })
})

describe('Sales Home', () => {
  it('KPI cards with their change against last year; a card opens the orders behind it', async () => {
    renderHome()
    const kpis = await screen.findByRole('region', { name: 'Sell-in KPIs' })
    const value = within(kpis).getByRole('button', { name: /Sell-in value/ })
    expect(value).toHaveTextContent('1,200.00')
    expect(value).toHaveTextContent('up 20.0% compared with last year')
    expect(h.overview).toHaveBeenCalledWith('ytd', null)
    fireEvent.click(value)
    expect(await screen.findByText('at /orders')).toBeInTheDocument()
    expect(takeViewRequest('orders')).toEqual({ name: 'All channels · 2026-01-01 – 2026-12-15', state: { filters: [DAYS, NOT] } })
  })

  it('a channel row opens its customer group', async () => {
    renderHome()
    const channels = await screen.findByRole('table', { name: 'Sell-in by channel' })
    expect(within(channels).getByText('75.0%')).toBeInTheDocument()
    fireEvent.click(within(channels).getByRole('button', { name: 'Open the orders: Walmart' }))
    await screen.findByText('at /orders')
    expect(filtersOf()).toEqual([DAYS, NOT,
      { field: 'customer_group', op: 'under', value: ['5'], label: 'Customer group under Walmart' }])
  })

  it('the partner fallback; a product row', async () => {
    renderHome()
    fireEvent.click(within(await screen.findByRole('table', { name: 'Sell-in by channel' })).getByRole('button', { name: 'Open the orders: Loblaws' }))
    await screen.findByText('at /orders')
    expect(filtersOf()[2]).toEqual({ field: 'partner_code', op: 'eq', value: 'LBL', label: 'Partner Loblaws' })
    cleanup()
    renderHome()
    const products = await screen.findByRole('table', { name: 'Sell-in by product' })
    fireEvent.click(within(products).getByRole('button', { name: 'Open the orders: NIURISS Stage 1' }))
    await screen.findByText('at /orders')
    expect(filtersOf()[2]).toEqual({ field: 'item_code', op: 'eq', value: 'CF0092', label: 'Item NIURISS Stage 1' })
  })

  it('a week bar opens that week by keyboard; the period buttons ask again', async () => {
    renderHome()
    const chart = await screen.findByRole('group', { name: 'Weekly sell-in by channel (value)' })
    const bars = within(chart).getAllByRole('button')
    expect(bars[1]).toHaveAttribute('aria-label', '2026 WK51 (week of 2026-12-13): Walmart $50; total $50')
    act(() => bars[0].focus())
    fireEvent.keyDown(bars[0], { key: 'Enter' })
    await screen.findByText('at /orders')
    expect(takeViewRequest('orders')).toEqual({ name: 'All channels · 2026-12-06 – 2026-12-12', state: { filters: [
      { ...DAYS, value: ['2026-12-06', '2026-12-12'], label: 'Ordered 2026-12-06 – 2026-12-12' }, NOT] } })
  })

  it('switches to cases, and a period button reads that period', async () => {
    renderHome()
    fireEvent.click(await screen.findByRole('button', { name: 'Cases' }))
    expect(await screen.findByRole('group', { name: 'Weekly sell-in by channel (cases)' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Last week' }))
    await waitFor(() => expect(h.overview).toHaveBeenCalledWith('last_week', null))
  })

  it('the online store: its KPIs, a city opens its online orders; Needs attention stays reachable', async () => {
    renderHome()
    const online = await screen.findByRole('region', { name: 'Online store KPIs' })
    expect(within(online).getByRole('button', { name: /AOV/ })).toHaveTextContent('100.00')
    fireEvent.click(within(screen.getByRole('table', { name: 'Top cities' })).getByRole('button', { name: 'Open the online orders: Toronto' }))
    await screen.findByText('at /orders')
    expect(filtersOf().slice(2)).toEqual([
      { field: 'source_type', op: 'eq', value: 'SHOPIFY', label: 'Online store' },
      { field: 'place', op: 'under', value: ['77'], label: 'Place under Toronto' }])
  })

  it('Needs attention is below, with the order cards and the health', async () => {
    renderHome()
    const needs = await screen.findByRole('region', { name: 'Needs attention' })
    expect(await within(needs).findByRole('button', { name: /Orders in review\s*2/ })).toBeInTheDocument()
    expect(await within(needs).findByRole('region', { name: 'Health' })).toHaveTextContent('PASSED')
  })

  it('each section says what it counts, from the basis the server sends', async () => {
    const SELL = 'Counted: All channels (Walmart, Loblaws) · EA ordered, net of returns · by the order date, else the day received · 2026-01-01 – 2026-12-15 · Draft and Cancelled left out.'
    renderHome()
    const sellIn = await screen.findByRole('region', { name: 'Sell-in' })
    expect(within(sellIn).getByText(SELL)).toBeInTheDocument()
    expect(screen.getAllByText(SELL)).toHaveLength(2)  // above the cards, and under the Sell-in title
    expect(within(screen.getByRole('region', { name: 'Online store' })).getByText(
      'Counted: Shopify orders only (Shop) · EA ordered, net of returns · by the order date, else the day received · 2026-01-01 – 2026-12-15 · Draft and Cancelled left out.',
    )).toBeInTheDocument()
    cleanup()
    // another basis, another line: nothing in it is written by the page
    h.overview.mockResolvedValue({ ...overview, basis: { ...overview.basis, online: basis({
      sources: ['SHOPIFY', 'AMAZON'], channels: ['Shop', 'Amazon CA'], more_channels: 3, units: 'shipped', day: ['received'],
      from: '2026-12-13', to: '2026-12-15', excluded_statuses: ['Draft'] }) } })
    renderHome()
    expect(within(await screen.findByRole('region', { name: 'Online store' })).getByText(
      'Counted: Shopify and Amazon orders only (Shop, Amazon CA, 3 more) · EA shipped, net of returns · by the day received · 2026-12-13 – 2026-12-15 · Draft left out.',
    )).toBeInTheDocument()
  })
})
