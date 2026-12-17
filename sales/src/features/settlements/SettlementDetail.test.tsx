import { describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { PermissionProvider, RecordContainerContext } from '@/platform-ui'
import { openTab } from '@/platform-ui/testing'
import type { SettlementDetail as Detail, SettlementRowRead } from './settlementsApi'

// An Amazon settlement's By type tab (2026-12-17): its lines added up by type are the record's, read from
// /settlements/:id, never a list field. Synthetic data only.

const http = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn(), download: vi.fn(), file: vi.fn() }))
vi.mock('@/lib/api', () => ({ api: http }))
const { SettlementDetail } = await import('./SettlementsPage')

const ROW = {
  id: 5, gateway: 'Amazon', batch_id: '9000000001', settled_at: '2026-12-17T00:00:00Z', settled_date: '2026-12-16', settled_week: '2026-12-14',
  settled_month: '2026-12-01', state: 'Deposited', payment_method: null, currency: 'CAD', sales_amount: '114.97', sales_count: 2,
  refund_amount: '39.99', refund_count: 1, fee_amount: '51.99', net_amount: '22.99', declined_count: 0, voided_count: 0,
  chargeback_amount: '0', chargeback_count: 0, returned_amount: '0', returned_count: 0, other_count: 0, pending_count: 0,
  transaction_count: 4, matched_net: '34.99', difference: '0', unmatched_count: 0, probable_count: 0, transactions_read_at: null,
  transfer_amount: null, carried_amount: null, notes: null, issue: null,
} as unknown as SettlementRowRead
const DETAIL: Detail = { ...ROW, breakdown: [
  { transaction_type: 'ServiceFee', amount_type: 'Cost of Advertising', amount_description: 'TransactionTotalAmount', amount: '-29.99', count: 1, currency: 'CAD' },
] }

http.get.mockImplementation(async (url: string) => {
  const path = url.split('?')[0]
  if (path === '/settlements/5') return DETAIL
  if (path.endsWith('/meta')) return { version: 1, fields: [], searchable: false, default_sort: [] }
  return { items: [], total: 0 }
})

describe("a settlement's record", () => {
  it('an Amazon settlement shows its lines by type, read from the record', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={qc}><PermissionProvider can={() => true}>
      <RecordContainerContext.Provider value={{ kind: 'tab', close: () => {} }}><SettlementDetail s={ROW} /></RecordContainerContext.Provider>
    </PermissionProvider></QueryClientProvider>)
    const sheet = await screen.findByRole('region', { name: 'Settlement 5' })
    await waitFor(() => expect(within(sheet).getByRole('tab', { name: 'By type' })).toBeInTheDocument())
    await openTab(sheet, 'By type')
    const table = await within(sheet).findByRole('table', { name: 'By type' })
    expect(within(table).getByText('Cost of Advertising')).toBeInTheDocument()
    expect(within(table).getByText(/29\.99/)).toBeInTheDocument()
  })
})
