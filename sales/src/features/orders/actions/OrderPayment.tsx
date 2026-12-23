import { Cluster, HelpTip, Mark } from '@/platform-ui'
import type { OrderRead } from '../ordersApi'

// Payment (user 2026-11-23): beside the Status, whether the money came. Settled is a finance user's mark
// (sales.settle): Mark settled / Undo settled are record actions (orderActions.ts).
const VARIANT: Record<string, 'success' | 'warning' | 'danger' | 'neutral'> = {
  Settled: 'success', Due: 'warning', Overdue: 'danger', 'Not settled': 'neutral', 'Not needed': 'neutral',
  'Waiting for the gateway': 'neutral',
}
const isAuto = (o: Pick<OrderRead, 'payment_status' | 'settled_on' | 'auto_settlement_id'>) =>
  o.payment_status === 'Settled' && !o.settled_on && o.auto_settlement_id != null
/** The Payment badge; a tap says what it means (the API's payment help). */
export function PaymentBadge({ o }: { o: Pick<OrderRead, 'payment_status' | 'settled_on' | 'auto_settlement_id'> }) {
  if (!o.payment_status) return null
  return (
    <Cluster as="span" inline gap={1} align="center">
      <HelpTip id={`payment:${o.payment_status}`} label={`What "${o.payment_status}" means`}>
        <Mark of="column" tone={VARIANT[o.payment_status] ?? 'neutral'}>{o.payment_status}</Mark>
      </HelpTip>
      {/* settled by a gateway settlement, not by a person: a note, not something the Payment search finds */}
      {isAuto(o) && <Mark of={null} title="Settled by the gateway's settlement">auto</Mark>}
    </Cluster>
  )
}

