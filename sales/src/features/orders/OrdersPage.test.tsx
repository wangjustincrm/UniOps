import { beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
// eslint-disable-next-line no-restricted-imports -- the test stands in for another page asking for a view
import { PermissionProvider, ToastProvider, ViewsProvider, requestView } from '@/platform-ui'
import { type ListMeta } from '@/platform-ui/resource/listMeta'
import { type SavedView, type ViewsClient } from '@/platform-ui/resource/viewsApi'
import { MemoryRouter } from 'react-router-dom'
import { chooseMoreAction, chooseOption, expectNoMoreAction, noticeIn, openTab, pickSuggestion } from '@/platform-ui/testing'
import type { OrderDetail, OrderRead } from './ordersApi'
import { holds } from '@/hooks/usePermissions'

// Orders with its views (the old Review page is the "Needs review" view) and
// Re-check on Review orders, in the list and in the detail.

const order: OrderRead = {
  id: 4, order_number: 104, partner_code: 'SHOP', source_type: 'SHOPIFY', source_order_id: '1', source_order_number: '9302',
  source_reference: 'SHOP-9302', partner_name: 'Shopify', order_date: '2026-10-29', requested_delivery_date: null, ship_to: { name: 'A B', city: 'Montréal' },
  currency: 'CAD', total: '100.00', fulfillment_status: 'Review', invoice_status: 'Not Required', order_state: 'On Hold',
  order_status: 'On Hold', on_hold_reason: 'Needs Review', order_status_label: 'On Hold: Needs Review', short_shipped: false, status_detail: 'line 5: item not in the Item Master', status_detail_at: null, status_detail_kind: null,
  shadow: false, shopify_fulfillment_status: null, source_cancelled_at: null,
  hold_reason: null, review_reason: 'line 5: item not in the Item Master (sku=NOPE; 1 CASE)', historical: false,
  first_received_at: '2026-10-29T12:00:00Z', paid_at: '2026-10-29T12:00:00Z', archived_in_shopify_at: null,
  archive_suppressed: false, shopify_financial_status: 'paid', source_updated_at: null, version: 1,
  created_at: '2026-10-29T12:00:00Z', updated_at: null,
}
const pending: OrderRead = { ...order, id: 5, order_number: 105, source_order_number: '9303', source_reference: 'SHOP-9303', fulfillment_status: 'Pending',
  order_state: 'Active', review_reason: null, order_status: 'To Fulfill', on_hold_reason: null, order_status_label: 'To Fulfill', status_detail: 'Sends at', status_detail_at: '2026-10-29T15:00:00Z' }
const detail: OrderDetail = { ...order, bill_to: null, dc_number: null, notes: null, shipments: [], documents: [{ id: 9, kind: 'SHOPIFY_ORDER_JSON', direction: 'IN', remote_name: 'orders page 1', created_at: order.created_at,
    file_status: null, ack_status: null, st02: null, sent_at: null, error: null, ack_detail: null }],
  timeline: [], lines: [{ id: 1, line_no: 5, item_code: null, source: { sku: 'NOPE' }, ordered_qty: '1', order_unit: 'CASE', factor_ea: null,
    qty_ea: null, unit_price: '1', line_status: 'Active', removed: false, problem: 'item not in the Item Master' }] }
const meta: ListMeta = {
  version: 1, searchable: true, default_sort: ['-order_number'],
  fields: [
    { name: 'order_number', label: 'Order', type: 'number', enum_values: [], filterable: true, sortable: true, groupable: false, operators: ['eq'] },
    { name: 'fulfillment_status', label: 'Status', type: 'enum', enum_values: ['Review', 'Pending'], filterable: true, sortable: true, groupable: true, operators: ['eq', 'in'] },
    // the Shopify column's fields (it searches them, user 2026-12-02)
    ...['shopify_financial_status', 'shopify_fulfillment_status', 'archived_in_shopify_at', 'source_cancelled_at'].map((name) => (
      { name, label: name, type: 'text' as const, enum_values: [], filterable: true, sortable: true, groupable: false, operators: ['eq' as const] })),
  ],
  // As sales-api OrderRepository.client_columns: the cells only this page has.
  client_columns: ['status_detail', 'shopify', 'ship_to_place'],
  views: [
    { key: 'all', name: 'All', state: { version: 1, hidden: ['review_reason'] } },
    { key: 'cols', name: 'Cols', state: { version: 1, columns: ['source_reference', 'status_detail', 'shopify', 'ship_to_place'] } },
    { key: 'needs_review', name: 'Needs review', state: { version: 1, filters: [{ field: 'fulfillment_status', op: 'eq', value: 'Review' }] } },
  ],
}

const api = vi.hoisted(() => ({ resolve: vi.fn(), fetchOrder: vi.fn(), list: vi.fn(), send: vi.fn(), replace: vi.fn(),
  preview: vi.fn(), create: vi.fn(), submit: vi.fn(), update: vi.fn(), prices: vi.fn(), amend: vi.fn(), reorder: vi.fn(), get: vi.fn(), details: vi.fn() }))
vi.mock('./ordersApi', async (orig) => {
  const real = await orig<typeof import('./ordersApi')>()
  return { ...real, ordersClient: { ...real.ordersClient, list: api.list, meta: async () => meta, get: api.get },
    fetchOrder: api.fetchOrder, resolveReview: api.resolve, send940: api.send, replace940: api.replace,
    previewManual: api.preview, createManual: api.create, submitManual: api.submit, updateManual: api.update,
    setInvoicePrices: api.prices, amendOrder: api.amend, reorderOrder: api.reorder, fillPoDetails: api.details }
})
const look = vi.hoisted(() => ({ customers: vi.fn() }))
vi.mock('../configuration/lookups', () => ({
  manualPartnerOptions: look.customers,
  itemOptions: vi.fn(async (q: string) => [{ value: 'CF0092', label: 'CF0092', hint: 'Formula stage 1' },
    { value: 'CF0010', label: 'CF0010', hint: `match for ${q}` }]),
  itemUnits: vi.fn(async (code: string) => code === 'CF0092'
    ? [{ value: 'EA', label: 'EA (1)' }, { value: '2PACK', label: '2PACK (2 EA)' }, { value: 'CASE', label: 'CASE (6 EA)' }]
    : [{ value: 'EA', label: 'EA (1)' }, { value: 'CASE', label: 'CASE (12 EA)' }]),
}))
const { default: OrdersPage } = await import('./OrdersPage')

function fakeViews(mine: SavedView[] = []): ViewsClient & { rows: SavedView[] } {
  const rows = [...mine]
  return {
    rows,
    list: vi.fn(async () => [...rows]),
    create: vi.fn(async (resource, name, state) => { const v = { id: rows.length + 10, resource, name, state, is_default: false, sort: 0, version: 1, stale: false }; rows.push(v); return v }),
    update: vi.fn(async (id, data) => { const v = rows.find((r) => r.id === id)!; Object.assign(v, data, { version: v.version + 1 }); return v }),
    remove: vi.fn(async (id) => { rows.splice(rows.findIndex((r) => r.id === id), 1) }),
    setDefault: vi.fn(async (id, on) => { rows.forEach((r) => { r.is_default = on && r.id === id }); return rows.find((r) => r.id === id)! }),
  }
}

let client: QueryClient
function renderAs(keys: string[], views: ViewsClient = fakeViews()) {
  const qc = client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<MemoryRouter><QueryClientProvider client={qc}><ToastProvider><ViewsProvider client={views}>
    <PermissionProvider can={holds((k) => keys.includes(k))}><OrdersPage /></PermissionProvider></ViewsProvider></ToastProvider></QueryClientProvider></MemoryRouter>)
}
const lastFilters = () => (api.list.mock.calls.at(-1)![0].filters ?? [])
/** The order sheet's Lines tab, and its lifecycle table. */
const linesOf = async (sheet: HTMLElement) => {
  await openTab(sheet, 'Lines')
  return within(sheet).findByRole('table', { name: 'Order lines' })
}

describe('Orders: Re-check on Review orders', () => {
  beforeEach(() => {
    api.fetchOrder.mockReset(); api.fetchOrder.mockResolvedValue(detail)
    api.list.mockReset(); api.list.mockImplementation(async () => ({ items: [order, pending], total: 2 }))
  })

  it('in the detail: why it is held; Re-check needs sales.order.operate and says that it ran', async () => {
    const { unmount } = renderAs(['sales.read'])
    fireEvent.click(await screen.findByText('9302'))
    let dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText(/item not in the Item Master \(sku=NOPE/)).toBeInTheDocument()  // Overview: the banner
    await openTab(dialog, 'Lines')
    expect(within(dialog).getByText('unmatched')).toBeInTheDocument()
    expect(within(dialog).queryByText('Re-check')).not.toBeInTheDocument()
    unmount()
    api.resolve.mockResolvedValue({ id: 4, status: 'done', note: 'still in review: line 5: item not in the Item Master' })
    renderAs(['sales.read', 'sales.order.operate'])
    fireEvent.click(await screen.findByText('9302'))
    dialog = await screen.findByRole('dialog')
    fireEvent.click(await within(dialog).findByText('Re-check'))
    await waitFor(() => expect(api.resolve).toHaveBeenCalledWith(4, order.version))
    // the sheet's status row: that it ran, and what is still wrong
    await waitFor(() => expect(noticeIn(dialog)).toHaveTextContent(/re-checked at .*: still in review: line 5: item not in the Item Master/))
  })

  it('a re-check shows the new reason and lines at once, without reopening or reloading', async () => {
    const fixed = { ...detail, review_reason: 'line 5: the variant title looks like a pack size this item has no unit for',
      lines: [{ ...detail.lines[0], item_code: 'CF0092', problem: 'the variant title looks like a pack size this item has no unit for' }] }
    api.resolve.mockImplementation(async () => {
      api.fetchOrder.mockResolvedValue(fixed)  // the server's state after the re-check
      return { id: 4, status: 'done', note: `still in review: ${fixed.review_reason}` }
    })
    renderAs(['sales.read', 'sales.order.operate'])
    fireEvent.click(await screen.findByText('9302'))
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText(/item not in the Item Master \(sku=NOPE/)).toBeInTheDocument()
    fireEvent.click(within(dialog).getByText('Re-check'))
    await waitFor(() => expect(within(dialog).queryByText(/item not in the Item Master \(sku=NOPE/)).not.toBeInTheDocument())
    await openTab(dialog, 'Lines')
    expect(within(dialog).getByText('CF0092')).toBeInTheDocument()
  })

  it('in the list: a row action on Review orders only, which does not open the order', async () => {
    api.resolve.mockResolvedValue({ id: 4, status: 'done', note: 'still in review: line 5: x' })
    renderAs(['sales.read', 'sales.order.operate'])
    const reviewRow = (await screen.findByText('9302')).closest('tr')!
    const pendingRow = screen.getByText('9303').closest('tr')!
    expect(within(pendingRow).queryByText('Re-check')).toBeNull()
    fireEvent.click(within(reviewRow).getByText('Re-check'))
    await waitFor(() => expect(api.resolve).toHaveBeenCalledWith(4, order.version))
    await waitFor(() => expect(noticeIn()).toHaveTextContent(/still in review: line 5: x/))  // the list's status row
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('Orders: views', () => {
  beforeEach(() => { api.list.mockReset(); api.list.mockImplementation(async () => ({ items: [order], total: 1 })) })

  it('opens with the first system view; Needs review is the old Review list', async () => {
    renderAs(['sales.read'])
    const picker = await screen.findByRole('button', { name: 'View: All' })
    expect(api.list).toHaveBeenCalledTimes(1)  // waits for the view: one request, not two
    expect(lastFilters()).toEqual([])
    expect(screen.queryByRole('columnheader', { name: /Review reason/ })).toBeNull()  // All hides it
    fireEvent.click(picker)
    fireEvent.click(within(await screen.findByRole('group', { name: 'System views' })).getByText('Needs review'))
    await waitFor(() => expect(lastFilters()).toEqual([{ field: 'fulfillment_status', op: 'eq', value: 'Review' }]))
    expect(screen.getByRole('columnheader', { name: /Review reason/ })).toBeInTheDocument()
  })

  it('a change marks the view unsaved; Reset goes back; Save as new keeps it as mine', async () => {
    const views = fakeViews()
    renderAs(['sales.read'], views)
    await screen.findByRole('button', { name: 'View: All' })
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: '9302' } })
    fireEvent.keyDown(screen.getByLabelText('Search'), { key: 'Enter' })
    expect(await screen.findByRole('button', { name: 'View: All (unsaved changes)' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Reset to the saved view' }))
    await waitFor(() => expect(api.list.mock.calls.at(-1)![0].search).toBeUndefined())
    expect(screen.getByRole('button', { name: 'View: All' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: '9302' } })
    fireEvent.keyDown(screen.getByLabelText('Search'), { key: 'Enter' })
    expect(screen.queryByRole('button', { name: 'Save view' })).toBeNull()  // a system view: only Save as new
    fireEvent.click(await screen.findByRole('button', { name: 'Save as a new view' }))
    const dialog = await screen.findByRole('dialog', { name: 'Save as a new view' })
    fireEvent.change(within(dialog).getByLabelText('View name'), { target: { value: 'Mine 9302' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(views.create).toHaveBeenCalledWith('orders', 'Mine 9302', expect.objectContaining({ search: '9302', version: 1 })))
    expect(await screen.findByRole('button', { name: 'View: Mine 9302' })).toBeInTheDocument()
  })

  it('my default view opens the list; a requested system view wins once', async () => {
    const views = fakeViews([{ id: 7, resource: 'orders', name: 'Big', is_default: true, sort: 0, version: 1, stale: false,
      state: { version: 1, sort: [], group: [], filters: [{ field: 'order_number', op: 'eq', value: '104' }], pageSize: 25, columns: [], hidden: [] } }])
    const { unmount } = renderAs(['sales.read'], views)
    expect(await screen.findByRole('button', { name: 'View: Big' })).toBeInTheDocument()
    expect(lastFilters()).toEqual([{ field: 'order_number', op: 'eq', value: '104' }])
    unmount()
    requestView('orders', 'needs_review')  // e.g. the old /review address
    renderAs(['sales.read'], views)
    expect(await screen.findByRole('button', { name: 'View: Needs review' })).toBeInTheDocument()
  })
})

describe('Orders: 940s (P4)', () => {
  const sentOrder: OrderRead = { ...pending, id: 6, order_number: 106, source_order_number: '9304', source_reference: 'SHOP-9304', fulfillment_status: '940 Sent' }
  const out = (id: number, file_status: string, ack_status: string, st02: string) => ({ id, kind: '940_EDI', direction: 'OUT' as const,
    remote_name: `940-SHOP-${st02}.edi`, created_at: order.created_at, file_status, ack_status, st02, sent_at: '2026-10-30T14:00:00Z',
    error: null, ack_detail: null })
  beforeEach(() => {
    api.send.mockReset(); api.replace.mockReset()
    api.list.mockReset(); api.list.mockImplementation(async () => ({ items: [pending, sentOrder], total: 2 }))
  })

  it('Reorder for this customer (More) makes a draft copy and opens it; it needs sales.order.operate', async () => {
    api.fetchOrder.mockResolvedValue({ ...detail, ...pending, documents: [] })
    const { unmount } = renderAs(['sales.read'])
    fireEvent.click(await screen.findByText('9303'))
    let dialog = await screen.findByRole('dialog')
    await within(dialog).findByRole('tab', { name: /^Activity/ })
    fireEvent.keyDown(within(dialog).getByRole('button', { name: 'More actions' }), { key: 'Enter' })
    expect(screen.queryByRole('menuitem', { name: 'Reorder for this customer' })).toBeNull()
    unmount()
    const made = { ...pending, id: 77, source_reference: 'MAN-77', source_type: 'MANUAL', fulfillment_status: 'Draft' }
    api.reorder.mockResolvedValue(made)
    api.get.mockResolvedValue(made)
    renderAs(['sales.read', 'sales.order.operate'])
    fireEvent.click(await screen.findByText('9303'))
    dialog = await screen.findByRole('dialog')
    await within(dialog).findByRole('tab', { name: /^Activity/ })
    fireEvent.keyDown(within(dialog).getByRole('button', { name: 'More actions' }), { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Reorder for this customer' }))
    await waitFor(() => expect(api.reorder).toHaveBeenCalledWith(5))
    await waitFor(() => expect(api.fetchOrder).toHaveBeenCalledWith(77))  // the new draft opens
  })

  it('Send 940 now needs sales.order.operate and says the 940 is queued', async () => {
    api.fetchOrder.mockResolvedValue({ ...detail, ...pending, documents: [], send_940: 'send' })
    const { unmount } = renderAs(['sales.read'])
    fireEvent.click(await screen.findByText('9303'))
    let dialog = await screen.findByRole('dialog')
    await within(dialog).findByRole('tab', { name: /^Activity/ })  // the detail has loaded
    expect(within(dialog).queryByText('Send 940 now')).toBeNull()
    unmount()
    api.send.mockResolvedValue({ id: 5, status: 'done', note: '940 000000123 queued' })
    renderAs(['sales.read', 'sales.order.operate'])
    fireEvent.click(await screen.findByText('9303'))
    dialog = await screen.findByRole('dialog')
    fireEvent.click(await within(dialog).findByText('Send 940 now'))
    await waitFor(() => expect(api.send).toHaveBeenCalledWith(5, pending.version))
    await waitFor(() => expect(noticeIn(dialog)).toHaveTextContent('940 000000123 queued'))
  })

  it('a sent 940 shows Sent and the 997 apart; a change goes only through a confirmed replacement', async () => {
    api.fetchOrder.mockResolvedValue({ ...detail, ...sentOrder, documents: [out(30, 'Sent', 'Waiting', '000000122')], send_940: 'replace' })
    api.replace.mockResolvedValue({ id: 6, status: 'done', note: '940 000000124 queued' })
    renderAs(['sales.read', 'sales.order.operate'])
    fireEvent.click(await screen.findByText('9304'))
    const dialog = await screen.findByRole('dialog', { name: 'SHOP-9304' })
    await openTab(dialog, 'Documents')
    const table = within(dialog).getByRole('table', { name: 'Documents' })
    const row = within(table).getByText('940-SHOP-000000122.edi').closest('tr')!
    expect(within(row).getByText('Sent')).toBeInTheDocument()
    expect(within(row).getByText('Waiting')).toBeInTheDocument()  // sent, not accepted
    expect(within(dialog).queryByText('Send 940 now')).toBeNull()
    await chooseMoreAction(/^Replace 940…/, dialog)
    const confirm = await screen.findByRole('alertdialog', { name: 'Replace the live 940?' })
    fireEvent.click(within(confirm).getByRole('button', { name: 'Replace 940' }))  // nothing without why
    expect(api.replace).not.toHaveBeenCalled()
    fireEvent.change(within(confirm).getByLabelText(/^Why it is replaced/), { target: { value: 'wrong quantity' } })
    fireEvent.click(within(confirm).getByRole('button', { name: 'Replace 940' }))
    await waitFor(() => expect(api.replace).toHaveBeenCalledWith(6, sentOrder.version, 'wrong quantity'))
  })

  it('a replacement refused as changed keeps why, reads the order again, says what changed, and goes with the new version', async () => {
    const seen = { ...detail, ...sentOrder, documents: [out(30, 'Sent', 'Waiting', '000000122')], send_940: 'replace' as const }
    api.fetchOrder.mockResolvedValue(seen)
    api.replace.mockRejectedValueOnce(Object.assign(new Error('409'), { body: { error: { code: 'entity.stale', message: 'this order was changed by someone else; reload it', details: {} } } }))
    api.replace.mockResolvedValueOnce({ id: 6, status: 'done', note: '940 000000124 queued' })
    renderAs(['sales.read', 'sales.order.operate'])
    fireEvent.click(await screen.findByText('9304'))
    const dialog = await screen.findByRole('dialog', { name: 'SHOP-9304' })
    await chooseMoreAction(/^Replace 940…/, dialog)
    const confirm = await screen.findByRole('alertdialog', { name: 'Replace the live 940?' })
    fireEvent.change(within(confirm).getByLabelText(/^Why it is replaced/), { target: { value: 'wrong quantity' } })
    api.fetchOrder.mockResolvedValue({ ...seen, version: seen.version + 1, fulfillment_status: '940 Accepted' })
    fireEvent.click(within(confirm).getByRole('button', { name: 'Replace 940' }))
    await waitFor(() => expect(within(confirm).getByRole('alert')).toHaveTextContent(/The order changed.*Updated:/))
    expect(within(confirm).getByLabelText(/^Why it is replaced/)).toHaveValue('wrong quantity')
    fireEvent.click(within(confirm).getByRole('button', { name: 'Replace 940' }))
    await waitFor(() => expect(api.replace).toHaveBeenLastCalledWith(6, seen.version + 1, 'wrong quantity'))
  })

  it('a replacement whose new 940 fails its checks says why in the dialog, keeps why it is replaced, and goes once corrected', async () => {
    const said = 'the new 940 failed its checks, so nothing was changed and the 940 that went stays: ship_to.city is empty'
    api.fetchOrder.mockResolvedValue({ ...detail, ...sentOrder, documents: [out(30, 'Sent', 'Waiting', '000000122')], send_940: 'replace' })
    api.replace.mockRejectedValueOnce(Object.assign(new Error('x'), { body: { error: { code: 'file.failed_checks', message: said, details: {} } } }))
    api.replace.mockResolvedValueOnce({ id: 6, status: 'done', note: '940 000000124 queued' })
    renderAs(['sales.read', 'sales.order.operate'])
    fireEvent.click(await screen.findByText('9304'))
    const dialog = await screen.findByRole('dialog', { name: 'SHOP-9304' })
    await chooseMoreAction(/^Replace 940…/, dialog)
    const confirm = await screen.findByRole('alertdialog', { name: 'Replace the live 940?' })
    fireEvent.change(within(confirm).getByLabelText(/^Why it is replaced/), { target: { value: 'wrong quantity' } })
    fireEvent.click(within(confirm).getByRole('button', { name: 'Replace 940' }))
    await waitFor(() => expect(within(confirm).getByRole('alert')).toHaveTextContent(said))
    expect(within(confirm).getByLabelText(/^Why it is replaced/)).toHaveValue('wrong quantity')
    fireEvent.click(within(confirm).getByRole('button', { name: 'Replace 940' }))
    await waitFor(() => expect(api.replace.mock.calls).toEqual([[6, sentOrder.version, 'wrong quantity'], [6, sentOrder.version, 'wrong quantity']]))
  })

  it('a 940 that fails its checks says why and that it was not sent', async () => {
    api.fetchOrder.mockResolvedValue({ ...detail, ...pending, documents: [], send_940: 'send' })
    api.send.mockResolvedValue({ id: 5, status: 'done', problem: 'the 940 failed its checks and was not sent: ship_to.zip is empty' })
    renderAs(['sales.read', 'sales.order.operate'])
    fireEvent.click(await screen.findByText('9303'))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(await within(dialog).findByText('Send 940 now'))
    await waitFor(() => expect(noticeIn(dialog)).toHaveTextContent(/failed its checks and was not sent.*ship_to.zip is empty/))
  })
})

describe('Orders: column ids agree with the server (2026-11-10)', () => {
  it('the page has every column the server expects and every id its views name', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    api.list.mockResolvedValue({ items: [], total: 0 })
    renderAs(['sales.read'])
    await screen.findByRole('heading', { name: 'Orders' })
    await waitFor(() => expect(api.list).toHaveBeenCalled())
    expect(warn.mock.calls.filter((c) => String(c[0]).startsWith('[QueryTable'))).toEqual([])
    warn.mockRestore()
  })
})

describe('Orders: manual orders (FR-OB-19a) — New in the standard sheet, drafts as a view', () => {
  const manualDraft: OrderRead = { ...order, id: 9, order_number: 109, partner_code: 'MAN', partner_name: 'Manual orders', source_reference: 'MAN-109', source_type: 'MANUAL', source_order_number: 'REF-9',
    fulfillment_status: 'Draft', order_state: 'Draft', review_reason: null, version: 3,
    ship_to: { country: 'CA', name: 'Store 12', phone: '613-555-0100', address1: '1 Main St', city: 'Ottawa', province: 'ON', zip: 'K1A 0B1' } }
  const shipTo = { country: 'CA', name: 'Jane Doe', phone: '416-555-0100', address1: '10 King St W', city: 'Toronto', province: 'ON', zip: 'M5H 1A1' }
  async function fillShipTo(form: HTMLElement) {
    const st = within(form).getByRole('group', { name: 'Ship to' })
    fireEvent.change(within(st).getByLabelText(/^Name/), { target: { value: 'Jane Doe' } })
    fireEvent.change(within(st).getByLabelText(/^Address\b(?! line)/), { target: { value: '10 King St W' } })
    fireEvent.change(within(st).getByLabelText(/^City/), { target: { value: 'Toronto' } })
    fireEvent.change(within(st).getByLabelText(/^Phone/), { target: { value: '416-555-0100' } })
    await chooseOption(within(st).getByRole('combobox', { name: /^Province/ }), 'Ontario (ON)')
    fireEvent.change(within(st).getByLabelText(/^Postal code/), { target: { value: 'm5h1a1' } })
  }
  beforeEach(() => {
    Object.values(api).forEach((f) => f.mockReset())
    look.customers.mockReset(); look.customers.mockResolvedValue([{ value: 'MAN', label: 'Manual orders', hint: 'MAN' }])
    api.list.mockImplementation(async () => ({ items: [manualDraft], total: 1 }))
    api.fetchOrder.mockResolvedValue({ ...detail, ...manualDraft, requested_delivery_date: null, notes: null, lines: [
      { ...detail.lines[0], id: 91, item_code: 'CF0092', ordered_qty: '2', order_unit: 'CASE', problem: null }] })
  })

  it('New manual order needs sales.order.operate; it previews EA and saves only when every line converts', async () => {
    const { unmount } = renderAs(['sales.read'])
    await screen.findByText('REF-9')
    expect(screen.queryByRole('button', { name: 'New manual order' })).toBeNull()
    unmount()
    renderAs(['sales.read', 'sales.order.operate'])
    fireEvent.click(await screen.findByRole('button', { name: 'New manual order' }))
    const form = await screen.findByRole('dialog', { name: 'New manual order' })
    // the only MANUAL customer is chosen already, shown with its code
    expect(await within(form).findByRole('combobox', { name: 'Customer' })).toHaveTextContent('Manual orders — MAN')
    const unit = within(form).getByRole('combobox', { name: 'Unit 1' })
    expect(unit).toBeDisabled()  // until an item is chosen
    await pickSuggestion(within(form).getByRole('combobox', { name: 'Item 1' }), 'formula', /^CF0092/)
    expect(within(form).getByRole('combobox', { name: 'Item 1' })).toHaveTextContent('CF0092 — Formula stage 1')
    await waitFor(() => expect(within(form).getByRole('combobox', { name: 'Unit 1' })).toBeEnabled())
    await chooseOption(within(form).getByRole('combobox', { name: 'Unit 1' }), 'CASE (6 EA)')
    expect(within(form).getByRole('button', { name: 'Save draft' })).toBeDisabled()  // preview first
    api.preview.mockResolvedValueOnce([{ item_code: 'CF0092', quantity: '1', unit: 'CASE', qty_ea: null, problem: 'no conversion for unit CASE' }])
    fireEvent.click(within(form).getByRole('button', { name: 'Preview EA' }))
    expect(await within(form).findByText('no conversion for unit CASE')).toBeInTheDocument()
    expect(within(form).getByRole('button', { name: 'Save draft' })).toBeDisabled()
    api.preview.mockResolvedValueOnce([{ item_code: 'CF0092', quantity: '1', unit: 'CASE', qty_ea: 6, problem: null, weight_lb: '12.18' }])
    fireEvent.click(within(form).getByRole('button', { name: 'Preview EA' }))
    expect(await within(form).findByText(/About 12 lb/)).toHaveTextContent('suggested Purolator')  // a parcel, under 150 lb
    expect(await within(form).findByText('6')).toBeInTheDocument()
    api.create.mockResolvedValue({ ...manualDraft, id: 10, order_number: 110, source_reference: 'MAN-110' })
    fireEvent.click(within(form).getByRole('button', { name: 'Save draft' }))
    // Ship to is required: nothing is saved without it
    const st = within(form).getByRole('group', { name: 'Ship to' })
    expect(await within(st).findAllByText('Required')).toHaveLength(6)  // the phone too: carriers need it
    expect(api.create).not.toHaveBeenCalled()
    await fillShipTo(form)
    fireEvent.click(within(form).getByRole('button', { name: 'Save draft' }))
    await waitFor(() => expect(api.create).toHaveBeenCalledWith({ partner_code: 'MAN', customer_reference: null,
      requested_delivery_date: null, notes: null, ship_to: { ...shipTo, zip: 'm5h1a1' }, lines: [{ item_code: 'CF0092', quantity: 1, unit: 'CASE' }], carrier: null, reason: null }))
    expect(await screen.findByRole('dialog', { name: 'MAN-110' })).toBeInTheDocument()  // the new draft opens
  })

  it('a draft is submitted from its row, and edited with the same form in its sheet', async () => {
    api.submit.mockResolvedValue({ ...manualDraft, fulfillment_status: 'Pending' })
    api.update.mockResolvedValue({ ...manualDraft, version: 4 })
    renderAs(['sales.read', 'sales.order.operate'])
    const row = (await screen.findByText('REF-9')).closest('tr')!
    fireEvent.click(within(row).getByRole('button', { name: 'Submit' }))
    await waitFor(() => expect(api.submit).toHaveBeenCalledWith(9, 3))
    expect(screen.queryByRole('dialog')).toBeNull()  // the row action does not open the order
    fireEvent.click(within(row).getByText('REF-9'))
    const sheet = await screen.findByRole('dialog', { name: 'MAN-109' })
    fireEvent.click(await within(sheet).findByRole('button', { name: 'Edit draft' }))
    expect(await within(sheet).findByLabelText('Quantity 1')).toHaveValue(2)  // the draft's own line
    expect(within(within(sheet).getByRole('group', { name: 'Ship to' })).getByLabelText(/^City/)).toHaveValue('Ottawa')  // and address
    api.preview.mockResolvedValueOnce([{ item_code: 'CF0092', quantity: '3', unit: 'CASE', qty_ea: 18, problem: null }])
    fireEvent.change(within(sheet).getByLabelText('Quantity 1'), { target: { value: '3' } })
    fireEvent.click(within(sheet).getByRole('button', { name: 'Preview EA' }))
    expect(await within(sheet).findByText('18')).toBeInTheDocument()
    fireEvent.click(within(sheet).getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(api.update).toHaveBeenCalledWith(9, expect.objectContaining({ partner_code: 'MAN', customer_reference: 'REF-9',
      ship_to: manualDraft.ship_to, lines: [{ item_code: 'CF0092', quantity: 3, unit: 'CASE' }] }), 3))
  })

  const clerk = ['sales.read', 'sales.customer.read', 'sales.order.create']
  it('a Sales Clerk makes manual orders and acts on its own draft only (user 2026-12-14)', async () => {
    api.list.mockImplementation(async () => ({ items: [{ ...manualDraft, mine: true }], total: 1 }))
    api.fetchOrder.mockResolvedValue({ ...detail, ...manualDraft, mine: true })
    const { unmount } = renderAs(clerk)
    const row = (await screen.findByText('REF-9')).closest('tr')!
    expect(screen.getByRole('button', { name: 'New manual order' })).toBeInTheDocument()
    expect(within(row).getByRole('button', { name: 'Submit' })).toBeInTheDocument()
    fireEvent.click(within(row).getByText('REF-9'))
    const sheet = await screen.findByRole('dialog', { name: 'MAN-109' })
    expect(await within(sheet).findByRole('button', { name: 'Edit draft' })).toBeInTheDocument()
    await chooseMoreAction(/^Cancel draft/)
    unmount()
    // someone else's draft: none of them (the positive half above, and an operator below)
    api.list.mockImplementation(async () => ({ items: [{ ...manualDraft, mine: false }], total: 1 }))
    api.fetchOrder.mockResolvedValue({ ...detail, ...manualDraft, mine: false })
    const other = renderAs(clerk)
    const theirs = (await screen.findByText('REF-9')).closest('tr')!
    expect(within(theirs).queryByRole('button', { name: 'Submit' })).toBeNull()
    fireEvent.click(within(theirs).getByText('REF-9'))
    const sheet2 = await screen.findByRole('dialog', { name: 'MAN-109' })
    await within(sheet2).findByRole('tab', { name: /^Lines/ })
    expect(within(sheet2).queryByRole('button', { name: 'Edit draft' })).toBeNull()
    await expectNoMoreAction(/^Cancel draft/)
    other.unmount()
    renderAs(['sales.read', 'sales.order.operate'])
    expect(within((await screen.findByText('REF-9')).closest('tr')!).getByRole('button', { name: 'Submit' })).toBeInTheDocument()
  })

  const line = (n: string) => ({ id: 90, line_no: 1, item_code: 'CF0092', source: {}, ordered_qty: n, order_unit: 'CASE', factor_ea: '6', qty_ea: Number(n) * 6,
    unit_price: null, line_status: 'Active', removed: false, problem: null })
  const opened = async () => {
    fireEvent.click(within((await screen.findByText('REF-9')).closest('tr')!).getByText('REF-9'))
    return screen.findByRole('dialog', { name: 'MAN-109' })
  }
  const edit = async (sheet: HTMLElement, n: string) => {
    fireEvent.click(await within(sheet).findByRole('button', { name: 'Edit draft' }))
    await change(sheet, n)
  }
  const change = async (sheet: HTMLElement, n: string) => {
    fireEvent.change(await within(sheet).findByLabelText('Quantity 1'), { target: { value: n } })
    api.preview.mockResolvedValueOnce([{ item_code: 'CF0092', quantity: n, unit: 'CASE', qty_ea: Number(n) * 6, problem: null }])
    fireEvent.click(within(sheet).getByRole('button', { name: 'Preview EA' }))
    await waitFor(() => expect(within(sheet).getByRole('button', { name: 'Save changes' })).toBeEnabled())
  }

  it('a draft saved twice by the same person goes with the version the first save made; Submit too', async () => {
    const read = (version: number, n: string) => ({ ...detail, ...manualDraft, version, lines: [line(n)] })
    api.fetchOrder.mockResolvedValue(read(3, '2'))
    api.update.mockImplementation(async (_id: number, body: { lines: { quantity: number }[] }, version: number) => {
      api.fetchOrder.mockResolvedValue(read(version + 1, String(body.lines[0].quantity)))
      return { ...manualDraft, version: version + 1 }
    })
    api.submit.mockResolvedValue({ ...manualDraft, fulfillment_status: 'Pending' })
    renderAs(['sales.read', 'sales.order.operate'])
    const sheet = await opened()
    await edit(sheet, '3')
    fireEvent.click(within(sheet).getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(api.update.mock.calls.map((c) => c[2])).toEqual([3]))
    await edit(sheet, '4')
    fireEvent.click(within(sheet).getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(api.update.mock.calls.map((c) => c[2])).toEqual([3, 4]))
    fireEvent.click(await within(sheet).findByRole('button', { name: 'Submit' }))
    await waitFor(() => expect(api.submit).toHaveBeenCalledWith(9, 5))
  })

  it('after a save nothing can be pressed, and nobody is said to have changed it, until the draft and the list are read again', async () => {
    const read = (version: number) => ({ ...detail, ...manualDraft, version, lines: [line('2')] })
    api.fetchOrder.mockResolvedValue(read(3))
    let draft: (v: unknown) => void = () => {}
    let list: (v: unknown) => void = () => {}
    api.update.mockImplementation(async () => {
      api.fetchOrder.mockImplementation(() => new Promise((r) => { draft = r }))
      api.list.mockImplementation(() => new Promise((r) => { list = r }))
      return { ...manualDraft, version: 4 }
    })
    renderAs(['sales.read', 'sales.order.operate'])
    const sheet = await opened()
    await edit(sheet, '3')
    const before = api.list.mock.calls.length
    fireEvent.click(within(sheet).getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(api.list.mock.calls.length).toBeGreaterThan(before))  // saved: being read again
    const quiet = () => {
      for (const name of ['Submit', 'Edit draft', 'Save changes', 'Saving…']) expect(within(sheet).queryByRole('button', { name })).toBeNull()
      expect(within(sheet).queryByText('Someone else saved this record meanwhile')).toBeNull()  // it was this person
    }
    await waitFor(quiet)
    draft(read(4))  // the draft has come, the list has not
    await new Promise((r) => setTimeout(r, 50))
    quiet()
    list({ items: [{ ...manualDraft, version: 4 }], total: 1 })
    expect(await within(sheet).findByRole('button', { name: 'Submit' })).toBeInTheDocument()
  })

  it("someone else's save while a draft is edited is said, what is typed stays with the version seen, and Reload takes theirs", async () => {
    const read = (version: number, n: string) => ({ ...detail, ...manualDraft, version, lines: [line(n)] })
    api.fetchOrder.mockResolvedValue(read(3, '2'))
    api.update.mockRejectedValueOnce(Object.assign(new Error('409'), { body: { error: { code: 'entity.stale', message: 'this order was changed by someone else; reload it', details: {} } } }))
    api.update.mockResolvedValueOnce({ ...manualDraft, version: 5 })
    renderAs(['sales.read', 'sales.order.operate'])
    const sheet = await opened()
    await edit(sheet, '3')
    api.fetchOrder.mockResolvedValue(read(4, '8'))
    await client.invalidateQueries()
    expect(await within(sheet).findByText('Someone else saved this record meanwhile')).toBeInTheDocument()
    expect(within(sheet).getByLabelText('Quantity 1')).toHaveValue(3)
    fireEvent.click(within(sheet).getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(api.update.mock.calls.map((c) => c[2])).toEqual([3]))  // never the version of what was not seen
    fireEvent.click(await within(sheet).findByRole('button', { name: /^Reload/ }))
    await waitFor(() => expect(within(sheet).getByLabelText('Quantity 1')).toHaveValue(8))
    expect(within(sheet).getByRole('button', { name: 'Save changes' })).toBeDisabled()  // the preview of the old lines is gone
    api.preview.mockResolvedValueOnce([{ item_code: 'CF0092', quantity: '8', unit: 'CASE', qty_ea: 48, problem: null }])
    fireEvent.click(within(sheet).getByRole('button', { name: 'Preview EA' }))
    expect(await within(sheet).findByText('48')).toBeInTheDocument()
    fireEvent.click(within(sheet).getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(api.update).toHaveBeenLastCalledWith(9, expect.objectContaining({ lines: [{ item_code: 'CF0092', quantity: 8, unit: 'CASE' }] }), 4))
  })

  it("the unit offers only the item's units and goes back to EA when the item changes", async () => {
    renderAs(['sales.read', 'sales.order.operate'])
    fireEvent.click(await screen.findByRole('button', { name: 'New manual order' }))
    const form = await screen.findByRole('dialog', { name: 'New manual order' })
    await pickSuggestion(await within(form).findByRole('combobox', { name: 'Item 1' }), 'CF', /^CF0092/)
    await waitFor(() => expect(within(form).getByRole('combobox', { name: 'Unit 1' })).toBeEnabled())
    fireEvent.keyDown(within(form).getByRole('combobox', { name: 'Unit 1' }), { key: 'Enter' })
    expect((await screen.findAllByRole('option')).map((o) => o.textContent)).toEqual(['EA (1)', '2PACK (2 EA)', 'CASE (6 EA)'])
    fireEvent.click(screen.getByRole('option', { name: '2PACK (2 EA)' }))
    await waitFor(() => expect(within(form).getByRole('combobox', { name: 'Unit 1' })).toHaveTextContent('2PACK (2 EA)'))
    await pickSuggestion(within(form).getByRole('combobox', { name: 'Item 1' }), 'CF', /^CF0010/)  // no 2PACK there
    await waitFor(() => expect(within(form).getByRole('combobox', { name: 'Unit 1' })).toHaveTextContent('EA (1)'))
  })

  it('with no MANUAL customer, the form says where to add one instead of an empty list', async () => {
    look.customers.mockResolvedValue([])
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<MemoryRouter><QueryClientProvider client={qc}><ToastProvider><ViewsProvider client={fakeViews()}>
      <PermissionProvider can={holds((k) => ['sales.read', 'sales.order.operate'].includes(k))}><OrdersPage /></PermissionProvider>
    </ViewsProvider></ToastProvider></QueryClientProvider></MemoryRouter>)
    fireEvent.click(await screen.findByRole('button', { name: 'New manual order' }))
    const form = await screen.findByRole('dialog', { name: 'New manual order' })
    expect(await within(form).findByText(/manual orders use partners whose channel is Manual/)).toBeInTheDocument()
    expect(within(form).getByRole('link', { name: 'Configuration → Partners' })).toHaveAttribute('href', '/config/partners')
    expect(within(form).queryByRole('combobox', { name: 'Customer' })).toBeNull()
  })

  it('with several MANUAL customers none is chosen for you', async () => {
    look.customers.mockResolvedValue([{ value: 'MAN', label: 'Manual orders', hint: 'MAN' }, { value: 'STAFF', label: 'Staff purchases', hint: 'STAFF' }])
    renderAs(['sales.read', 'sales.order.operate'])
    fireEvent.click(await screen.findByRole('button', { name: 'New manual order' }))
    const form = await screen.findByRole('dialog', { name: 'New manual order' })
    expect(await within(form).findByRole('combobox', { name: 'Customer' })).not.toHaveTextContent('Manual orders')
  })
})

describe('the order detail: Ship to and Bill to with where they came from', () => {
  beforeEach(() => { Object.values(api).forEach((f) => f.mockReset()); api.list.mockResolvedValue({ items: [pending], total: 1 }) })
  // Bill to is the buyer's own detail: shown to whom may read customers (sales.customer.read), not to every reader.
  const open = async (d: Partial<OrderDetail>, keys = ['sales.read', 'sales.customer.read']) => {
    api.fetchOrder.mockResolvedValue({ ...detail, ...pending, ...d })
    renderAs(keys)
    fireEvent.click(await screen.findByText('9303'))
    return screen.findByRole('dialog', { name: 'SHOP-9303' })
  }
  // Overview: Ship to and Bill to side by side, each a card
  const value = (sheet: HTMLElement, term: string) => within(sheet).getByRole('region', { name: term })

  it('an 850: the ShipTo with its GLN and Walmart DC, the BillTo with its code', async () => {
    const sheet = await open({ source_type: 'EDI_850', dc_number: '6097',
      ship_to: { gln: '0605388000123', name: 'WALMART DC 6097', address1: '6800 Maritz Dr', city: 'Mississauga', province: 'ON', zip: 'L5W 1W2', country: 'CA' },
      bill_to: { name: 'Walmart Canada', code: '0605388000000' } })
    await within(sheet).findByText('6800 Maritz Dr')
    expect(value(sheet, 'Ship to')).toHaveTextContent('WALMART DC 6097')
    expect(value(sheet, 'Ship to')).toHaveTextContent('Mississauga ON L5W 1W2')
    expect(value(sheet, 'Ship to')).toHaveTextContent('From the 850 ShipTo · GLN 0605388000123 · DC 6097')
    expect(value(sheet, 'Bill to')).toHaveTextContent('Walmart Canada')
    expect(value(sheet, 'Bill to')).toHaveTextContent('From the 850 BillTo · code 0605388000000')
  })

  it('Shopify: the shipping address; a manual order: entered by hand, no bill-to', async () => {
    const shop = await open({ ship_to: { name: 'A B', address1: '5 Rue X', city: 'Montréal', province: 'QC', zip: 'H2X 1Y4', country: 'CA' }, bill_to: null })
    await within(shop).findByText('5 Rue X')
    expect(value(shop, 'Ship to')).toHaveTextContent(/5 Rue X.*Montréal QC H2X 1Y4.*From the Shopify shipping address/)
    expect(within(shop).queryByText(/PO box/)).toBeNull()
    cleanup()
    const manual = await open({ source_type: 'MANUAL', ship_to: { name: 'Jane', address1: '1 Main', city: 'Ottawa', province: 'ON', zip: 'K1A 0B1',
      country: 'CA', attention: 'Receiving', phone: '613-555-0100' }, bill_to: null })
    await within(manual).findByText('1 Main')
    expect(value(manual, 'Ship to')).toHaveTextContent(/Jane.*Attn: Receiving.*1 Main.*613-555-0100.*Entered by hand/)
    expect(value(manual, 'Bill to')).toHaveTextContent('—None for a manual order')
  })

  it('a reader without the customer permission has no Bill to (the server sends none), the Ship to still', async () => {
    const sheet = await open({ source_type: 'EDI_850', ship_to: { name: 'WALMART DC 6097', address1: '6800 Maritz Dr' }, bill_to: null },
      ['sales.read'])
    await within(sheet).findByText('6800 Maritz Dr')
    expect(value(sheet, 'Ship to')).toHaveTextContent('WALMART DC 6097')
    expect(within(sheet).queryByRole('region', { name: 'Bill to' })).toBeNull()
  })
})

describe('an imported order shipping to a PO box', () => {
  beforeEach(() => { Object.values(api).forEach((f) => f.mockReset()); api.list.mockResolvedValue({ items: [pending], total: 1 }) })
  it('is flagged next to its Ship to, without holding it', async () => {
    api.fetchOrder.mockResolvedValue({ ...detail, ...pending, ship_to: { name: 'A B', address1: 'C.P. 220', city: 'Gatineau', province: 'QC', zip: 'J8T 7H2' },
      ship_to_flags: ['PO box: the carrier may not deliver there'] })
    renderAs(['sales.read'])
    fireEvent.click(await screen.findByText('9303'))
    const sheet = await screen.findByRole('dialog', { name: 'SHOP-9303' })
    expect(await within(sheet).findByText('PO box: the carrier may not deliver there')).toBeInTheDocument()
  })
})

describe('Orders: the Order ref, the partner by name, and the PO prices', () => {
  beforeEach(() => { Object.values(api).forEach((f) => f.mockReset()); api.list.mockResolvedValue({ items: [pending], total: 1 }) })

  it('the list leads with the Order ref and names the partner; the detail has the internal number and priced lines', async () => {
    api.fetchOrder.mockResolvedValue({ ...detail, ...pending, currency: 'CAD', lines: [
      { ...detail.lines[0], id: 1, line_no: 1, item_code: 'CF0092', ordered_qty: '200', order_unit: 'CASE', unit_price: '179.94', problem: null },
      { ...detail.lines[0], id: 2, line_no: 2, item_code: 'CF0093', ordered_qty: '40', order_unit: 'CASE', unit_price: '150.00', problem: null }] })
    renderAs(['sales.read'])
    const row = (await screen.findByText('SHOP-9303')).closest('tr')!
    expect(row).toHaveTextContent('Shopify')
    expect(within(row).getByText('105')).toBeInTheDocument()  // the Internal no. beside the Order ref
    expect(row).not.toHaveTextContent('(SHOP)')  // the code is in the name's tooltip
    fireEvent.click(within(row).getByText('SHOP-9303'))
    const sheet = await screen.findByRole('dialog', { name: 'SHOP-9303' })
    const value = (term: string) => within(sheet).getByText(term, { selector: 'dt' }).nextElementSibling!
    await within(sheet).findByText('Order ref', { selector: 'dt' })  // Overview
    expect(value('Order ref')).toHaveTextContent('SHOP-9303')
    expect(value('Internal no.')).toHaveTextContent('105')
    expect(value('Partner')).toHaveTextContent('Shopify (SHOP)')  // the detail keeps both
    const lines = await linesOf(sheet)
    expect(lines).toHaveTextContent('179.94')
    expect(lines).toHaveTextContent('35,988.00')   // 200 × 179.94
    expect(lines).toHaveTextContent('Total')
    expect(lines).toHaveTextContent('41,988.00')   // + 40 × 150
  })

  it('one lifecycle row per line: shipped, delivered, invoiced and its state; ▸ shows the pallets and lots', async () => {
    const packed = { shipment_id: 7, document_id: 40, sscc: '00077777770077782891', lot: 'LOT-A', expiry: '2028-05-19', qty_shipped_ea: 1100,
      tracking: '1Z-TRACK', ship_date: '2026-11-02', applied: true, shadow: false }
    api.fetchOrder.mockResolvedValue({ ...detail, ...pending, currency: 'CAD', lines: [
      { ...detail.lines[0], id: 1, line_no: 1, item_code: 'CF0092', ordered_qty: '200', order_unit: 'CASE', unit_price: '179.94', problem: null,
        qty_ea: 1200, shipped_ea: 1200, delivered_qty: 1200, invoiced_qty: 200, invoice_unit: 'CA', invoice_price: '175.00',
        invoice_amount: '35000.00', state: 'Invoiced', packing: [packed, { ...packed, sscc: '00077777770077782907', lot: 'LOT-B', qty_shipped_ea: 100, shadow: true, applied: false }] },
      { ...detail.lines[0], id: 2, line_no: 2, item_code: 'CF0093', ordered_qty: '40', order_unit: 'CASE', unit_price: '150.00', problem: null,
        qty_ea: 480, shipped_ea: 400, delivered_qty: null, state: 'Short shipped', packing: [] }] })
    renderAs(['sales.read'])
    fireEvent.click(await screen.findByText('SHOP-9303'))
    const sheet = await screen.findByRole('dialog', { name: 'SHOP-9303' })
    const lines = await linesOf(sheet)
    const first = within(lines).getByText('CF0092').closest('tr')!
    expect(first).toHaveTextContent('Invoiced')
    expect(first).toHaveTextContent('200 CA')
    expect(first).toHaveTextContent('35,000.00')
    expect(within(lines).getByText('CF0093').closest('tr')).toHaveTextContent('Short shipped')
    // less-used columns start hidden; the eye shows them
    expect(within(lines).queryByText('Discount')).toBeNull()
    expect(first).toHaveTextContent('175.00 CAD /CA')  // invoiced: the invoice's price per its unit
    // footer: EA, shipped, delivered and invoiced totals
    const foot = lines.querySelector('tfoot')!
    expect(foot).toHaveTextContent('1680')
    expect(foot).toHaveTextContent('1600')
    expect(foot).toHaveTextContent('35,000.00')
    // a line with nothing packed has no ▸
    expect(within(lines).getAllByRole('button', { name: 'Show details' })).toHaveLength(1)
    fireEvent.click(within(first).getByRole('button', { name: 'Show details' }))
    const packing = await within(sheet).findByRole('table', { name: 'Packed for this line' })
    expect(within(packing).getByText('LOT-A').closest('tr')).toHaveTextContent('00077777770077782891')
    expect(within(packing).getByText('LOT-A').closest('tr')).toHaveTextContent('1Z-TRACK')
    expect(within(packing).getByText('LOT-B').closest('tr')).not.toHaveTextContent(/shadow/i)
    expect(packing.querySelector('tfoot')).toHaveTextContent('1200')
  })

  it('the list has the Total column and a footer summed by the server per currency; group headers have theirs', async () => {
    api.list.mockResolvedValue({ items: [{ ...pending, total_amount: '35988.00' }], total: 3,
      totals: [{ currency: 'CAD', count: 2, sums: { total_amount: '36088.00' } }, { currency: 'USD', count: 1, sums: { total_amount: '120.00' } }] })
    renderAs(['sales.read'])
    const row = (await screen.findByText('SHOP-9303')).closest('tr')!
    expect(row).toHaveTextContent('35,988.00 CAD')
    const foot = row.closest('table')!.querySelector('tfoot')!
    expect(foot).toHaveTextContent('Total · 3 rows')
    expect(within(foot).getByText('36,088.00 CAD')).toBeInTheDocument()
    expect(within(foot).getByText('120.00 USD')).toBeInTheDocument()  // never added to CAD
  })

  it('a Shopify order: payments & refunds — summary, channel, tags, transactions, a refund with its lines; list Net and Refunded', async () => {
    api.list.mockResolvedValue({ items: [{ ...pending, total_amount: '113.00', total_refunded: '37.00', net_amount: '76.00',
      shopify_financial_status: 'partially_refunded' }], total: 1 })
    api.fetchOrder.mockResolvedValue({ ...detail, ...pending, currency: 'CAD', source_name: 'web', tags: 'wholesale, vip',
      payment_gateways: ['shopify_payments'], discount_codes: [{ code: 'WELCOME5', type: 'fixed_amount', amount: '5.00' }],
      tax_lines: [{ title: 'HST', rate: 0.13, amount: '13.00' }], subtotal: '100.00', discount: '5.00', shipping: '7.75', tax: '13.00',
      original_total: '113.00', total_refunded: '37.00', net_amount: '76.00', shopify_financial_status: 'partially_refunded',
      payments: [
        { id: 1, shopify_id: 7001, parent_id: null, refund_id: null, kind: 'sale', gateway: 'shopify_payments', status: 'success', amount: '113.00',
          currency: 'CAD', processed_at: '2026-10-29T12:01:00Z', authorization: 'ch_1', payment_id: 'c1.1', error_code: null, test: false },
        { id: 2, shopify_id: 7002, parent_id: 7001, refund_id: 5, kind: 'refund', gateway: 'shopify_payments', status: 'success', amount: '37.00',
          currency: 'CAD', processed_at: '2026-10-30T13:00:00Z', authorization: null, payment_id: null, error_code: null, test: false }],
      refunds: [{ id: 5, shopify_id: 901, refunded_at: '2026-10-30T13:00:00Z', processed_at: null, note: 'damaged in transit', restock: false,
        lines_amount: '28.25', shipping_amount: '8.75', adjustments_amount: '0.00', amount: '37.00',
        lines: [{ line_item_id: 11, order_line_id: 1, sku: 'CF0092-SKU', title: 'Formula', quantity: 1, subtotal: '25.00', total_tax: '3.25', restock_type: 'no_restock' }],
        adjustments: [{ kind: 'shipping_refund', reason: 'Shipping refund', amount: '-7.75', tax_amount: '-1.00' }] }] })
    renderAs(['sales.read'])
    const row = (await screen.findByText('SHOP-9303')).closest('tr')!
    expect(row).toHaveTextContent('37.00 CAD')
    expect(row).toHaveTextContent('76.00 CAD')
    expect(row).toHaveTextContent('Partially refunded')
    fireEvent.click(within(row).getByText('SHOP-9303'))
    const sheet = await screen.findByRole('dialog', { name: 'SHOP-9303' })
    await openTab(sheet, 'Payments')
    const money = await within(sheet).findByRole('region', { name: 'Payments and refunds' })
    const value = (term: string) => within(money).getByText(term, { selector: 'dt' }).nextElementSibling!
    expect(value('Sales channel')).toHaveTextContent('web')
    expect(value('Tags')).toHaveTextContent('wholesale')
    expect(value('Tags')).toHaveTextContent('vip')
    expect(value('Discount codes')).toHaveTextContent('WELCOME5 (5.00 CAD)')
    expect(value('Tax')).toHaveTextContent('HST 13%: 13.00 CAD')
    expect(value('Net')).toHaveTextContent('76.00 CAD')
    const pays = within(money).getByRole('table', { name: 'Payments' })
    expect(within(pays).getByText('ch_1').closest('tr')).toHaveTextContent('113.00 CAD')
    expect(within(pays).getAllByRole('row')[2]).toHaveTextContent('-37.00 CAD')
    const refunds = within(money).getByRole('table', { name: 'Refunds' })
    expect(within(refunds).getByText('damaged in transit').closest('tr')).toHaveTextContent('8.75 CAD')
    fireEvent.click(within(refunds).getByRole('button', { name: 'Show details' }))
    expect(within(refunds).getByRole('list', { name: 'Refunded lines' })).toHaveTextContent('1 × CF0092-SKU — 25.00 CAD + 3.25 CAD tax · no restock')
    expect(within(refunds).getByRole('list', { name: 'Refund adjustments' })).toHaveTextContent('shipping refund (Shipping refund): -7.75 CAD')
  })

  it('a retailer order has no Payments & refunds section', async () => {
    api.fetchOrder.mockResolvedValue({ ...detail, ...pending, source_type: 'EDI_850' })
    renderAs(['sales.read'])
    fireEvent.click(await screen.findByText('SHOP-9303'))
    const sheet = await screen.findByRole('dialog', { name: 'SHOP-9303' })
    await within(sheet).findByRole('tab', { name: /^Lines/ })
    expect(within(sheet).queryByRole('tab', { name: /^Payments/ })).toBeNull()  // a Shopify order's tab only
    expect(within(sheet).queryByRole('region', { name: 'Payments and refunds' })).toBeNull()
  })
})

describe('Orders: Status, Detail and the Shopify column', () => {
  beforeEach(() => { Object.values(api).forEach((f) => f.mockReset()) })

  it('shows On Hold with its reason, only the Shopify facts that have a value, and a dash for any other order', async () => {
    const retail = { ...pending, id: 6, source_type: 'EDI_850' as const, source_reference: 'LCL-1', shopify_financial_status: null }
    const archived = { ...pending, id: 7, source_reference: 'SHP-7', shopify_financial_status: 'partially_refunded', shopify_fulfillment_status: 'fulfilled',
      archived_in_shopify_at: '2026-10-29T12:00:00Z', source_cancelled_at: null }
    api.list.mockResolvedValue({ items: [order, archived, retail], total: 3 })
    renderAs(['sales.read'])
    expect((await screen.findByText('SHOP-9302')).closest('tr')).toHaveTextContent('On Hold: Needs Review')
    const row = screen.getByText('SHP-7').closest('tr')!
    for (const t of ['Partially refunded', 'Fulfilled', 'Archived']) expect(within(row).getByText(t)).toBeInTheDocument()
    expect(within(row).queryByText('Cancelled')).toBeNull()
    expect(within(screen.getByText('LCL-1').closest('tr')!).getByText('—')).toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: /Payment status/ })).toBeNull()
  })
})

describe('Orders: backordered quantities and the invoice price before the invoice', () => {
  beforeEach(() => { Object.values(api).forEach((f) => f.mockReset()) })
  // invoiced here (an order whose invoice is Not Required has no invoice price)
  const shipped = { ...pending, fulfillment_status: 'Shipped', order_state: 'Active' as const, backordered_ea: 80, short_shipped: true,
    order_status: 'Shipped', order_status_label: 'Shipped', status_detail: null, status_detail_at: null, status_detail_kind: null,
    invoice_status: 'Waiting for Delivery Confirmation' }
  const line = { ...detail.lines[0], id: 2, line_no: 2, item_code: 'CF0093', ordered_qty: '40', order_unit: 'CASE', unit_price: '150.00',
    problem: null, qty_ea: 480, shipped_ea: 400, backordered_ea: 80, state: 'Short shipped', invoice_price: '150.00', packing: [] }

  it('a partial 945: the order is marked Short shipped; the lines show Returned EA (none yet), no Not shipped', async () => {
    api.list.mockResolvedValue({ items: [shipped], total: 1 })
    api.fetchOrder.mockResolvedValue({ ...detail, ...shipped, currency: 'CAD', has_invoice: false, lines: [line] })
    renderAs(['sales.read'])
    const row = (await screen.findByText('SHOP-9303')).closest('tr')!
    expect(row).toHaveTextContent('Short shipped')
    expect(row).toHaveTextContent('Shipped')
    expect(row).not.toHaveTextContent('shipments')  // one 945: no mark
    expect(row).not.toHaveTextContent('Over shipped')
    expect(row).not.toHaveTextContent('Confirm delivery')
    fireEvent.click(within(row).getByText('SHOP-9303'))
    const sheet = await screen.findByRole('dialog', { name: 'SHOP-9303' })
    const lines = await linesOf(sheet)
    expect(within(lines).getByText('Returned EA')).toBeInTheDocument()
    expect(within(lines).queryByText('Not shipped EA')).toBeNull()  // user 2026-11-12: EA and Shipped say it
    expect(within(lines).getByText('CF0093').closest('tr')).toHaveTextContent('150.00 CAD /CASE')  // the PO price, per order unit
  })

  it('two 945s that count and more than the 940 carried: their marks beside Short shipped', async () => {
    api.list.mockResolvedValue({ items: [{ ...shipped, applied_945s: 2, over_shipped_ea: 3 }, { ...shipped, id: 6, source_reference: 'SHOP-9304', applied_945s: 1, over_shipped_ea: 0 }], total: 2 })
    renderAs(['sales.read'])
    const row = (await screen.findByText('SHOP-9303')).closest('tr')!
    expect(row).toHaveTextContent('Short shipped')
    expect(row).toHaveTextContent('2 shipments')
    expect(row).toHaveTextContent('Over shipped 3 EA')
    expect(screen.getByText('SHOP-9304').closest('tr')!).not.toHaveTextContent(/shipments|Over shipped/)
  })

  it('the invoice price is edited before the invoice: a price other than the PO needs a reason; it is saved per line', async () => {
    api.list.mockResolvedValue({ items: [shipped], total: 1 })
    api.fetchOrder.mockResolvedValue({ ...detail, ...shipped, currency: 'CAD', has_invoice: false, lines: [line] })
    api.prices.mockResolvedValue({ ...detail, ...shipped, currency: 'CAD', has_invoice: false,
      lines: [{ ...line, invoice_unit_price: '145', invoice_price: '145' }] })
    renderAs(['sales.read', 'sales.invoice.manage'])
    fireEvent.click(await screen.findByText('SHOP-9303'))
    const sheet = await screen.findByRole('dialog', { name: 'SHOP-9303' })
    await chooseMoreAction(/^Edit invoice prices/, sheet)
    const price = await within(sheet).findByRole('textbox', { name: 'Invoice price line 1' })  // a Shopify line by its position (line_no 2 is its only line)
    expect(price).toHaveValue('150')
    fireEvent.change(price, { target: { value: '145' } })
    expect(within(sheet).getByText(/vs PO/)).toBeInTheDocument()
    expect(within(sheet).getByText('An invoice price differs from the PO: give the reason.')).toBeInTheDocument()
    expect(within(sheet).getByRole('button', { name: 'Save prices' })).toBeDisabled()
    fireEvent.change(within(sheet).getByLabelText(/Reason for a price different from the PO/), { target: { value: 'agreed promo' } })
    fireEvent.click(within(sheet).getByRole('button', { name: 'Save prices' }))
    await waitFor(() => expect(api.prices).toHaveBeenCalledWith(5, detail.version, { reason: 'agreed promo', lines: [{ id: 2, invoice_unit_price: '145' }] }))
    const lines = await linesOf(sheet)
    expect(within(lines).getByText('CF0093').closest('tr')).toHaveTextContent('145.00 CAD /CASE')
  })

  it('an 850 in Review without a date or a price: both are filled in on the order, with where they come from', async () => {
    const po = { ...order, source_type: 'EDI_850' as const, invoice_status: 'Pending', requested_delivery_date: null, source_reference: 'FCL-1' }
    const unpricedLine = { ...line, id: 3, line_no: 1, unit_price: null, invoice_price: null }
    api.list.mockResolvedValue({ items: [po], total: 1 })
    api.fetchOrder.mockResolvedValue({ ...detail, ...po, lines: [unpricedLine, { ...line, id: 4, line_no: 2, unit_price: '9.50' }] })
    api.details.mockResolvedValue({ ...detail, ...po, fulfillment_status: 'Pending', lines: [{ ...unpricedLine, unit_price: '185.94' }] })
    renderAs(['sales.read', 'sales.order.operate'])
    fireEvent.click(await screen.findByText('FCL-1'))
    const sheet = await screen.findByRole('dialog', { name: 'FCL-1' })
    fireEvent.click(await within(sheet).findByRole('button', { name: 'Fill in PO details' }))
    const price = await within(sheet).findByRole('textbox', { name: 'Unit price line 1' })
    expect(within(sheet).queryByRole('textbox', { name: 'Unit price line 2' })).toBeNull()  // the PO priced it
    fireEvent.change(price, { target: { value: '185.94' } })
    fireEvent.change(within(sheet).getByLabelText(/Where it comes from/), { target: { value: 'the X12 file' } })
    fireEvent.click(within(sheet).getByRole('button', { name: 'Save and re-check' }))
    await waitFor(() => expect(api.details).toHaveBeenCalledWith(4, detail.version,
      { reason: 'the X12 file', requested_delivery_date: null, lines: [{ id: 3, unit_price: '185.94' }] }))
  })

  it('Reopen order shows on a cancelled retailer PO, not on a cancelled Shopify order', async () => {
    for (const [source_type, shown] of [['EDI_850', true], ['SHOPIFY', false]] as const) {
      const po = { ...pending, source_type, fulfillment_status: 'Cancelled', order_status: 'Cancelled' as const }
      api.list.mockResolvedValue({ items: [po], total: 1 })
      api.fetchOrder.mockResolvedValue({ ...detail, ...po, lines: [line] })
      const page = renderAs(['sales.read', 'sales.order.operate'])
      fireEvent.click(await screen.findByText('SHOP-9303'))
      const sheet = await screen.findByRole('dialog', { name: 'SHOP-9303' })
      await linesOf(sheet)
      expect(!!within(sheet).queryByRole('button', { name: /^Reopen order/ })).toBe(shown)
      page.unmount()
    }
  })

  it('once its 940 has gone an 850 has no PO details to fill in', async () => {
    const po = { ...pending, source_type: 'EDI_850' as const, fulfillment_status: '940 Accepted', requested_delivery_date: null }
    api.list.mockResolvedValue({ items: [po], total: 1 })
    api.fetchOrder.mockResolvedValue({ ...detail, ...po, lines: [line] })
    renderAs(['sales.read', 'sales.order.operate'])
    fireEvent.click(await screen.findByText('SHOP-9303'))
    const sheet = await screen.findByRole('dialog', { name: 'SHOP-9303' })
    await linesOf(sheet)
    expect(within(sheet).queryByRole('button', { name: 'Fill in PO details' })).toBeNull()
    await expectNoMoreAction(/^Fill in PO details/, sheet)
  })

  it('once the invoice is drafted the prices are changed on the invoice: no edit on the order', async () => {
    api.list.mockResolvedValue({ items: [shipped], total: 1 })
    api.fetchOrder.mockResolvedValue({ ...detail, ...shipped, currency: 'CAD', has_invoice: true, lines: [line] })
    renderAs(['sales.read', 'sales.invoice.manage'])
    fireEvent.click(await screen.findByText('SHOP-9303'))
    const sheet = await screen.findByRole('dialog', { name: 'SHOP-9303' })
    await linesOf(sheet)
    await expectNoMoreAction(/^Edit invoice prices/, sheet)
    expect(within(sheet).getByText(/change its prices on the invoice/)).toBeInTheDocument()
  })

  it('without sales.invoice.manage there is no price edit', async () => {
    api.list.mockResolvedValue({ items: [shipped], total: 1 })
    api.fetchOrder.mockResolvedValue({ ...detail, ...shipped, currency: 'CAD', has_invoice: false, lines: [line] })
    renderAs(['sales.read'])
    fireEvent.click(await screen.findByText('SHOP-9303'))
    const sheet = await screen.findByRole('dialog', { name: 'SHOP-9303' })
    await linesOf(sheet)
    await expectNoMoreAction(/^Edit invoice prices/, sheet)
  })
})

describe('the order sheet: facts, actions and tabs', () => {
  beforeEach(() => { Object.values(api).forEach((f) => f.mockReset()) })
  const shipped = { ...pending, fulfillment_status: 'Shipped', order_state: 'Active' as const, backordered_ea: 80 }
  const line = { ...detail.lines[0], id: 2, line_no: 2, item_code: 'CF0093', ordered_qty: '40', order_unit: 'CASE', unit_price: '150.00',
    problem: null, qty_ea: 480, shipped_ea: 400, backordered_ea: 80, state: 'Short shipped', invoice_price: '150.00', packing: [
      { shipment_id: 7, document_id: 40, sscc: '00077777770077782891', lot: 'LOT-A', expiry: '2028-05-19', qty_shipped_ea: 400,
        tracking: '1Z-TRACK', ship_date: '2026-11-02', applied: true, shadow: false }] }
  const shipment = { id: 7, document_id: 40, order_key_received: '105', ship_date: '2026-11-02', ship_date_source: 'G62', carrier: 'PRLA',
    mode: 'U', tracking: ['1Z-TRACK'], bol: null, our_reference: 'SHOP-9303', applied: true, shadow: false, checks: [],
    shopify_status: 'Done', shopify_error: null, rows: [] }
  const timeline = [{ at: '2026-11-02T15:00:00Z', user_name: 'System', entity: 'sales_orders', action: 'update',
    before: { fulfillment_status: '940 Sent' }, after: { fulfillment_status: 'Shipped' }, reason: '945 945-1.edi (short)' }]

  it('a Shopify order: facts in tiles, Payments shown, Invoice hidden; a short line dots Lines; tracking and lots are copyable chips', async () => {
    api.list.mockResolvedValue({ items: [shipped], total: 1 })
    api.fetchOrder.mockResolvedValue({ ...detail, ...shipped, currency: 'CAD', has_invoice: false, total_amount: '6000.00',
      net_amount: '5963.00', total_refunded: '37.00', lines: [line], shipments: [shipment], timeline, payments: [], refunds: [] })
    renderAs(['sales.read', 'sales.invoice.manage'])
    fireEvent.click(await screen.findByText('SHOP-9303'))
    const sheet = await screen.findByRole('dialog', { name: 'SHOP-9303' })
    expect(within(sheet).getByText('Internal no. 105 · Shopify · PO 9303')).toBeInTheDocument()  // the subtitle: the name said once
    expect(within(sheet).getByText(/^Detail: Sends /)).toBeInTheDocument()  // the line under the Status
    const facts = await within(sheet).findByLabelText('Key facts')
    expect(facts).toHaveTextContent('Total6,000.00 CAD1 line')
    expect(facts).toHaveTextContent('Net5,963.00 CAD37.00 CAD refunded')
    expect(facts).toHaveTextContent('Ordered EA480')
    expect(facts).toHaveTextContent('of 480 ordered')
    expect(facts).not.toHaveTextContent('Not shipped')
    expect(within(sheet).getByRole('tab', { name: /^Payments/ })).toBeInTheDocument()
    expect(within(sheet).queryByRole('tab', { name: /^Invoice/ })).toBeNull()  // Not Required, none built
    await expectNoMoreAction(/^Edit invoice prices/, sheet)  // never invoiced here
    expect(within(within(sheet).getByRole('tab', { name: /^Lines/ })).getByRole('img', { name: 'needs attention' })).toBeInTheDocument()
    await openTab(sheet, 'Shipments & lots')
    expect(within(sheet).getAllByRole('button', { name: 'Copy 1Z-TRACK' }).length).toBeGreaterThan(0)
    const card = within(sheet).getByRole('group', { name: 'Shipment 7' })
    expect(card).toHaveTextContent('Ship dateNov 2, 2026')  // label: value; the X12 source in a tooltip, not the text
    expect(card).not.toHaveTextContent('G62')
    expect(card).toHaveTextContent('CarrierPRLA · Parcel')
    const lots = within(sheet).getByRole('table', { name: 'Pallets and lots' })
    expect(within(lots).getByRole('button', { name: 'Copy LOT-A' })).toBeInTheDocument()
    await openTab(sheet, 'Activity')
    const activity = within(sheet).getByRole('list', { name: 'Activity' })
    expect(activity).toHaveTextContent('945 945-1.edi (short)')
    expect(activity).toHaveTextContent('fulfillment status: 940 Sent → Shipped')
  })

  it('a retailer order: no Payments; Invoice and Documents tabs; a document downloads; no 945 yet is said in its tab', async () => {
    const files = await import('@/features/common/files/recordFiles')
    const download = vi.spyOn(files, 'downloadRecordFile').mockResolvedValue(undefined)
    vi.spyOn(files, 'listAttachments').mockResolvedValue([])
    api.list.mockResolvedValue({ items: [{ ...pending, source_type: 'EDI_850' as const, invoice_status: 'Pending' }], total: 1 })
    api.fetchOrder.mockResolvedValue({ ...detail, ...pending, source_type: 'EDI_850', invoice_status: 'Pending', has_invoice: false,
      documents: [{ id: 9, kind: '850_JSON', direction: 'IN', remote_name: 'PO-1.json', created_at: order.created_at,
        file_status: null, ack_status: null, st02: null, sent_at: null, error: null, ack_detail: null }] })
    renderAs(['sales.read'])
    fireEvent.click(await screen.findByText('SHOP-9303'))
    const sheet = await screen.findByRole('dialog', { name: 'SHOP-9303' })
    await within(sheet).findByRole('tab', { name: /^Invoice/ })
    expect(within(sheet).queryByRole('tab', { name: /^Payments/ })).toBeNull()
    await openTab(sheet, 'Shipments & lots')
    expect(within(sheet).getByText('No 945 yet: the warehouse has not reported a shipment.')).toBeInTheDocument()
    await openTab(sheet, 'Documents')
    fireEvent.click(within(sheet).getByRole('button', { name: 'Download PO-1.json' }))
    expect(download).toHaveBeenCalledWith(expect.objectContaining({ id: 9, remote_name: 'PO-1.json' }))
    expect(await within(sheet).findByText('No file attached.')).toBeInTheDocument()
    await openTab(sheet, 'Invoice')
    expect(within(sheet).getByText('Not built yet (built at delivery confirmation)')).toBeInTheDocument()
    download.mockRestore()
  })

  it('a retailer order sent wrong is amended and sent again, with why', async () => {
    const sent = { ...detail, ...pending, source_type: 'EDI_850' as const, fulfillment_status: '940 Accepted', invoice_status: 'Pending',
      has_invoice: false, lines: [{ ...detail.lines[0], item_code: 'CF0092', ordered_qty: '10', order_unit: 'CASE', problem: null }] }
    api.list.mockResolvedValue({ items: [{ ...pending, source_type: 'EDI_850' as const, fulfillment_status: '940 Accepted' }], total: 1 })
    api.fetchOrder.mockResolvedValue(sent)
    api.amend.mockResolvedValue({ order: sent, sent: true, document_id: 77 })
    renderAs(['sales.read', 'sales.order.operate'])
    fireEvent.click(await screen.findByText('SHOP-9303'))
    const sheet = await screen.findByRole('dialog', { name: 'SHOP-9303' })
    await chooseMoreAction(/^Amend and send again…/, sheet)
    fireEvent.change(await within(sheet).findByRole('textbox', { name: /Quantity line/ }), { target: { value: '12' } })
    fireEvent.change(within(sheet).getByRole('textbox', { name: /What was wrong/ }), { target: { value: '12 cases, not 10' } })
    fireEvent.click(within(sheet).getByRole('button', { name: 'Amend and send again' }))
    await waitFor(() => expect(api.amend).toHaveBeenCalledWith(5, detail.version, { reason: '12 cases, not 10', lines: [{ id: 1, item_code: 'CF0092', ordered_qty: '12' }] }))
    await waitFor(() => expect(within(sheet).queryByRole('button', { name: 'Amend and send again' })).toBeNull())  // the form closes
    expect(sheet).not.toHaveTextContent('failed its checks')
    // the 940 that went stays (its new one failed): the form stays with what was typed, says why, and goes once corrected
    const said = 'the new 940 failed its checks, so nothing was changed and the 940 that went stays: line 1: CF0092 has no gross weight'
    api.amend.mockReset()
    api.amend.mockRejectedValueOnce(Object.assign(new Error('422'), { body: { error: { code: 'file.failed_checks', message: said, details: { problems: [] } } } }))
    api.amend.mockResolvedValueOnce({ order: sent, sent: true, document_id: 79 })
    await chooseMoreAction(/^Amend and send again…/, sheet)
    fireEvent.change(await within(sheet).findByRole('textbox', { name: /Quantity line/ }), { target: { value: '13' } })
    fireEvent.change(within(sheet).getByRole('textbox', { name: /What was wrong/ }), { target: { value: 'thirteen' } })
    const reads = api.fetchOrder.mock.calls.length
    fireEvent.click(within(sheet).getByRole('button', { name: 'Amend and send again' }))
    expect(await within(sheet).findByText(said)).toBeInTheDocument()
    expect(within(sheet).getByRole('textbox', { name: /Quantity line/ })).toHaveValue('13')
    expect(within(sheet).getByRole('textbox', { name: /What was wrong/ })).toHaveValue('thirteen')
    expect(within(sheet).queryByText('Someone else saved this record meanwhile')).toBeNull()
    expect(api.fetchOrder.mock.calls.length).toBe(reads)  // nothing moved: nothing is read again
    fireEvent.change(within(sheet).getByRole('textbox', { name: /Quantity line/ }), { target: { value: '14' } })
    fireEvent.click(within(sheet).getByRole('button', { name: 'Amend and send again' }))
    await waitFor(() => expect(api.amend.mock.calls.map((c) => [c[1], c[2].lines[0].ordered_qty])).toEqual([[detail.version, '13'], [detail.version, '14']]))
    await waitFor(() => expect(within(sheet).queryByRole('button', { name: 'Amend and send again' })).toBeNull())
    // nothing live to keep (a rejected one): saved, and said as an error
    api.amend.mockResolvedValue({ order: sent, sent: false, document_id: 78, problem: 'the 940 failed its checks and was not sent: ship_to.zip is empty' })
    await chooseMoreAction(/^Amend and send again…/, sheet)
    fireEvent.change(await within(sheet).findByRole('textbox', { name: /What was wrong/ }), { target: { value: 'again' } })
    fireEvent.click(within(sheet).getByRole('button', { name: 'Amend and send again' }))
    await waitFor(() => expect(noticeIn(sheet)).toHaveTextContent('The 940 failed its checks and was not sent: ship_to.zip is empty'))
  })

})
