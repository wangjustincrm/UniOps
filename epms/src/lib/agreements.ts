import type { AgreementType, ApiAgreement } from '@/services/agreement'
import { statusLabel } from '@/components/ui/badge'
import { addDaysISO, formatDate, todayISO } from '@/lib/utils'

// DELIBERATELY LOOSER than the backend rule, and only safe because of that.
//
// The authority is epms-api/app/crud/agreement.py::_admissible_predicate, which
// requires status in (active, expired) AND today <= valid_to + grace_days. This
// copy skips the date test for 'active' — it cannot be made to agree, because
// its inputs differ: the backend compares Postgres-server dates, this compares
// the browser's local clock against a UTC-parsed valid_to. Any attempt at parity
// would drift by a day per timezone and start HIDING admissibility-gated UI on
// agreements the backend would happily accept.
//
// So this is a permissive-only display gate: it may say yes when the backend
// will refuse (the user gets a 422/no-op explaining why), and must never say no
// when the backend would allow. Every write route this gates independently
// re-checks via agr_crud.is_admissible server-side, which is the enforcing
// copy. Do not "fix" the divergence by tightening this — tighten it and you
// silently strand legitimate spend at a timezone boundary.
//
// Single shared copy (Task 10 fix round 1) — this used to be duplicated
// verbatim in AgreementDetailPage.tsx (Create PA / receipt-entry gates) and
// ReceiptCreatePage.tsx (agreement picker). Two copies of a business rule,
// even if identical today, only ever drift; the grace-period arithmetic isn't
// a boolean simple enough to justify re-typing it per call site.
export function isAgreementAdmissible(agreement: ApiAgreement): boolean {
  if (agreement.status === 'active') return true
  if (agreement.status !== 'expired') return false
  // The plant's today against the last admissible plant day (AGR-012), in
  // calendar days — elapsed milliseconds from UTC midnight of valid_to turned
  // the day over at 19:00/20:00 Toronto time (ISS-0448).
  return todayISO() <= lastAdmissibleDay(agreement)
}

/** valid-to + grace days, 'YYYY-MM-DD': the last plant day on which the
 *  agreement takes new invoice matches and new PAs (AGR-012). Calendar
 *  arithmetic on the bare date — no clock, no time zone. */
export function lastAdmissibleDay(agreement: Pick<ApiAgreement, 'valid_to' | 'grace_days'>): string {
  return addDaysISO(agreement.valid_to, agreement.grace_days ?? 0)
}

/** Why Create Deposit PA is not available (AGR-095: disabled, with the
 *  reason, while the agreement is not admissible or has no attachment) —
 *  every unmet condition, [] when the deposit PA can be raised.
 *
 *  Unlike isAgreementAdmissible above, this applies the date test to an
 *  `active` agreement too, as the server does (AGR-011: the status is for
 *  display only; AGR-012: admission is today ≤ valid-to + grace days). The
 *  status reads `active` until the next daily sweep, so the status alone
 *  offered the button on an agreement the server then refused (ISS-0275).
 *  The concern above does not apply here: `today` is todayISO() — the plant's
 *  date from Company Settings, the same zone as the server's plant_today() —
 *  and the comparison is between bare calendar dates. */
export function depositPaBlockReasons(
  agreement: Pick<ApiAgreement, 'status' | 'valid_to' | 'grace_days'>,
  attachmentCount: number,
  today: string = todayISO(),
): string[] {
  const reasons: string[] = []
  if (agreement.status !== 'active' && agreement.status !== 'expired') {
    reasons.push(`The agreement is ${statusLabel(agreement.status)} — a deposit PA can be raised only once the agreement is approved (Active).`)
  }
  // Every reason that applies, not else-if: a Draft past Valid To + Grace
  // Days listed only "Draft" and left out that it has ended (ISS-0452 E).
  if (today > lastAdmissibleDay(agreement)) {
    const grace = agreement.grace_days ?? 0
    reasons.push(`The agreement ended on ${formatDate(agreement.valid_to)} (grace ${grace} ${grace === 1 ? 'day' : 'days'}, last day ${formatDate(lastAdmissibleDay(agreement))}) — a deposit PA can no longer be raised.`)
  }
  if (attachmentCount === 0) {
    reasons.push('No attachment — upload the signed agreement or deposit request under Attachments; it is the deposit PA’s only evidence.')
  }
  return reasons
}

const NTE_TIP = 'Not to Exceed is a warning only — it never blocks matching, approval, or payment.'
const GRACE_TIP = 'Grace Days lets an invoice dated shortly after Valid To still settle against this agreement.'

/** New Agreement → Tips, per type: the evidence each type needs before an
 *  invoice is paid (§3.17.1). Only a house account needs receipts — or a
 *  "settle without receipt evidence" reason (AGR-032); a recurring invoice
 *  needs its period's service confirmed, a milestone invoice its stage
 *  (AGR-024), and a deposit agreement takes no invoice and has no
 *  Not-to-Exceed at all (AGR-090 – AGR-093). One text for every type said
 *  each matched invoice needed a reason (ISS-0233, ISS-0276). */
export const AGREEMENT_TYPE_TIPS: Record<AgreementType, string[]> = {
  house_account: [
    'An agreement replaces keeping one PO open indefinitely — use a house account for repeated small purchases billed periodically, with no PO and no goods receipt.',
    'Before a matched invoice is paid, attach its receipts (counter slips, delivery notes, service sign-offs) on Invoice Detail — or declare “Settle without receipt evidence” with a mandatory reason.',
    NTE_TIP,
    GRACE_TIP,
  ],
  recurring: [
    'For a fixed charge that repeats on a cycle (rent, subscriptions, service contracts) — no PO and no goods receipt.',
    'Each matched invoice is linked to a billing period; the agreement owner confirms the service for that period before it is paid. No receipts or reason are needed.',
    NTE_TIP,
    GRACE_TIP,
  ],
  milestone: [
    'For a staged contract billed on deliverables — no PO and no goods receipt.',
    'Each invoice is matched to the milestone stage it pays (one invoice per stage). No receipts or reason are needed.',
    NTE_TIP,
    GRACE_TIP,
  ],
  deposit: [
    'For a one-time deposit (lease, equipment, security deposit) that the vendor refunds when the agreement ends.',
    'No invoices and no Not to Exceed: once the agreement is approved, Create Deposit PA on the agreement pays exactly the Deposit Amount.',
    'At least one attachment — the signed agreement or deposit request — is required to submit; it is the deposit’s only evidence. A draft can be saved without it.',
    'When the money comes back, record the refund on the deposit PA; Finance confirms it.',
    'Grace Days: the deposit PA can still be raised this many days after Valid To.',
  ],
}
