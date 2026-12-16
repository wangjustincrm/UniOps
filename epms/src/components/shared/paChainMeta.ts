import { formatAmount } from '@/lib/utils'

interface ChainPa {
  payment_amount: string | number
  currency: string
  pa_type: string
  prepayment_pa_id?: string | null
}

// The grey text after a PA's number in the Document Chain. A settlement or
// balance PA names the prepayment PA it closes (ISS-0258, Cassie 07/12/2026):
// the tree nests PAs under their invoice (PA-017), so a settlement sits one
// level below its prepayment and nothing else showed which one it settles.
// `ref` is that prepayment's number, kept apart so the row can stop it from
// breaking at its hyphens when the text wraps.
export function paChainMeta(
  pa: ChainPa, paNumberById: Map<string, string>,
): { text: string; ref?: string } {
  const amount = formatAmount(Number(pa.payment_amount), pa.currency)
  if (pa.pa_type === 'prepayment') return { text: `${amount} · Prepayment` }
  if ((pa.pa_type === 'settlement' || pa.pa_type === 'balance') && pa.prepayment_pa_id) {
    const prepayment = paNumberById.get(pa.prepayment_pa_id)
    const kind = pa.pa_type === 'settlement' ? 'Settlement' : 'Balance'
    return prepayment ? { text: `${amount} · ${kind} of`, ref: prepayment } : { text: `${amount} · ${kind}` }
  }
  return { text: amount }
}
