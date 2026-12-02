import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { PermissionProvider, RecordContainerContext } from '@/platform-ui'
import { openTab } from '@/platform-ui/testing'
import type { CustomerDetail } from './customersApi'

// A customer's record (user 2026-12-01), here in its own tab: what their orders say first, their Orders scoped to them
// (?scope=customer_id:eq:…, the server's lock), the addresses their orders went to, History. Synthetic data only.

const http = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn(), download: vi.fn() }))
vi.mock('@/lib/api', () => ({ api: http }))
const { CustomerRecord } = await import('./CustomerRecord')

const CUSTOMER: CustomerDetail = {
  id: 9, name: 'Test Buyer', email: 'buyer@example.test', phone: '555-0100', shopify_customer_id: '7001',
  first_order_at: '2026-10-01T12:00:00Z', last_order_at: '2026-11-20T12:00:00Z', order_count: 3, net_spent: '140.00', currency: 'CAD', mixed_currency: false,
  last_place: 'Canada › Ontario › Toronto', version: 2, created_at: '2026-10-01T12:00:00Z', updated_at: null,
  addresses: [
    { address: { name: 'Test Buyer', address1: '2 Test St', city: 'Toronto', province: 'ON', zip: 'M5V 1A1', country: 'CA' }, orders: 2, last_used: '2026-11-20T12:00:00Z' },
    { address: { name: 'Test Buyer', address1: '1 Test St', city: 'Montréal', province: 'QC', zip: 'H2X 1Y4', country: 'CA' }, orders: 1, last_used: '2026-10-01T12:00:00Z' },
  ],
}

// Whether /customers/meta says this person may reveal the masked email and phone (the server decides; the page follows).
let revealable = false
const SENSITIVE = () => [{ path: 'email', kind: 'email', revealable }, { path: 'phone', kind: 'phone', revealable }]

http.get.mockImplementation(async (url: string) => {
  const [path, query = ''] = url.split('?')
  const p = new URLSearchParams(query)
  if (path === '/customers/meta') return { version: 1, fields: [], searchable: false, default_sort: [], sensitive: SENSITIVE() }
  if (path.endsWith('/meta')) return { version: 1, fields: [], searchable: false, default_sort: [] }
  if (path === '/customers/9/reveal') return { field: p.get('field'), value: p.get('field') === 'email' ? 'real.buyer@example.test' : '416-555-0177' }
  if (path === '/orders/count') {
    if (p.getAll('scope').join() !== 'customer_id:eq:9') throw new Error(`count without the scope: ${url}`)
    return { total: 3 }
  }
  if (path === '/customers/9') return CUSTOMER
  return { items: [], total: 0 }
})

function show() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><PermissionProvider can={() => true}>
    <RecordContainerContext.Provider value={{ kind: 'tab', close: () => {} }}><CustomerRecord row={CUSTOMER} /></RecordContainerContext.Provider>
  </PermissionProvider></QueryClientProvider>)
}

describe('a customer\'s record', () => {
  it('what their orders say first, who they are in Overview', async () => {
    show()
    const sheet = await screen.findByRole('region', { name: 'Test Buyer' })
    expect(await within(sheet).findByText('after refunds, Draft and Cancelled left out')).toBeInTheDocument()  // Net spent's hint
    expect(within(sheet).getAllByText('buyer@example.test').length).toBeGreaterThan(0)
    expect(within(sheet).getByText('555-0100')).toBeInTheDocument()
  })

  it('their orders are a tab, counted and listed inside their scope; their addresses another', async () => {
    show()
    const sheet = await screen.findByRole('region', { name: 'Test Buyer' })
    await waitFor(() => expect(within(sheet).getByRole('tab', { name: /^Orders/ })).toHaveTextContent('3'))
    expect(within(sheet).getAllByRole('tab').map((t) => t.textContent)).toEqual(['Overview', 'Orders3', 'Addresses2', 'History'])
    await openTab(sheet, 'Orders')
    await waitFor(() => expect(http.get.mock.calls.map(([u]) => u as string).some((u) => u.startsWith('/orders?') && u.includes('scope=customer_id%3Aeq%3A9'))).toBe(true))
    await openTab(sheet, 'Addresses')
    expect(await within(sheet).findByText(/2 orders · last/)).toBeInTheDocument()
    expect(within(sheet).getByText(/1 order · last/)).toBeInTheDocument()
  })

  it('the masked email and phone have no eye for whom may not reveal them', async () => {
    revealable = false
    show()
    const sheet = await screen.findByRole('region', { name: 'Test Buyer' })
    expect(await within(sheet).findByText('555-0100')).toBeInTheDocument()
    await waitFor(() => expect(http.get.mock.calls.some(([u]) => u === '/customers/meta')).toBe(true))
    expect(within(sheet).queryByRole('button', { name: /^Show / })).toBeNull()
  })

  it('whom may reveal them presses the eye: the server answers the real value, the eye hides it again', async () => {
    revealable = true
    http.get.mockClear()
    show()
    const sheet = await screen.findByRole('region', { name: 'Test Buyer' })
    fireEvent.click(await within(sheet).findByRole('button', { name: 'Show email' }))
    expect(await within(sheet).findByText('real.buyer@example.test')).toBeInTheDocument()
    expect(http.get.mock.calls.map(([u]) => u)).toContain('/customers/9/reveal?field=email')
    expect(within(sheet).queryByText('416-555-0177')).toBeNull()  // only what was asked for
    fireEvent.click(within(sheet).getByRole('button', { name: 'Hide email' }))
    expect(within(sheet).queryByText('real.buyer@example.test')).toBeNull()
    revealable = false
  })
})
