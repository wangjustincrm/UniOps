import { describe, expect, it } from 'vitest'
import type { ColumnDef } from '@/platform-ui'
import { hiddenPaymentColumns, paymentColumns } from './paymentsColumns'
import type { PaymentRowRead } from './paymentsApi'

const key = (c: ColumnDef<PaymentRowRead, unknown>) => (c as { accessorKey?: string; id?: string }).accessorKey ?? (c as { id?: string }).id

// User 2026-11-16 (Finance): one list; the columns it asked for shown, discount / shipping and the rest hidden.
describe('payments columns', () => {
  const cols = paymentColumns()
  it('shows the asked-for columns and hides the extra ones', () => {
    const shown = cols.map(key).filter((k) => !hiddenPaymentColumns.includes(k!))
    expect(shown).toEqual(['processed_at', 'order_ref', 'customer', 'method', 'kind', 'status', 'amount', 'sales_amount', 'refund_amount',
      'net_amount', 'gateway_fee', 'net_after_fee', 'gateway_ref', 'order_source', 'financial_status', 'issue',
      // from the gateway (user 2026-11-17): the deposit it was paid out in, and how it was matched
      'settled_date', 'settlement_id', 'match_method'])
    expect(hiddenPaymentColumns.every((h) => cols.map(key).includes(h))).toBe(true)
  })

  it('the Order ref is its text: the link to the order comes from the list (its /meta), with no button inside it', () => {
    const ref = paymentColumns().find((c) => key(c) === 'order_ref')!
    expect(ref.cell).toBeUndefined()  // the value as it is (no button to open the order)
  })
})
