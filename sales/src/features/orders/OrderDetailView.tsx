import { readMoved } from '@/features/common/moved'
import { useContext, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  Badge, ConfirmAction, RefLink, useRecordActionItems, type BarItem, Hint, RecordSheet, RecordSheetHostContext, formatDate, formatMoney, queryKeys, type RecordFact, type RecordTab, compareRecord, useFileViewer, useOpenRecord, useRefresh, useRecord, Stack, Cluster,
} from '@/platform-ui'
import { SOURCE_LABEL, downloadPacket, fetchOrder, poPdf, ordersClient, reorderOrder, type OrderRead } from './ordersApi'
import { useOrderHoldItems } from './actions/orderHoldItems'
import { PaymentBadge } from './actions/OrderPayment'
import { ORDER_ACTIONS, ORDER_ACTION_HOST } from './orderActions'
import { settledFacts } from './model/orderPaymentFacts'
import { DetailHelp, NextStep, OrderStatusBadge } from './cells/OrderStatusCells'
import { statusDetailText } from './model/orderStatus'
import { PaymentsAndRefunds } from './tabs/PaymentsAndRefunds'
import { InvoicePricesForm } from './tabs/InvoicePrices'
import { ReturnedForm } from './tabs/Returned'
import { AmendForm } from './actions/Amend'
import { PoDetailsForm } from './actions/PoDetails'
import { poDetailsFillable, poDetailsMissing } from './model/poDetails'
import { recheckItems } from './actions/recheckItems'
import { useDraftItems } from './actions/draftItems'
import { CREATE } from './model/draftRules'
import { useSend940Items } from './actions/Send940'
import { useFulfilInShopifyItems } from './actions/FulfilInShopify'
import { ActivityTab } from './tabs/ActivityTab'
import { FilingTab } from './tabs/FilingTab'
import { DocumentsTab } from './tabs/DocumentsTab'
import { InvoiceTab } from './tabs/InvoiceTab'
import { LinesTab } from './tabs/LinesTab'
import { OverviewTab } from './tabs/OverviewTab'
import { ShipmentsTab } from './tabs/ShipmentsTab'
import { releaseInvoice } from '@/features/invoices/invoicesApi'

const MANAGE_INVOICE = 'sales.invoice.manage'

export interface OrderSheetProps {
  o: OrderRead
  close: () => void
  /** More buttons, under the facts (e.g. Record a return). */
  extraActions?: ReactNode
  /** Tabs before the order's own (e.g. Confirm delivery). */
  extraTabs?: RecordTab[]
}

/** One order in the standard record view (FR-OB-53) — in its list's sheet or in its own tab (/orders/:id): the
 *  key numbers, the actions for its state in the action bar, and its sections as tabs — Overview, Lines,
 *  Shipments & lots, Documents, Invoice, Payments (Shopify) and Activity. */
export function OrderSheet({ o, close, extraActions, extraTabs = [] }: OrderSheetProps) {
  const qc = useQueryClient()
  const host = useContext(RecordSheetHostContext)
  // In its own tab there is no list: the view's tab is chosen here (an action opens its form in Lines).
  const [ownTab, setOwnTab] = useState<string | undefined>(undefined)
  const showTab = (id: string) => (host ? host.onTabChange?.(id) : setOwnTab(id))
  const { view, viewer } = useFileViewer()
  const q = useRecord(ordersClient, o.id, fetchOrder, { errors: 'inline' })
  const sheetRefresh = useRefresh(q, { queryKey: queryKeys.detail(ordersClient, o.id), compare: compareRecord, noChange: 'Up to date', auto: 'follow' })
  const [pricing, setPricing] = useState(false)
  const [returning, setReturning] = useState(false)
  const [amending, setAmending] = useState(false)
  const [filling, setFilling] = useState(false)
  const [releasing, setReleasing] = useState(false)
  const d = q.data
  const live = d ?? o  // the list's row until the detail arrives
  const open = d ? d.lines.filter((ln) => !ln.removed) : []
  const unmatched = open.some((ln) => !ln.item_code || (ln.problem && !ln.removed))
  const returned = live.returned_ea ?? null
  const orderedEa = open.reduce((n, ln) => n + (ln.qty_ea ?? 0), 0)
  const shippedOf = (ln: (typeof open)[number]) => ln.shipped_ea ?? ln.shipped_shadow_ea
  const shippedEa = open.some((ln) => shippedOf(ln) != null) ? open.reduce((n, ln) => n + (shippedOf(ln) ?? 0), 0) : null
  const shipmentTrouble = !!d?.shipments.some((s) => (s.checks?.length ?? 0) > 0 || s.rows.some((r) => r.needs_review)
    || s.shopify_status === 'Failed')
  // A 940 that failed or was refused (a source file's note — e.g. a shadow-run 945 kept, not applied — is not a problem).
  const docTrouble = !!d?.documents.some((x) => x.direction === 'OUT'
    && (['Rejected', 'Failed'].includes(x.file_status ?? '') || x.ack_status === 'Rejected' || !!x.error))
  // Only an order that is invoiced here (not a Shopify order: Not Required) has an invoice price.
  const priceable = !!d && !d.has_invoice && d.invoice_status !== 'Not Required' && d.fulfillment_status !== 'Cancelled' && open.length > 0
  // Returned: what shipped, until the invoice is queued or sent (then Record a return).
  const returnable = !!d && d.fulfillment_status !== 'Cancelled' && !['Queued', 'Sent'].includes(d.invoice_status)
    && open.some((ln) => ln.shipped_ea != null)
  // Amend and send again (user 2026-11-13): a retailer or manual order, until the warehouse ships it.
  const amendable = !!d && !d.historical && ['EDI_850', 'MANUAL'].includes(d.source_type)
    && ['Pending', '940 Sent', '940 Accepted', '940 Rejected', '940 Timeout', '940 Failed'].includes(d.fulfillment_status)
    && !d.shipments.some((s) => s.applied)

  const tabs: RecordTab[] = !d ? [] : [
    ...extraTabs,
    { id: 'overview', label: 'Overview', tone: d.review_reason ? 'warning' : undefined, render: () => <OverviewTab o={d} /> },
    { id: 'lines', label: 'Lines', count: open.length, tone: unmatched || (returned ?? 0) > 0 || live.short_shipped || (live.over_shipped_ea ?? 0) > 0 || (live.backordered_ea ?? 0) > 0 ? 'warning' : undefined, render: () => (
      filling && d ? (
        <PoDetailsForm o={d} onCancel={() => setFilling(false)} onSaved={async (next) => {
          qc.setQueryData(queryKeys.detail(ordersClient, o.id), next)
          setFilling(false)
          await readMoved(qc, o.id, { answered: true })
        }} />
      ) : amending ? (
        <AmendForm o={d} onCancel={() => setAmending(false)} onSaved={async () => {
          setAmending(false)
          await readMoved(qc, o.id)
        }} />
      ) : returning ? (
        <ReturnedForm o={d} onCancel={() => setReturning(false)} onSaved={async (next) => {
          qc.setQueryData(queryKeys.detail(ordersClient, o.id), next)
          setReturning(false)
          await readMoved(qc, o.id, { answered: true })
        }} />
      ) : pricing ? (
        <InvoicePricesForm o={d} onCancel={() => setPricing(false)} onSaved={async (next) => {
          qc.setQueryData(queryKeys.detail(ordersClient, o.id), next)
          setPricing(false)
          await readMoved(qc, o.id, { answered: true })
        }} />
      ) : (
        <LinesTab o={d} />
      )
    ) },
    { id: 'shipments', label: 'Shipments & lots', count: d.shipments.length, tone: shipmentTrouble ? 'warning' : undefined,
      empty: d.shipments.length === 0 && 'No 945 yet: the warehouse has not reported a shipment.',
      render: () => <ShipmentsTab o={d} /> },
    { id: 'documents', label: 'Documents', count: d.documents.length, tone: docTrouble ? 'danger' : undefined,
      render: () => <DocumentsTab o={d} /> },
    { id: 'invoice', label: 'Invoice', hidden: d.invoice_status === 'Not Required' && !d.has_invoice,
      tone: ['Blocked', 'Failed'].includes(d.invoice_status) ? 'warning' : undefined, render: () => <InvoiceTab o={d} /> },
    { id: 'payments', label: 'Payments', hidden: d.source_type !== 'SHOPIFY', count: (d.payments?.length ?? 0) || undefined,
      tone: Number(d.total_refunded ?? 0) > 0 ? 'warning' : undefined, render: () => <PaymentsAndRefunds o={d} /> },
    { id: 'filing', label: 'Filing', render: () => <FilingTab o={d} /> },
    { id: 'activity', label: 'Activity', count: d.timeline.length, empty: d.timeline.length === 0 && 'Nothing recorded yet',
      render: () => <ActivityTab o={d} /> },
  ]

  const openRecord = useOpenRecord()
  const facts: RecordFact[] = !d ? [] : [
    { label: 'Total', value: formatMoney(d.total_amount ?? d.total, d.currency), hint: `${open.length} ${open.length === 1 ? 'line' : 'lines'}` },
    ...(d.source_type === 'SHOPIFY' && d.net_amount != null ? [{
      label: 'Net', value: formatMoney(d.net_amount, d.currency), tone: Number(d.total_refunded ?? 0) > 0 ? 'warning' as const : 'neutral' as const,
      hint: Number(d.total_refunded ?? 0) > 0 ? `${formatMoney(d.total_refunded!, d.currency)} refunded` : 'nothing refunded' }] : []),
    { label: 'Ordered EA', value: orderedEa, help: 'term:EA' },
    { label: 'Shipped EA', value: shippedEa == null ? '—' : shippedEa, hint: shippedEa == null ? 'no 945 yet' : `of ${orderedEa} ordered` },
    ...(returned ? [{ label: 'Returned EA', value: returned, tone: 'warning' as const, hint: 'by the customer: not invoiced' }] : []),
    { label: 'Requested delivery', value: d.requested_delivery_date ? formatDate(d.requested_delivery_date) : '—' },
    ...(d.manual_reason ? [{ label: 'Reason', value: d.manual_reason, help: 'term:Reason' as const }] : []),
    ...(d.parent_reference ? [{ label: 'Reorder of', value: d.parent_reference }] : []),
    // The settlement that settled it (item 41): a link to its page, as every reference.
    ...settledFacts(d, d.auto_settlement_id != null
      ? <RefLink record={{ type: 'sales.gateway_settlement', key: d.auto_settlement_id }}>{d.auto_settlement_label}</RefLink> : null),
  ]

  // The action bar (actionBar.ts): every action of the order's state, declared once; the bar shows at most two.
  const hold = useOrderHoldItems(d)
  const send = useSend940Items(d)
  const draft = useDraftItems(d, close)
  const declared = useRecordActionItems(d, ORDER_ACTIONS, ORDER_ACTION_HOST)
  const shopify = useFulfilInShopifyItems(d)
  // An edit that opens its form in Lines.
  const edit = (item: Pick<BarItem, 'id' | 'label' | 'permission' | 'order' | 'primary'>, start: () => void): BarItem =>
    ({ ...item, refreshes: false, onSelect: () => { setFilling(false); start(); showTab('lines') } })
  const bar: BarItem[] = !d ? [] : [
    ...recheckItems(d, close), ...draft.items, ...send.items, ...shopify, ...hold.items, ...declared.items,
    ...(poDetailsFillable(d) && !filling ? [edit({ id: 'po-details', label: 'Fill in PO details', permission: 'sales.order.operate',
      order: 9, primary: poDetailsMissing(d) ? 7 : undefined },
      () => { setReturning(false); setPricing(false); setAmending(false); setFilling(true) })] : []),
    ...(amendable && !amending ? [edit({ id: 'amend', label: 'Amend and send again…', permission: 'sales.order.operate', order: 10 },
      () => { setReturning(false); setPricing(false); setAmending(true) })] : []),
    ...(returnable && !returning ? [edit({ id: 'edit-returned', label: 'Edit returned', permission: MANAGE_INVOICE, order: 12 },
      () => { setPricing(false); setReturning(true) })] : []),
    ...(priceable && !pricing ? [edit({ id: 'edit-prices', label: 'Edit invoice prices', permission: MANAGE_INVOICE, order: 14 },
      () => { setReturning(false); setPricing(true) })] : []),
    ...(d.invoice_status === 'Blocked' ? [{ id: 'release-invoice', label: 'Release invoice…', permission: MANAGE_INVOICE, primary: 15,
      opensDialog: true, refreshes: false, onSelect: () => setReleasing(true) }] : []),
  ]

  return (
    <>
      {viewer}
      <RecordSheet
        title={live.source_reference ?? `#${live.order_number}`}
        subtitle={[...new Set([`Internal no. ${live.order_number}`, live.partner_name ?? live.partner_code,
          SOURCE_LABEL[live.source_type] ?? live.source_type])].concat(live.source_order_number ? [`PO ${live.source_order_number}`] : []).join(' · ')}
        badges={<>
          <Stack as="span" gap={0.5}>
            <OrderStatusBadge o={live} />
            {statusDetailText(live) && <Cluster as="span" inline gap={0.5} align="center"><Hint>Detail: {statusDetailText(live)}</Hint><DetailHelp o={live} /></Cluster>}
            <NextStep o={live} />
          </Stack>
          <PaymentBadge o={live} />
          {live.historical && <Badge variant="neutral">Historical</Badge>}
        </>}
        size="xl" loading={q.isLoading} error={q.error}
        refresh={sheetRefresh} record={{ type: 'sales.order', key: o.id }} {...(host ? {} : { tab: ownTab, onTabChange: setOwnTab })}
        facts={facts} bar={bar} actions={extraActions} panel={draft.panel} tabs={tabs}
        more={[
          { label: 'Purchase order (PDF)', onSelect: () => view(poPdf(live)), opensDialog: true },
          { label: 'Audit packet: every file and PDF (zip)', onSelect: () => downloadPacket(live), failPrefix: 'Download failed' },
          // A gift, a replacement or a sample goes through Sales as its own order (user 2026-11-19): a Draft copy, no lines.
          { label: 'Reorder for this customer', permission: CREATE,
            done: 'Draft made: add the lines and a reason, then submit',
            onSelect: async () => { const n = await reorderOrder(live.id); openRecord('/orders', n.id) } },
        ]}
      />
      {hold.node}{send.node}{draft.node}{declared.dialog}
      {d && (
        <ConfirmAction open={releasing} onOpenChange={setReleasing} title={`Release the invoice of ${live.source_reference ?? live.order_number}?`}
          description="It goes back to Ready, to be sent." confirmLabel="Release" reason={{ label: 'Why it can go ahead' }}
          onConfirm={async (why) => {
            await releaseInvoice(d.id, d.version, why)
            await readMoved(qc, o.id)
          }} />
      )}
    </>
  )
}

