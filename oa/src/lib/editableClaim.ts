// Shared plumbing for "edit a claim that was sent back".
//
// Until now OA had no edit route at all. The detail page rendered an Edit
// button for a `returned` claim and navigated to /expenses/edit/:id — a path
// that matched nothing, so the tab showed the shell's "No route matched"
// banner. That made Return a dead end for the whole module: an approver could
// send a claim back, and the person who raised it had no way to change
// anything and resubmit. Only a brand-new claim could get past it.
//
// Rather than write five more forms, each Create page takes an optional
// `editClaimId` and reuses everything it already has — the budget-account
// picker, tax codes, receipt scanning, the meal-limit warnings. This module is
// what they share: how to load the claim, and how to save it to the right verb.

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNoticeDialog } from '@uniops/shell'
import { api, ApiError } from '@/lib/api'

export interface EditableLineItem {
  id: string
  line_number: number
  expense_date: string
  description: string
  budget_account_id: string
  budget_account_code: string
  budget_account_name: string
  cost_center_id: string | null
  cost_center_name: string | null
  total_amount: string
  tax_amount: string
  net_amount: string
  tax_code: string | null
  // TRV date-range line; all null on a single-day line
  period_from: string | null
  period_to: string | null
  period_days: number | null
  daily_rate: string | null
  invoice_amount: string | null
}

export interface EditableTripItem {
  trip_number: number
  trip_date: string
  from_location: string
  to_location: string
  purpose: string
  is_round_trip: boolean
  distance_km: string
  rate_per_km: string
  amount: string
  budget_account_id: string | null
  budget_account_code: string | null
  budget_account_name: string | null
}

export interface EditableTraveler {
  user_id: string
  user_name: string
  seq: number
}

export interface EditableClaim {
  id: string
  claim_number: string
  claim_type: string
  status: string
  submission_date: string
  currency: string
  notes: string | null
  purpose: string | null
  vehicle_description: string | null
  vehicle_owned_by: string | null
  travel_from_date: string | null
  travel_to_date: string | null
  travel_destination: string | null
  travel_country: string | null
  transport_modes: string[]
  leave_from_date: string | null
  leave_to_date: string | null
  travel_application_id: string | null
  line_items: EditableLineItem[]
  trip_items: EditableTripItem[]
  travelers: EditableTraveler[]
}

/** The prop every Create page grows to double as its own Edit page. */
export interface EditableFormProps {
  editClaimId?: string
}

/** Statuses the server will accept a PATCH for (crud/expense.py::update_claim). */
export const EDITABLE_STATUSES = ['draft', 'returned']

export function useEditableClaim(claimId?: string) {
  const { data, isLoading, error } = useQuery<EditableClaim>({
    // Same key the detail page uses, so opening Edit from a claim already on
    // screen is instant and the two views cannot disagree.
    queryKey: ['expense', claimId],
    queryFn: () => api.get<EditableClaim>(`/api/v1/expenses/${claimId}`),
    enabled: !!claimId,
  })
  return {
    claim: data,
    // Only "loading" when there is something to load — a plain create page must
    // not sit behind a spinner waiting for a request it never made.
    isLoading: !!claimId && isLoading,
    error: error as Error | undefined,
  }
}

/** A file picked on the form (e.g. a scanned receipt) that becomes a claim
 *  attachment once the claim exists. `name` overrides the uploaded filename.
 *  `lineNumber` is the line_number the file's line was saved under, and
 *  `source` how it was picked: a scan replaces the earlier scan of the same
 *  line on the server, a manual file never does (ATT-OA-005). */
export interface PendingReceipt {
  file: File
  name?: string
  lineNumber?: number
  source?: 'scan' | 'manual'
}

/** Upload receipts to a claim; returns the ones that failed, each with the reason. */
async function uploadReceipts(
  claimId: string,
  receipts: PendingReceipt[],
  savedLines: { id: string; line_number: number }[],
): Promise<string[]> {
  const failed: string[] = []
  for (const r of receipts) {
    const name = r.name ?? r.file.name
    try {
      const form = new FormData()
      form.append('file', r.file, name)
      const lineId = r.lineNumber != null
        ? savedLines.find((l) => l.line_number === r.lineNumber)?.id : undefined
      if (lineId) form.append('line_item_id', lineId)
      if (r.source) form.append('source', r.source)
      await api.postForm(`/api/v1/expenses/${claimId}/attachments`, form)
    } catch (err) {
      failed.push(err instanceof ApiError ? `${name} — ${err.message}` : name)
    }
  }
  return failed
}

/**
 * POST a new claim or PATCH the one being edited, then land on its detail page.
 *
 * PATCH deliberately does not send `claim_type`: the type is fixed at creation
 * and ExpenseClaimUpdate has no field for it.
 *
 * `receipts` is read at save time: files scanned on the form have nowhere to go
 * until the claim has an id, so they are uploaded here, inside the same
 * mutation — the Save button stays pending until they are on the claim, and the
 * detail page opens with them already listed. Before this a scanned receipt was
 * only read for its amounts and then dropped, and had to be uploaded again by
 * hand after saving. A failed upload never loses the saved claim; it is named
 * so the user knows which one to add on the detail page.
 */
export function useSaveClaim(
  editClaimId: string | undefined,
  onSaved: (id: string) => void,
  opts: { receipts?: () => PendingReceipt[] } = {},
) {
  const qc = useQueryClient()
  // Receipts that failed to attach are named in the page and the user reads
  // them before the detail page opens (ISS-0339: was the browser's alert()).
  // The form renders `.dialog`.
  const notice = useNoticeDialog()
  const mutation = useMutation({
    mutationFn: async (body: Record<string, unknown>) => {
      type Saved = { id: string; line_items?: { id: string; line_number: number }[] }
      let saved: Saved
      if (editClaimId) {
        const { claim_type: _ignored, ...rest } = body
        saved = await api.patch<Saved>(`/api/v1/expenses/${editClaimId}`, rest)
      } else {
        saved = await api.post<Saved>('/api/v1/expenses', body)
      }
      const id = saved.id ?? editClaimId ?? ''
      const receipts = opts.receipts?.() ?? []
      const failedUploads = receipts.length && id
        ? await uploadReceipts(id, receipts, saved.line_items ?? []) : []
      return { ...saved, id, failedUploads }
    },
    onSuccess: async (data) => {
      qc.invalidateQueries({ queryKey: ['expense-attachments', data.id] })
      if (data.failedUploads.length) {
        await notice.show({
          title: 'Claim saved',
          tone: 'warning',
          message: `The claim was saved, but ${data.failedUploads.length} receipt(s) could not be attached:\n\n`
            + data.failedUploads.join('\n')
            + '\n\nPlease add them in the Attachments section.',
        })
      }
      if (editClaimId) {
        // The detail page, its permissions, and the task lists all describe a
        // claim that just changed underneath them.
        qc.invalidateQueries({ queryKey: ['expense', editClaimId] })
        qc.invalidateQueries({ queryKey: ['expense-permissions', editClaimId] })
        qc.invalidateQueries({ queryKey: ['oa-tasks'] })
        qc.invalidateQueries({ queryKey: ['expenses'] })
      }
      onSaved(data.id)
    },
  })
  return Object.assign(mutation, { dialog: notice.dialog })
}
