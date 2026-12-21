import { useState } from 'react'
import { AlertTriangle } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn, formatAmount, formatDate } from '@/lib/utils'
import { useAgreementSchedule } from '@/hooks/useAgreements'
import { useAssignBillingPeriod } from '@/hooks/useInvoices'
import type { ApiInvoice } from '@/services/invoices'
import type { ApiScheduleRow } from '@/services/agreement'

import { Radio, Card } from '@uniops/shell'
/**
 * The invoice's billing period on a recurring agreement — and the way to set
 * or change it.
 *
 * Unlinked (the original dead end): a recurring invoice claims a scheduled
 * period when it is matched. When the automatic claim cannot place it — the
 * amount falls outside the period's tolerance, or the schedule has no
 * candidate row — it lands in match_review with no period, and approving it
 * there never assigns one. From that point on the invoice was unpayable and
 * unfixable: /match refuses to run twice, and the agreement's recurrence
 * fields (tolerance included) are locked once it is active. This offers the
 * same explicit assignment /match takes, which deliberately skips the amount
 * check: a person is overriding that decision on purpose.
 *
 * Linked (2026-10-03): one period can now hold several invoices. Before that,
 * the second invoice of a month was auto-claimed into the NEXT period — for a
 * special-monthly agreement, months in the future — and there was no way to
 * pull it back. So a linked invoice shows its period and can be moved, as long
 * as no payment application has been raised on it yet (`changeBlockedReason`,
 * resolved by the page from the invoice chain; the server enforces the same
 * rule).
 */
export function InvoiceBillingPeriodPanel({
  invoice, canChange, changeBlockedReason,
}: {
  invoice: ApiInvoice
  // AP (epms.invoice.match / system_admin — the Unmatch gate) or the
  // agreement's owner.
  canChange: boolean
  changeBlockedReason: string | null
}) {
  if (!invoice.agreement_id || invoice.agreement_type !== 'recurring') return null

  return (
    <InvoiceBillingPeriodPanelBody
      invoice={invoice}
      agreementId={invoice.agreement_id}
      canChange={canChange}
      changeBlockedReason={changeBlockedReason}
    />
  )
}

function InvoiceBillingPeriodPanelBody({
  invoice, agreementId, canChange, changeBlockedReason,
}: {
  invoice: ApiInvoice; agreementId: string; canChange: boolean; changeBlockedReason: string | null
}) {
  const scheduleQuery = useAgreementSchedule(agreementId)
  const assign = useAssignBillingPeriod()
  const [selectedId, setSelectedId] = useState('')
  const [changing, setChanging] = useState(false)

  const rows: ApiScheduleRow[] = scheduleQuery.data?.items ?? []
  const linked = !!invoice.schedule_id
  const currentRow = linked ? rows.find((r) => r.id === invoice.schedule_id) : undefined
  // Any period except a waived one — including periods that already hold
  // invoices (one period, several invoices) — and never the current one.
  const candidatePeriods = rows
    .filter((r) => r.schedule_type === 'period' && r.status !== 'waived' && r.id !== invoice.schedule_id)
    .sort((a, b) => a.sequence - b.sequence)

  // Pre-tax, as the period's expected amount and the server's check (AGR-021,
  // agreement_schedule.py): the total with tax read every taxed invoice as
  // over by the tax (ISS-0401).
  const invoicePreTax = Number(invoice.amount)

  if (linked && !changing) {
    const others = (currentRow?.invoices ?? []).filter((i) => i.id !== invoice.id)
    return (
      <Card inset className="flex flex-col gap-2 p-4">
        <div className="flex items-start justify-between gap-3">
          <div className="flex flex-col gap-0.5">
            <p className="text-xs font-medium text-fg-muted">Billing period</p>
            <p className="text-sm font-medium text-fg">
              {currentRow
                ? (currentRow.period_label ?? `Period #${currentRow.sequence}`)
                : scheduleQuery.isLoading ? 'Loading…' : 'Linked'}
              {currentRow?.expected_date && (
                <span className="ml-1.5 text-xs font-normal text-fg-muted">
                  · expected {formatDate(currentRow.expected_date)}
                </span>
              )}
            </p>
            {others.length > 0 && (
              <p className="text-xs text-fg-muted">
                Shared with {others.map((i) => i.internal_ref ?? 'another invoice').join(', ')}
              </p>
            )}
          </div>
          {canChange && !changeBlockedReason && (
            <Button size="sm" variant="secondary" onClick={() => { setChanging(true); assign.reset() }}>
              Change period
            </Button>
          )}
        </div>
        {canChange && changeBlockedReason && (
          <p className="text-xs text-fg-muted">{changeBlockedReason}</p>
        )}
      </Card>
    )
  }

  return (
    <div className={cn(
      'flex flex-col gap-3 rounded-lg border p-4',
      linked ? 'border-line bg-surface' : 'border-warning-line bg-warning-soft',
    )}>
      {linked ? (
        <div className="flex items-start justify-between gap-3">
          <div className="flex flex-col gap-1">
            <p className="text-sm font-medium text-fg">Move to another billing period</p>
            <p className="text-xs text-fg-muted">
              Currently in {currentRow?.period_label ?? 'a period'}. If no other invoice is left there, that
              period goes back to pending and its open confirmation task is closed. A period that already
              holds invoices can take this one too.
            </p>
          </div>
          <Button size="sm" variant="ghost" onClick={() => { setChanging(false); setSelectedId('') }}>
            Cancel
          </Button>
        </div>
      ) : (
        <div className="flex items-start gap-2">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning-fg" />
          <div className="flex flex-col gap-1">
            <p className="text-sm font-medium text-warning-fg">Not linked to a billing period</p>
            {/* States the cause, because it is not visible anywhere else: the
                automatic claim compares the invoice total against the period's
                expected amount, and an agreement with no tolerance set requires
                them to be equal to the cent. */}
            <p className="text-xs text-warning-fg">
              This invoice was matched to the agreement but never claimed a scheduled period —
              its total fell outside the period's tolerance, or no period was available at the
              time. A payment cannot be raised against it until one is assigned. Pick the period
              it pays for; the amount check is skipped because you are making that call
              deliberately.
            </p>
          </div>
        </div>
      )}

      {scheduleQuery.isLoading ? (
        <p className="rounded-lg border border-warning-line bg-surface px-3 py-4 text-center text-xs text-fg-muted">
          Loading the payment schedule…
        </p>
      ) : scheduleQuery.isError ? (
        // Never rendered as "no periods available": the schedule read is gated
        // on epms.agreement.read, which not every role that can match an
        // invoice holds, and an empty list would read as a schedule problem
        // rather than a permission one.
        <p className="rounded-lg border border-warning-line bg-surface px-3 py-2.5 text-xs text-warning-fg">
          Couldn't load the payment schedule — you may not have permission to view it. Someone
          with access to the agreement can assign the period.
        </p>
      ) : candidatePeriods.length === 0 ? (
        <p className="rounded-lg border border-warning-line bg-surface px-3 py-2.5 text-xs text-warning-fg">
          No other period on this agreement can take an invoice. The schedule may need extending.
        </p>
      ) : (
        <>
          <div className="flex max-h-64 flex-col gap-1.5 overflow-y-auto">
            {candidatePeriods.map((row) => {
              const expected = row.expected_amount != null ? Number(row.expected_amount) : null
              const existing = row.invoices ?? []
              return (
                <label
                  key={row.id}
                  className={cn(
                    'flex cursor-pointer items-center gap-3 rounded-lg border px-3 py-2 transition-colors',
                    selectedId === row.id
                      ? 'border-primary-400 bg-primary-50'
                      : 'border-line bg-surface hover:bg-surface-subtle',
                  )}
                >
                  <Radio
                   
                    name="billing-period"
                    checked={selectedId === row.id}
                    onChange={() => setSelectedId(row.id)}
                   
                  />
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium text-fg">
                      {row.period_label ?? `Period #${row.sequence}`}
                      {row.status === 'overdue' && (
                        <span className="ml-1.5 text-xs font-medium text-warning-fg">· overdue</span>
                      )}
                    </p>
                    <p className="text-2xs text-fg-muted">
                      Expected {formatDate(row.expected_date ?? '')}
                      {expected !== null && <> · expected {formatAmount(expected, invoice.currency)}</>}
                      {existing.length > 0 && (
                        <> · already has {existing.map((i) => i.internal_ref ?? 'an invoice').join(', ')}</>
                      )}
                    </p>
                  </div>
                  {/* The difference is shown, not hidden: assigning across a
                      gap this large is a decision worth seeing the size of. */}
                  {expected !== null && existing.length === 0 &&
                    Math.round(expected * 100) !== Math.round(invoicePreTax * 100) && (
                    <span className="shrink-0 text-2xs font-medium text-warning-fg">
                      {formatAmount(invoicePreTax - expected, invoice.currency)} vs invoice
                    </span>
                  )}
                </label>
              )
            })}
          </div>
          <div className="flex justify-end">
            <Button
              size="sm"
              disabled={!selectedId || assign.isPending}
              onClick={() => assign.mutate(
                { id: invoice.id, schedule_id: selectedId },
                { onSuccess: () => { setChanging(false); setSelectedId('') } },
              )}
            >
              {assign.isPending
                ? (linked ? 'Moving…' : 'Assigning…')
                : (linked ? 'Move to This Period' : 'Assign Billing Period')}
            </Button>
          </div>
        </>
      )}

      {assign.error && (
        <p className="rounded-lg border border-danger-line bg-danger-soft px-3 py-2 text-xs text-danger-fg">
          {assign.error instanceof Error ? assign.error.message : 'Could not assign the billing period'}
        </p>
      )}
    </div>
  )
}
