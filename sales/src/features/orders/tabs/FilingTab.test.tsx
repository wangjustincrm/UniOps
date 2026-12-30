import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { PermissionProvider, ToastProvider } from '@/platform-ui'
import type { OrderRead } from '../ordersApi'
import { FilingTab } from './FilingTab'

// An order's filing (user 2026-12-01): its two paths for every reader; Change… and File automatically again only for
// whom may operate orders.

const order = (over: Partial<OrderRead> = {}) => ({ id: 7, version: 3, customer_group: 'Retail EDI › Loblaws › Ontario › Pickering › DC',
  place: 'Canada › Ontario › Pickering', classified_by: 'auto', ...over }) as OrderRead

function renderAs(keys: string[], o: OrderRead) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><ToastProvider><PermissionProvider can={(k) => keys.includes(k)}>
    <FilingTab o={o} /></PermissionProvider></ToastProvider></QueryClientProvider>)
}

describe('the Filing tab', () => {
  it('a reader sees where the order is filed and cannot change it; an operator can (the pair)', () => {
    const { unmount } = renderAs(['sales.read'], order())
    expect(screen.getByTitle('Retail EDI › Loblaws › Ontario › Pickering › DC')).toBeInTheDocument()
    expect(screen.getByText(/Filed from the order/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Change…' })).toBeNull()
    unmount()
    renderAs(['sales.read', 'sales.order.operate'], order())
    expect(screen.getByRole('button', { name: 'Change…' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'File automatically again' })).toBeNull()  // already automatic
  })

  it('names its customer only when the server sent one (to whom may read customers): the pair', () => {
    const { unmount } = renderAs(['sales.read', 'sales.customer.read'], { ...order(), customer: { id: 42 } } as OrderRead)
    expect(screen.getByText('Customer')).toBeInTheDocument()
    expect(screen.getByText('Open customer #42')).toBeInTheDocument()
    unmount()
    renderAs(['sales.read'], { ...order(), customer: null } as OrderRead)
    expect(screen.queryByText('Customer')).toBeNull()
    expect(screen.queryByText(/Open customer/)).toBeNull()
  })

  it('a filing a person set can be given back to the derivation', () => {
    renderAs(['sales.read', 'sales.order.operate'], order({ classified_by: 'person' }))
    expect(screen.getByText(/Set by a person/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'File automatically again' })).toBeInTheDocument()
  })
})
