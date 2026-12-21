/**
 * Vendor credit netting preview for a payment batch.
 *
 * Read-only: `POST /payments/batches/{id}/credit-plan` takes no locks and
 * reserves nothing. finance-api shares the credits out over the whole batch
 * with the rule the execution uses (oldest first, each credit only up to its
 * remaining balance), so the page shows its figures and calculates none
 * (ISS-0161). The actual reservation happens in
 * `POST /payments/batches/{id}/execute` (see PaymentBatchPage.tsx).
 *
 * `financeApi` already prefixes `/finance/v1` — do not repeat it here.
 */
import { financeApi } from '@/lib/api'

/** Money fields are Decimals serialized as strings. */
export interface BatchCredit {
  credit_id: string
  credit_number: string
  /** The vendor's own credit-note number (e.g. "11DJ-MFHX-N4JG") — internal
   * UI shows both this and credit_number: AP needs credit_number to find the
   * record here, and vendor_credit_number to talk to the vendor about it. */
  vendor_credit_number: string
  credit_date: string
  remaining: string
  /** What this line takes from the credit; 0.00 when unticked. */
  apply: string
  ticked: boolean
}

export interface BatchCreditLine {
  doc_id: string
  doc_number: string | null
  gross: string
  credits: BatchCredit[]
  credit_applied: string
  net: string
}

export interface BatchCreditPlan {
  /** The vendor PAs of the batch, in execution order. */
  lines: BatchCreditLine[]
  /** The whole batch, expense claims included. */
  gross: string
  credit_applied: string
  net: string
}

/** `unticked`: credits the operator does not want, per document. */
export const fetchCreditPlan = (batchId: string, unticked: Record<string, string[]>) =>
  financeApi.post<BatchCreditPlan>(`/payments/batches/${batchId}/credit-plan`, { unticked })
