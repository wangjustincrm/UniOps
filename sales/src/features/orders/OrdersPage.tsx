import {
  ListPage, MoneyCell, columnsOf, startHidden, withHelp, type ColumnDef, type HelpId, type ListCreate, type ListScope, type QuerySpec, type RecordTab, Text,
} from '@/platform-ui'
import { OrderSheet } from './OrderDetailView'
import { OrderStatusBadge, ShopifyCell, StatusDetail } from './cells/OrderStatusCells'
import { SHOPIFY_MARKS, STATUS_MARKS } from './model/orderStatus'
import { ReturnAfterShipment } from '@/features/invoices/ReturnAfterShipment'
import { SubmitDraft } from './actions/DraftActions'
import { CREATE } from './model/draftRules'
import { ManualOrderForm } from './manual/ManualOrderForm'
import { ManualOrderSettingsButton } from './manual/ManualOrderSettingsButton'
import { PaymentBadge } from './actions/OrderPayment'
import { ORDER_ACTIONS, orderName } from './orderActions'
import { Recheck } from './actions/Recheck'
import { ordersClient, type OrderRead } from './ordersApi'
import { PartnerCell } from '@/features/common/PartnerCell'
import { EMPTY_TEXT } from '@/features/help/pageHelp'

const col = columnsOf<OrderRead>()

const orderColumns: ColumnDef<OrderRead, unknown>[] = [
  { accessorKey: 'source_reference', header: 'Order ref', meta: { help: 'term:Order ref' }, cell: ({ row }) => <Text weight="medium">{row.original.source_reference ?? ''}</Text> },
  withHelp(col.text('order_number', 'Internal no.'), 'term:Internal no.'),
  { accessorKey: 'partner_name', header: 'Partner', cell: ({ row }) => <PartnerCell name={row.original.partner_name} code={row.original.partner_code} /> },
  withHelp(col.text('source_order_number', 'Customer PO / ref.'), 'term:Customer PO / reference'),
  col.date('order_date', 'Ordered'),
  { accessorKey: 'order_status', header: 'Status', meta: { card: 'badge', marks: STATUS_MARKS }, cell: ({ row }) => <OrderStatusBadge o={row.original} /> },
  { accessorKey: 'payment_status', header: 'Payment', meta: { help: 'term:Payment' }, cell: ({ row }) => <PaymentBadge o={row.original} /> },
  { id: 'status_detail', header: 'Detail', cell: ({ row }) => <StatusDetail o={row.original} /> },
  { id: 'shopify', header: 'Shopify', cell: ({ row }) => <ShopifyCell o={row.original} />,
    meta: { fields: ['shopify_financial_status', 'shopify_fulfillment_status', 'archived_in_shopify_at', 'source_cancelled_at'], marks: SHOPIFY_MARKS } },
  col.money('total_amount', 'Total', { currency: 'currency' }),
  { accessorKey: 'returned_ea', header: 'Returned EA', cell: ({ row }) => row.original.returned_ea
    ? <Text tone="warning" weight="medium">{row.original.returned_ea}</Text> : '' },
  { accessorKey: 'total_refunded', header: 'Refunded', cell: ({ row }) => Number(row.original.total_refunded ?? 0)
    ? <MoneyCell amount={row.original.total_refunded} currency={row.original.currency} /> : '' },
  col.money('net_amount', 'Net', { currency: 'currency' }),
  { accessorKey: 'review_reason', header: 'Review reason', cell: ({ row }) => (
    <Text tone="soft" size="xs" wrap="clamp2" className="max-w-md whitespace-pre-line">{row.original.review_reason ?? ''}</Text>
  ) },
  // A channel's own columns (user 2026-11-09): shown where a view names them (Open Shopify, Open retailers).
  startHidden(col.datetime('first_received_at', 'Received')),
  startHidden(col.status('shopify_financial_status', 'Shopify payment')),
  startHidden(col.date('delivery_due_date', 'Delivery due')),
  startHidden(col.date('cancel_date', 'Cancel by')),  // the PO's cancel date; do-not-deliver-after is in Delivery due
  startHidden(col.place('ship_to_place', 'Ship to', (o) => o.ship_to, { withName: (o) => o.source_type !== 'SHOPIFY' })),
  // Where it is filed (sales37, user 2026-12-01): who the customer is and where, as paths in the two trees.
  col.path('customer_group', 'Customer group'),
  col.path('place', 'Place'),
  // Manual orders by reason (user 2026-11-19): a manual order's reason, the order it repeats, its month and EA.
  startHidden(withHelp(col.text('manual_reason', 'Reason'), 'term:Reason')),
  startHidden(col.text('parent_reference', 'Reorder of')),
  startHidden(col.date('received_month', 'Month')),
  startHidden(col.number('ordered_ea', 'EA')),
]

/** A list of orders with the order's detail in a sheet; Review orders carry
 *  Re-check in the list and the detail (FR-OB-15). With `fixed` filters (a
 *  list inside another page) it has no views. */
const dueColumnIndex = orderColumns.findIndex((c) => 'accessorKey' in c && c.accessorKey === 'delivery_due_date')
const dueColumn = orderColumns[dueColumnIndex]
const dueOrderColumns = [...orderColumns.slice(0, 5), { ...dueColumn, meta: { ...dueColumn.meta, hidden: false } },
  ...orderColumns.slice(5).filter((_, i) => i + 5 !== dueColumnIndex)]

export function OrderList({ fixed, scope, title, emptyTitle, emptyText, help, detailActions, detailTabs, toolbar, create, showDue, actions }: {
  fixed?: QuerySpec['filters']
  /** A record's own Orders (an item's: "has a line with item X"): locked, enforced by the server. */
  scope?: ListScope
  title?: string; emptyTitle: string
  emptyText?: string
  help?: HelpId
  /** More buttons in the order sheet's action bar. */
  detailActions?: (o: OrderRead, close: () => void) => React.ReactNode
  /** Tabs before the order's own (e.g. Confirm delivery). */
  detailTabs?: (o: OrderRead, close: () => void) => RecordTab[]
  toolbar?: React.ReactNode | ((ctx: { rows: OrderRead[]; refresh: () => Promise<void> }) => React.ReactNode)
  create?: ListCreate<OrderRead>
  /** The Delivery due column (the delivery list). */
  showDue?: boolean
  /** Record actions in the row menu and on selected rows (Orders: Mark settled…). */
  actions?: typeof ORDER_ACTIONS
}) {
  return (
    <ListPage<OrderRead>
      resource={ordersClient}
      title={title}
      
      emptyTitle={emptyTitle}
      emptyText={emptyText}
      help={help}
      fixed={fixed}
      scope={scope}
      fit={scope ? 560 : undefined}
      columns={showDue ? dueOrderColumns : orderColumns}
      toolbar={toolbar ? (ctx) => (typeof toolbar === 'function' ? toolbar(ctx) : toolbar) : undefined}
      create={create}
      actions={actions}
      recordName={orderName}
      rowActions={(o) => (o.fulfillment_status === 'Review' ? <Recheck o={o} compact />
        : isDraft(o) ? <SubmitDraft o={o} /> : null)}
      detailSize="xl"
      renderDetail={(o, close) => (
        <OrderSheet o={o} close={close} extraActions={detailActions?.(o, close)} extraTabs={detailTabs?.(o, close)} />
      )}
    />
  )
}

const isDraft = (o: OrderRead) => o.source_type === 'MANUAL' && o.fulfillment_status === 'Draft'

/** Orders: every order from Shopify, retailer 850s and manual entry. Its
 *  system views include On hold (Needs Review is a hold reason) and Manual
 *  drafts (the old Manual orders page, 2026-11-02); New manual order opens the
 *  standard sheet. */
export default function OrdersPage() {
  return <OrderList title="Orders"  emptyTitle="No orders yet"
    emptyText={EMPTY_TEXT.orders} help="page:orders"
    create={{ label: 'New manual order', permission: CREATE, className: 'max-w-3xl',
      render: (done, cancel) => <ManualOrderForm onSaved={done} onCancel={cancel} /> }}
    toolbar={<ManualOrderSettingsButton />} actions={ORDER_ACTIONS}
    detailActions={(o) => <ReturnAfterShipment o={o} />} />
}
