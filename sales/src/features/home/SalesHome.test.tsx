import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { RouterOpenRecord } from '@/app/RouterOpenRecord'
import { PermissionProvider, ToastProvider, type Filter } from '@/platform-ui'
import { takeViewRequest } from '@/platform-ui/resource/viewRequests'
import type {
  AllChannels, Online, OnlineChannelMeasures, OnlineMeasures, Retail, RetailMeasures, SectionBasis, Strip,
} from './sectionsApi'

const money = (value: string) => ({ value, values: { CAD: value } })
const strip = (value: string, cans: number): Strip => ({ ...money(value), cans, cases: cans / 6 })
const rm = (value: string, cans: number, orders: number, shipped = value): RetailMeasures => ({
  ...strip(value, cans), orders, shipped_value: shipped, shipped_values: { CAD: shipped }, average_order: (Number(value) / orders).toFixed(2) })
const om = (value: string, orders: number, customers: number | null = null): OnlineMeasures => ({
  ...strip(value, orders * 2), orders, paid_orders: orders, aov: (Number(value) / orders).toFixed(2), cans_per_order: 2,
  customers, new_customers: customers == null ? null : 1 })
const oc = (value: string, orders: number, pending = 0, customers: number | null = null): OnlineChannelMeasures => ({
  ...om(value, orders, customers), pending_orders: pending, cancelled_orders: 1, cancel_rate: 0.25 })
const basis = (over: Partial<SectionBasis> = {}): SectionBasis => ({
  sources: ['EDI_850', 'SHOPIFY', 'AMAZON'], sale_only_in: { AMAZON: ['Shipped'] }, unit: 'EA', units: 'ordered', net_of_returns: true,
  cans_of_kind: 'PRODUCT', day: ['order_date', 'received'], from: '2026-01-01', to: '2026-12-15', excluded_statuses: ['Draft', 'Cancelled'], ...over,
})
const head = { period: 'ytd' as const, today: '2026-12-15', current: { from: '2026-01-01', to: '2026-12-15' }, previous: null,
  last_year: { from: '2025-01-01', to: '2025-12-15' }, currencies: ['CAD'] }
const week = <M,>(start: string, end: string, label: string, inPeriod: boolean, by: Record<string, M>) => ({ start, end, label, in_period: inPeriod, by })

const all: AllChannels = {
  ...head, section: 'all', basis: basis(),
  kpis: { current: strip('1200.00', 600), previous: null, last_year: strip('1000.00', 500) },
  sections: [
    { section: 'retail', current: strip('900.00', 500), previous: null, last_year: strip('800.00', 400) },
    { section: 'online', current: strip('300.00', 100), previous: null, last_year: strip('200.00', 100) },
  ],
  brands: [{ brand: 'NIURISS', current: strip('1200.00', 600), last_year: strip('1000.00', 500) }],
  not_in_sales: [{ source: 'MANUAL', orders: 3, ea: 40 }],
  weeks: [week('2026-12-06', '2026-12-12', '2026 WK50', false, { retail: strip('100.00', 60) }),
    week('2026-12-13', '2026-12-19', '2026 WK51', true, { retail: strip('50.00', 6), online: strip('20.00', 2) })],
}
const retail: Retail = {
  ...head, section: 'retail', basis: basis({ sources: ['EDI_850'], sale_only_in: {} }),
  kpis: { current: rm('900.00', 500, 3, '800.00'), previous: null, last_year: rm('600.00', 400, 2) },
  channels: [
    { key: 'node:5', name: 'Walmart', current: rm('700.00', 400, 2), last_year: rm('600.00', 400, 2), share: 0.7778,
      dcs: [{ node_id: 9, name: 'MISSISSAUGA (OMNI)', current: rm('400.00', 200, 1) }] },
    { key: 'partner:LBL', name: 'Loblaws', current: rm('200.00', 100, 1), last_year: rm('0.00', 0, 1), share: 0.2222, dcs: [] },
  ],
  products: [{ item_code: 'CF0092', name: 'NIURISS Stage 1', brand: 'NIURISS', current: rm('900.00', 500, 3), last_year: rm('600.00', 400, 2), share: 1 }],
  weeks: [week('2026-12-13', '2026-12-19', '2026 WK51', true, { 'node:5': rm('50.00', 6, 1) })],
}
const online: Online = {
  ...head, section: 'online', basis: basis({ sources: ['SHOPIFY', 'AMAZON'] }),
  kpis: { current: om('300.00', 4), previous: null, last_year: om('200.00', 4) },
  channels: [
    { source: 'AMAZON', name: 'Amazon CA', current: oc('200.00', 3, 7), previous: null, last_year: oc('100.00', 2) },
    { source: 'SHOPIFY', name: 'Shopify', current: oc('100.00', 1, 0, 5), previous: null, last_year: oc('100.00', 2, 0, 4) },
  ],
  products: [{ item_code: 'CF0092', name: 'NIURISS Stage 1', brand: 'NIURISS', cans: { AMAZON: 6, SHOPIFY: 2 }, current: om('300.00', 4) }],
  marketing_items: [{ item_code: 'CRMMARK002', name: 'Bib', ea: 3 }],
  weeks: [week('2026-12-13', '2026-12-19', '2026 WK51', true, { AMAZON: om('20.00', 1) })],
  own_store: {
    sources: ['SHOPIFY'],
    order_sizes: [{ label: '1', min: 1, max: 1, orders: 1 }, { label: '2', min: 2, max: 2, orders: 3 }],
    cities: [{ place_id: 77, name: 'Toronto', province: 'ON', orders: 3, cans: 6, ...money('300.00') }],
  },
}
const answers = { all, retail, online }

const h = vi.hoisted(() => ({ section: vi.fn(), dash: vi.fn(), health: vi.fn() }))
vi.mock('./sectionsApi', async (orig) => ({ ...(await orig<typeof import('./sectionsApi')>()), fetchSection: h.section }))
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
const RETAIL = { field: 'source_type', op: 'eq', value: 'EDI_850', label: 'Retail purchase orders' }
const AMAZON = { field: 'source_type', op: 'eq', value: 'AMAZON', label: 'Amazon' }

beforeEach(() => {
  Object.values(h).forEach((f) => f.mockReset())
  h.section.mockImplementation(async (s: keyof typeof answers) => answers[s])
  h.dash.mockResolvedValue({ cards: [], open_tasks: [], needs_review: 2, waiting_delivery: 0, runs: [] })
  h.health.mockResolvedValue({ result: 'PASSED', cards: { critical: 0, warnings: 0 } })
})

describe('Sales Home', () => {
  it('one period; All channels, Retail, Online, then Needs attention, each section read on its own', async () => {
    renderHome()
    await screen.findByRole('region', { name: 'Online KPIs' })
    const names = screen.getAllByRole('heading', { level: 2 }).map((x) => x.textContent)
    expect(names.slice(0, 3)).toEqual(['All channels', 'Retail', 'Online'])
    const needs = await screen.findByRole('region', { name: 'Needs attention' })
    expect(screen.getByRole('region', { name: 'Online' }).compareDocumentPosition(needs) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(h.section.mock.calls.map((c) => c[0]).sort()).toEqual(['all', 'online', 'retail'])
    expect(h.section).toHaveBeenCalledWith('retail', 'ytd', null)
    expect(screen.getAllByRole('group', { name: 'Period' })).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Last week' }))
    await waitFor(() => expect(h.section).toHaveBeenCalledWith('online', 'last_week', null))
    expect(h.section).toHaveBeenCalledWith('all', 'last_week', null)
  })

  it('the all-channels strip: value, cans, shares; a card opens the sales channels', async () => {
    renderHome()
    const kpis = await screen.findByRole('region', { name: 'All channels KPIs' })
    const value = within(kpis).getByRole('button', { name: /Sales value/ })
    expect(value).toHaveTextContent('$1,200')
    expect(value).toHaveTextContent('up 20.0% compared with last year')
    expect(within(kpis).getByRole('button', { name: /Retail share/ })).toHaveTextContent('75.0%')
    expect(within(kpis).queryByRole('button', { name: /^Orders/ })).toBeNull()  // the strip has no order count
    fireEvent.click(value)
    await screen.findByText('at /orders')
    expect(takeViewRequest('orders')).toEqual({ name: 'All channels · 2026-01-01 – 2026-12-15', state: { filters: [DAYS, NOT,
      { field: 'source_type', op: 'in', value: ['EDI_850', 'SHOPIFY', 'AMAZON'], label: 'Sales channels' }] } })
  })

  it('Not in sales opens the manual orders', async () => {
    renderHome()
    fireEvent.click(await screen.findByRole('button', { name: 'Open the orders not in sales: Manual' }))
    await screen.findByText('at /orders')
    expect(filtersOf().slice(2)).toEqual([{ field: 'source_type', op: 'eq', value: 'MANUAL', label: 'Source Manual' }])
  })

  it('retail: a retailer opens its customer group, its DCs open from its details, products show their brand', async () => {
    renderHome()
    const byRetailer = await screen.findByRole('table', { name: 'Retail by retailer' })
    expect(within(byRetailer).getByText('77.8%')).toBeInTheDocument()
    fireEvent.click(within(byRetailer).getAllByRole('button', { name: 'Show details' })[0])
    const dcs = await screen.findByRole('table', { name: 'Walmart by DC' })
    fireEvent.click(within(dcs).getByRole('button', { name: 'Open the orders: MISSISSAUGA (OMNI)' }))
    await screen.findByText('at /orders')
    expect(filtersOf().slice(2)).toEqual([RETAIL, { field: 'customer_group', op: 'under', value: ['9'], label: 'Customer group under MISSISSAUGA (OMNI)' }])
    cleanup()
    renderHome()
    fireEvent.click(within(await screen.findByRole('table', { name: 'Retail by retailer' })).getByRole('button', { name: 'Open the orders: Loblaws' }))
    await screen.findByText('at /orders')
    expect(filtersOf().slice(2)).toEqual([RETAIL, { field: 'partner_code', op: 'eq', value: 'LBL', label: 'Partner Loblaws' }])
    cleanup()
    renderHome()
    const products = await screen.findByRole('table', { name: 'Retail by product' })
    expect(within(products).getByRole('columnheader', { name: /Brand/ })).toBeInTheDocument()
    expect(within(products).getAllByText('NIURISS').length).toBeGreaterThan(0)
    const kpis = screen.getByRole('region', { name: 'Retail KPIs' })
    expect(within(kpis).getByRole('button', { name: /Shipped value/ })).toHaveTextContent('$800')
  })

  it('a retail week bar opens that retailer and week by keyboard', async () => {
    renderHome()
    const chart = await screen.findByRole('group', { name: 'Weekly retail by retailer (value)' })
    const bars = within(chart).getAllByRole('button')
    expect(bars[0]).toHaveAttribute('aria-label', '2026 WK51 (week of 2026-12-13): Walmart $50; total $50')
    act(() => bars[0].focus())
    fireEvent.keyDown(bars[0], { key: 'Enter' })
    await screen.findByText('at /orders')
    expect(filtersOf()[0]).toEqual({ ...DAYS, value: ['2026-12-13', '2026-12-19'], label: 'Ordered 2026-12-13 – 2026-12-19' })
  })

  it('online: Amazon counts once Shipped, its Pending apart with its count', async () => {
    renderHome()
    const channels = await screen.findByRole('table', { name: 'Online by channel' })
    fireEvent.click(within(channels).getByRole('button', { name: 'Open the orders: Amazon CA' }))
    await screen.findByText('at /orders')
    expect(filtersOf().slice(2)).toEqual([AMAZON, { field: 'fulfillment_status', op: 'in', value: ['Shipped'], label: 'Fulfillment Shipped' }])
    cleanup()
    renderHome()
    const pending = (await screen.findAllByRole('button', { name: 'Open the Pending orders: Amazon CA' }))[0]
    expect(pending).toHaveTextContent('7 orders')
    fireEvent.click(pending)
    await screen.findByText('at /orders')
    expect(filtersOf().slice(2)).toEqual([AMAZON, { field: 'fulfillment_status', op: 'not_in', value: ['Shipped'], label: 'Fulfillment not Shipped' }])
  })

  it('online keeps what only Shopify has: customers, order sizes, a city opens its orders', async () => {
    renderHome()
    const buyers = await screen.findByRole('region', { name: 'Shopify only: customers' })
    expect(within(buyers).getByRole('button', { name: /^Customers/ })).toHaveTextContent('5')
    expect(screen.getByRole('region', { name: 'Order size (cans per order)' })).toBeInTheDocument()
    expect(screen.getByText(/Marketing items sent with orders \(not cans\): 3 EA/)).toBeInTheDocument()
    fireEvent.click(within(screen.getByRole('table', { name: 'Top cities' })).getByRole('button', { name: 'Open the online orders: Toronto' }))
    await screen.findByText('at /orders')
    expect(filtersOf().slice(2)).toEqual([
      { field: 'source_type', op: 'eq', value: 'SHOPIFY', label: 'Shopify' },
      { field: 'place', op: 'under', value: ['77'], label: 'Place under Toronto' }])
  })

  it('money is in whole dollars everywhere (cards, shares, every table); an AOV keeps its cents', async () => {
    const big = (v: string) => strip(v, 6)
    h.section.mockImplementation(async (s: keyof typeof answers) => ({
      all: { ...all, kpis: { ...all.kpis, current: big('9688428.68') },
        sections: [{ ...all.sections[0], current: big('7908688.32') }, all.sections[1]],
        brands: [{ ...all.brands[0], current: big('7619411.31') }] },
      retail: { ...retail, kpis: { ...retail.kpis, current: { ...rm('7908688.32', 6, 326, '7706761.14'), average_order: '24259.78' } },
        channels: [{ ...retail.channels[0], current: rm('5406556.80', 6, 2), dcs: [{ ...retail.channels[0].dcs[0], current: rm('2055506.04', 6, 1) }] }],
        products: [{ ...retail.products[0], current: rm('2696195.88', 6, 3) }] },
      online: { ...online, kpis: { ...online.kpis, current: { ...om('1779740.36', 4), aov: '71.19' } },
        channels: [{ ...online.channels[0], current: { ...oc('1282511.52', 3, 7), aov: '59.57' } }, online.channels[1]],
        products: [{ ...online.products[0], current: om('1152700.67', 4) }],
        own_store: { ...online.own_store, cities: [{ ...online.own_store.cities[0], ...money('39186.47') }] } },
    }[s]))
    renderHome()
    const card = (region: string, name: RegExp) => within(screen.getByRole('region', { name: region })).getByRole('button', { name })
    await screen.findByRole('region', { name: 'Online KPIs' })
    expect(card('All channels KPIs', /Sales value/)).toHaveTextContent('$9,688,429')
    expect(card('All channels KPIs', /Retail share/)).toHaveTextContent('$7,908,688 · last year')
    expect(card('Retail KPIs', /PO value/)).toHaveTextContent('$7,908,688')
    expect(card('Retail KPIs', /Average PO/)).toHaveTextContent('$24,260')
    expect(card('Retail KPIs', /Shipped value/)).toHaveTextContent('$7,706,761')
    expect(card('Online KPIs', /Net sales/)).toHaveTextContent('$1,779,740')
    expect(card('Online KPIs', /AOV/)).toHaveTextContent('$71.19')
    expect(within(screen.getByRole('table', { name: 'Sales by brand' })).getByText('$7,619,411')).toBeInTheDocument()
    const retailers = screen.getByRole('table', { name: 'Retail by retailer' })
    expect(within(retailers).getAllByText('$5,406,557')).toHaveLength(2)  // PO value and shipped value
    fireEvent.click(within(retailers).getByRole('button', { name: 'Show details' }))
    expect(within(await screen.findByRole('table', { name: 'Walmart by DC' })).getAllByText('$2,055,506')).toHaveLength(2)
    expect(within(screen.getByRole('table', { name: 'Retail by product' })).getAllByText('$2,696,196')).toHaveLength(2)
    const channels = screen.getByRole('table', { name: 'Online by channel' })
    expect(within(channels).getByText('$1,282,512')).toBeInTheDocument()
    expect(within(channels).getByText('$59.57')).toBeInTheDocument()
    expect(within(screen.getByRole('table', { name: 'Online by product' })).getByText('$1,152,701')).toBeInTheDocument()
    expect(within(screen.getByRole('table', { name: 'Top cities' })).getByText('$39,186')).toBeInTheDocument()
    expect(screen.queryByText(/\d,\d{3}\.\d{2}$/)).toBeNull()  // no bare amount with cents left
  })

  it('several currencies: each amount with its code, never added', async () => {
    h.section.mockImplementation(async (s: keyof typeof answers) => (s === 'all'
      ? { ...all, currencies: ['CAD', 'USD'], kpis: { ...all.kpis, current: { value: null, values: { CAD: '1000.40', USD: '20.60' }, cans: 6, cases: 1 } } }
      : answers[s]))
    renderHome()
    const kpis = await screen.findByRole('region', { name: 'All channels KPIs' })
    expect(within(kpis).getByRole('button', { name: /Sales value/ })).toHaveTextContent('$1,000 CAD · $21 USD')
  })

  it('Needs attention is below, with the order cards and the health', async () => {
    renderHome()
    const needs = await screen.findByRole('region', { name: 'Needs attention' })
    expect(await within(needs).findByRole('button', { name: /Orders in review\s*2/ })).toBeInTheDocument()
    expect(await within(needs).findByRole('region', { name: 'Health' })).toHaveTextContent('PASSED')
  })

  it('each section says what it counts, from the basis the server sends', async () => {
    const tail = '· cans = EA ordered, net of returns, Product items only · by the order date, else the day received · 2026-01-01 – 2026-12-15 · Draft and Cancelled left out.'
    renderHome()
    await screen.findByRole('region', { name: 'Online KPIs' })
    expect(within(screen.getByRole('region', { name: 'All channels' })).getByText(
      `Counted: EDI purchase orders, Shopify and Amazon (Amazon once Shipped) ${tail}`)).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: 'Retail' })).getByText(`Counted: EDI purchase orders ${tail}`)).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: 'Online' })).getByText(`Counted: Shopify and Amazon (Amazon once Shipped) ${tail}`)).toBeInTheDocument()
    cleanup()
    // another basis, another line: nothing in it is written by the page
    h.section.mockImplementation(async (s: keyof typeof answers) => (s === 'retail'
      ? { ...retail, basis: basis({ sources: ['EDI_850', 'X12'], sale_only_in: {}, units: 'shipped', cans_of_kind: 'OTHER', day: ['received'], excluded_statuses: ['Draft'] }) }
      : answers[s]))
    renderHome()
    expect(await within(await screen.findByRole('region', { name: 'Retail' })).findByText(
      'Counted: EDI purchase orders and X12 · cans = EA shipped, net of returns, Other items only · by the day received · 2026-01-01 – 2026-12-15 · Draft left out.',
    )).toBeInTheDocument()
  })
})
