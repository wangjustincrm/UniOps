import type { ApiPa } from '@/services/pa'
import type { ApiEvent } from '@/services/pr'

/**
 * Approval Progress of the OneTime (Deposit) PAs (AGR-092 – AGR-095).
 *
 * A deposit refund PA never enters the approval engine: it is created by
 * Record Refund, Finance confirms it (Confirm Deposit Refund, AGR-093) or
 * returns it (AGR-094), and the deposit is then settled. It used to be drawn
 * as a zero-cash prepayment settlement ("Finance BP Confirmation" →
 * "Prepayment Reconciled (no payment)"), and once Finance returned it — status
 * rejected — as the whole configured PA chain, steps it never had (ISS-0270).
 * It now always shows its own steps, with Finance's decision on the Finance
 * step. Normal prepayments keep their wording.
 *
 * Step names (user decision 2026-11-27): the Finance step keeps its name;
 * only the two prepayment labels get deposit wording.
 */

/** The refund PA's Finance step — name unchanged. */
export const DEPOSIT_REFUND_FINANCE_STEP = 'Finance BP Confirmation'
/** The refund PA's last step (was "Prepayment Reconciled (no payment)"). */
export const DEPOSIT_REFUND_CONFIRMED_STEP = 'Deposit Refund Confirmed (no payment)'
/** The deposit PA's settlement step (was "Prepayment Settlement"). */
export const DEPOSIT_SETTLED_STEP = 'Deposit Settled'

/** epms-api pa.py DEPOSIT_REFUND_CONFIRMED / DEPOSIT_REFUND_RETURNED. */
export const REFUND_CONFIRMED_EVENT = 'refund_confirmed'
export const REFUND_RETURNED_EVENT = 'refund_returned'

/** What epms-api return_deposit_refund appends to the PA's notes. */
const RETURN_STAMP = 'Returned by Finance:'

export const DEPOSIT_REFUND_WAITING_NOTE =
  'Deposit refund — no payment; confirm the refund has been received from the vendor.'

export interface DepositTimelineStep {
  label: string
  actor?: string
  date?: string
  dateOnly?: boolean
  note?: string
  status: 'done' | 'active' | 'pending' | 'rejected'
  /** Badge text for a decided step, when not the status' own word. */
  badge?: string
}

/** The reason in the last "Returned by Finance: …" line of the notes — the
 *  only record of a Return made before the event was written. */
export function returnedReasonFromNotes(notes: string | null | undefined): string | undefined {
  const line = (notes ?? '').split('\n').reverse().find((l) => l.startsWith(RETURN_STAMP))
  const reason = line?.slice(RETURN_STAMP.length).trim()
  return reason || undefined
}

const lastEvent = (events: readonly ApiEvent[], action: string) =>
  [...events].reverse().find((e) => e.action === action)

/** The refund PA's steps after "PA Created & Submitted". */
export function depositRefundSteps(
  pa: Pick<ApiPa, 'status' | 'notes' | 'paid_on'> & Partial<Pick<ApiPa, 'settlement_waiting_on'>>,
  events: readonly ApiEvent[],
  /** The deposit PA, when loaded: who settled it is who confirmed. */
  deposit?: Pick<ApiPa, 'settled_by_name' | 'settled_at'> | null,
): DepositTimelineStep[] {
  const processed = pa.status === 'processed'
  let finance: DepositTimelineStep
  if (processed) {
    const e = lastEvent(events, REFUND_CONFIRMED_EVENT)
    finance = {
      label: DEPOSIT_REFUND_FINANCE_STEP,
      actor: e?.actor_name ?? deposit?.settled_by_name ?? undefined,
      date: e?.created_at ?? deposit?.settled_at ?? undefined,
      status: 'done',
    }
  } else if (pa.status === 'rejected') {
    const e = lastEvent(events, REFUND_RETURNED_EVENT)
    finance = {
      label: DEPOSIT_REFUND_FINANCE_STEP,
      actor: e?.actor_name ?? undefined,
      date: e?.created_at ?? undefined,
      note: e?.comment ?? returnedReasonFromNotes(pa.notes),
      status: 'rejected',
      badge: 'Returned by Finance',
    }
  } else {
    finance = {
      label: DEPOSIT_REFUND_FINANCE_STEP,
      // Who holds Finance BP Confirmation, as other waiting steps name it (ISS-0273).
      actor: pa.settlement_waiting_on ?? undefined,
      note: DEPOSIT_REFUND_WAITING_NOTE,
      status: 'active',
    }
  }
  return [
    finance,
    {
      label: DEPOSIT_REFUND_CONFIRMED_STEP,
      date: processed ? pa.paid_on ?? undefined : undefined,
      dateOnly: true,
      status: processed ? 'done' : 'pending',
    },
  ]
}
