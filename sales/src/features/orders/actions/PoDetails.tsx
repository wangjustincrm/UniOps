import { z } from 'zod'
import { MasterDetailForm, readColumn, textColumn, versionOf, type EditableColumn, type FieldSpec } from '@/platform-ui'
import { fillPoDetails, type OrderDetail } from '../ordersApi'
import { unpriced } from '../model/poDetails'

const errorMessages: Record<string, string> = {
  'entity.stale': 'Someone else changed this order meanwhile. Nothing was saved: close this and open it again.',
  'order.po_price': "A line has the PO's price already: bill another one with Edit invoice prices.",
  'order.po_details': 'The 940 of this order has gone: its PO details are no longer changed here.',
  'auth.forbidden': 'You do not have permission to do this.',
}

type PriceLine = { id: number; line_no: number; item: string; item_code: string | null; ordered: string; price: string }

const columns: EditableColumn<PriceLine>[] = [
  readColumn<PriceLine>('item_code', 'Item', (l) => l.item),
  readColumn<PriceLine>('ordered', 'Ordered', (l) => l.ordered),
  textColumn<PriceLine>('price', 'Unit price (PO)', { label: (l) => `Unit price line ${l.line_no}`, get: (l) => l.price, set: (v) => ({ price: v }) }),
]
const problem = (l: PriceLine) =>
  l.price.trim() !== '' && (Number.isNaN(Number(l.price)) || Number(l.price) < 0) ? 'a price of 0 or more, per ordered unit' : null

const schema = z.object({
  requested_delivery_date: z.string().nullable().optional(),
  reason: z.string().trim().min(3, 'Say where it comes from').max(500),
})
const fields: FieldSpec[] = [
  { name: 'requested_delivery_date', label: 'Requested delivery', type: 'date' },
  { name: 'reason', label: 'Where it comes from', type: 'textarea', required: true,
    hint: "For example the retailer's email or its portal. Kept in the order history." },
]

/** What the retailer's 850 left out (user 2026-12-10): the delivery date, and the price of each line without one. A price
 *  the PO gave is not changed here (Edit invoice prices). Saving re-checks the order. */
export function PoDetailsForm({ o, onSaved, onCancel }: { o: OrderDetail; onSaved: (d: OrderDetail) => void; onCancel: () => void }) {
  return (
    <MasterDetailForm<PriceLine>
      schema={schema} fields={fields} defaultValues={{ requested_delivery_date: o.requested_delivery_date ?? '', reason: '' }}
      lines={{ label: 'Lines without a price', columns, rowKey: (l) => l.id, problem, minRows: 0,
        initial: unpriced(o).map((ln) => ({ id: ln.id, line_no: ln.line_no, item: ln.item_code ?? 'unmatched', item_code: ln.item_code,
          ordered: `${Number(ln.ordered_qty)} ${ln.order_unit ?? '?'}`, price: '' })) }}
      submitLabel="Save and re-check" errorMessages={errorMessages} onCancel={onCancel} version={o.version}
      onSubmit={async (v, lines, edit) => onSaved(await fillPoDetails(o.id, versionOf(edit), {
        reason: String(v.reason ?? '').trim(), requested_delivery_date: (v.requested_delivery_date as string | null) || null,
        lines: lines.filter((l) => l.price.trim() !== '').map((l) => ({ id: l.id, unit_price: l.price.trim() })) }))}
    />
  )
}
