import { useQueries, useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import {
  invoiceService,
  type InvoiceFilters,
  type CreateInvoiceBody,
  type UpdateInvoiceBody,
  type MatchInvoiceBody,
  type SetReceiptsBody,
  type ApiInvoice,
} from '@/services/invoices'
import type { ReceiptStatus } from '@/services/agreementReceipts'

export function useAssignMatch() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, userId }: { id: string; userId: string }) =>
      invoiceService.assignMatch(id, userId),
    onSuccess: (_d, { id }) => {
      qc.invalidateQueries({ queryKey: ['invoices'] })
      qc.invalidateQueries({ queryKey: ['invoices', id] })
    },
  })
}

export function useMatchCandidates(invoiceId: string, enabled = true) {
  return useQuery({
    queryKey: ['invoices', invoiceId, 'match-candidates'],
    queryFn: () => invoiceService.matchCandidates(invoiceId),
    enabled: Boolean(invoiceId) && enabled,
    staleTime: 30_000,
  })
}

// Invoice-scoped pickup receipt candidates (Task 10 review round 2, Finding B)
// — see invoiceService.agreementReceipts for why this hits a different route
// than useAgreementReceipts (hooks/useAgreementReceipts.ts), which stays on the
// agreement detail page's epms.agreement.read-gated endpoint.
export function useInvoiceAgreementReceipts(invoiceId: string, agreementId: string, status?: ReceiptStatus) {
  return useQuery({
    // Keyed UNDER ['agreement-receipts'], not under ['invoices'], and that is
    // the whole point: this is the THIRD view of the same rows, and it used to
    // sit in a namespace no receipt mutation touched. invalidateReceiptViews
    // (hooks/useAgreementReceipts.ts) refreshes ['agreement-receipts'] and
    // ['agreements', id, 'receipts'] — neither prefix-matches ['invoices', …],
    // so removing a receipt left THIS list serving it as claimable until a hard
    // reload. Ticking it then failed with a raw-UUID 422 from the server.
    //
    // Same trick useReceipt's ['agreement-receipts', 'detail', id] uses: put
    // the key under the prefix that is already invalidated and the refresh
    // becomes structural, instead of something every future mutation has to
    // remember. 'for-invoice' distinguishes it from useAllReceipts'
    // ['agreement-receipts', filters] — a string never collides with that
    // object.
    queryKey: ['agreement-receipts', 'for-invoice', invoiceId, agreementId, status],
    queryFn: () => invoiceService.agreementReceipts(invoiceId, agreementId, status),
    enabled: Boolean(invoiceId) && Boolean(agreementId),
  })
}

export function useDeclineMatch() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, note }: { id: string; note: string }) =>
      invoiceService.declineMatch(id, note),
    onSuccess: (_d, { id }) => {
      qc.invalidateQueries({ queryKey: ['invoices'] })
      qc.invalidateQueries({ queryKey: ['invoices', id] })
      qc.invalidateQueries({ queryKey: ['tasks'] })
    },
  })
}

export function useReviewMatch() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, action, note }: { id: string; action: 'approve' | 'reject'; note?: string }) =>
      invoiceService.reviewMatch(id, action, note),
    onSuccess: (_d, { id }) => {
      qc.invalidateQueries({ queryKey: ['invoices'] })
      qc.invalidateQueries({ queryKey: ['invoices', id] })
    },
  })
}

// Without explicit page/page_size the caller wants the complete list, so we
// page through the API (server defaults to 20 rows and silently truncates).
export function useInvoices(filters?: InvoiceFilters, enabled = true) {
  const paged = filters?.page !== undefined || filters?.page_size !== undefined
  return useQuery({
    queryKey: ['invoices', filters],
    queryFn: () => (paged ? invoiceService.list(filters) : invoiceService.listAll(filters)),
    enabled,
    staleTime: 30_000,
  })
}

// The Invoices page's stat cards and tab badges (ISS-0127, PGN-001): one
// page_size=1 request per figure, read off the server's `total`, instead of
// downloading every invoice to count them in the browser. Same scope as the
// list itself, since it is the list endpoint.
const COUNTED_STATUSES = [undefined, 'unmatched', 'exception', 'matched', 'paid'] as const

export function useInvoiceStatusCounts() {
  return useQueries({
    queries: COUNTED_STATUSES.map((status) => {
      const filters: InvoiceFilters = { ...(status ? { status } : {}), page: 1, page_size: 1 }
      return {
        queryKey: ['invoices', filters],
        queryFn: () => invoiceService.list(filters),
        staleTime: 30_000,
      }
    }),
    combine: combineCounts,
  })
}

// A count the server has not answered yet stays undefined (ISS-0455 C1): the
// page shows a loading bar there, and 0 only when the server said 0.
function combineCounts(results: { data?: { total: number } }[]) {
  const [all, unmatched, exception, matched, paid] = results.map((r) => r.data?.total)
  return { all, unmatched, exception, matched, paid }
}

// One query per PO rather than a widened endpoint: the keys are IDENTICAL to
// useInvoices({ po_id }) above, so adding a second PO to a payment reuses the
// first PO's cached list instead of refetching everything, and any mutation
// that already invalidates ['invoices'] still refreshes these.
//
// `items` is de-duplicated by id: an invoice allocated across two of the
// selected POs is returned by both queries and must appear once — otherwise it
// is offered twice for ticking and double-counts in the charge breakdown.
// `isLoading` is undefined-until-resolved, matching the `data === undefined`
// guard the create page's auto-selection effects use.
//
// `combine` is module-level so the result keeps its identity until the data
// changes — see combineGrs in useGrs.ts (ISS-0097).
function combineInvoices(results: { data?: { items: ApiInvoice[] } }[]) {
  if (!results.every((r) => r.data !== undefined)) return { items: undefined as ApiInvoice[] | undefined, isLoading: true }
  const seen = new Set<string>()
  const items: ApiInvoice[] = []
  for (const r of results) {
    for (const inv of r.data?.items ?? []) {
      if (seen.has(inv.id)) continue
      seen.add(inv.id)
      items.push(inv)
    }
  }
  return { items: items as ApiInvoice[] | undefined, isLoading: false }
}

export function useInvoicesForPos(poIds: string[], enabled = true) {
  return useQueries({
    queries: poIds.map((poId) => ({
      queryKey: ['invoices', { po_id: poId }],
      queryFn: () => invoiceService.listAll({ po_id: poId }),
      enabled,
      staleTime: 30_000,
    })),
    combine: combineInvoices,
  })
}

// A Direct PA's invoices: no PO or agreement to list them by, so one detail
// fetch each (same key as useInvoice, so the caches are shared). A 404 (not
// visible to the caller) is simply left out.
export function useInvoicesByIds(ids: string[], enabled = true) {
  const results = useQueries({
    queries: ids.map((id) => ({
      queryKey: ['invoices', id],
      queryFn: () => invoiceService.get(id),
      enabled,
      staleTime: 30_000,
      retry: false,
    })),
  })
  const items = results.map((r) => r.data).filter((d): d is ApiInvoice => !!d)
  return { items, isLoading: results.some((r) => r.isLoading) }
}

// Fetched only while the drawer is open (`enabled`): the chain costs a PA
// lookup per invoice, so the list must not prefetch one per row.
export function useInvoiceChain(id: string | null) {
  return useQuery({
    queryKey: ['invoices', id, 'chain'],
    queryFn: () => invoiceService.chain(id as string),
    enabled: Boolean(id),
    staleTime: 30_000,
  })
}

// Under ['invoices', id] so every invoice mutation's invalidation refreshes it.
export function useInvoiceHistory(id: string, enabled = true) {
  return useQuery({
    queryKey: ['invoices', id, 'history'],
    queryFn: () => invoiceService.history(id),
    enabled: Boolean(id) && enabled,
    staleTime: 30_000,
  })
}

export type UnmatchScope = 'po' | 'gr' | 'direct' | 'agreement'

export function useUnmatchInvoice() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, scope, reason }: { id: string; scope: UnmatchScope; reason: string }) =>
      scope === 'po' ? invoiceService.unmatchPo(id, reason)
        : scope === 'direct' ? invoiceService.unmatchDirect(id, reason)
        : scope === 'agreement' ? invoiceService.unmatchAgreement(id, reason)
        : invoiceService.unmatchGr(id, reason),
    onSuccess: () => {
      // ['invoices'] prefix-matches the detail query AND ['invoices', id,
      // 'chain'], so the due-date drawer cannot keep serving the pre-unmatch
      // chain. Tasks and POs move too: unmatching may withdraw a PO's
      // create_pa/confirm_receipt task.
      qc.invalidateQueries({ queryKey: ['invoices'] })
      qc.invalidateQueries({ queryKey: ['tasks'] })
      qc.invalidateQueries({ queryKey: ['pos'] })
      // Unmatch Agreement hands the billing period / receipts back and changes
      // the agreement's consumed amount.
      qc.invalidateQueries({ queryKey: ['agreements'] })
    },
  })
}

export function useMarkInvoiceDirect() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => invoiceService.markDirect(id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['invoices'] })
      // Create Direct PA lists these (['pas', 'direct-candidates']); its tab
      // may be kept alive, so its cache must not keep the old list.
      qc.invalidateQueries({ queryKey: ['pas'] })
      qc.invalidateQueries({ queryKey: ['tasks'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
    },
  })
}

export function useInvoice(id: string) {
  return useQuery({
    queryKey: ['invoices', id],
    queryFn: () => invoiceService.get(id),
    enabled: Boolean(id),
    staleTime: 30_000,
  })
}

export function useCreateInvoice() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: (body: CreateInvoiceBody) => invoiceService.create(body),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['invoices'] })
      queryClient.invalidateQueries({ queryKey: ['tasks'] })
    },
  })
}

export function useUpdateInvoice() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: ({ id, ...body }: { id: string } & UpdateInvoiceBody) =>
      invoiceService.update(id, body),
    onSuccess: (_data, { id }) => {
      queryClient.invalidateQueries({ queryKey: ['invoices'] })
      queryClient.invalidateQueries({ queryKey: ['invoices', id] })
    },
  })
}

export function useMatchInvoice() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: ({ id, ...body }: { id: string } & MatchInvoiceBody) =>
      invoiceService.match(id, body),
    // Matching an invoice to an AGREEMENT also mutates that agreement: a
    // recurring match claims a scheduled period (crud/agreement_schedule.py
    // claim_next_period marks the row `received` and stamps the invoice on it),
    // and every match moves the agreement's consumed total. Neither of those
    // lives under ['invoices'].
    //
    // Under the multi-tab shell the agreement page stays mounted in its own
    // tab, so nothing refetched it: the user matched an invoice, went back to
    // the agreement, and saw all six periods still "Pending" — while the
    // database had period 1 `received` and holding that very invoice. The data
    // was right and the screen was a lie.
    //
    // `data.agreement_id` comes off the RESPONSE, not the request: the request
    // may carry agreement_id, but it may also be a PO match (nothing to do
    // here) or a re-match that moved the invoice off an agreement.
    onSuccess: async (data, { id }) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['invoices'] }),
        queryClient.invalidateQueries({ queryKey: ['invoices', id] }),
        queryClient.invalidateQueries({ queryKey: ['tasks'] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
        ...(data.agreement_id
          ? [
              queryClient.invalidateQueries({ queryKey: ['agreements', data.agreement_id, 'schedule'] }),
              queryClient.invalidateQueries({ queryKey: ['agreements', data.agreement_id] }),
            ]
          : []),
      ])
    },
  })
}

export function useDeleteInvoice() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: (id: string) => invoiceService.delete(id),
    onSuccess: (_data, id) => {
      queryClient.invalidateQueries({ queryKey: ['invoices'] })
      queryClient.removeQueries({ queryKey: ['invoices', id] })
      queryClient.invalidateQueries({ queryKey: ['tasks'] })
      queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    },
  })
}

// Task 7/8: full-override receipt mounting. onSuccess awaits both
// invalidations — TanStack Query v5's invalidateQueries only SCHEDULES a
// background refetch; without awaiting, the caller's own onSuccess (which
// closes an edit affordance / reads freshly-invalidated data) can run before
// the refetch lands, rendering one frame of stale receipt_ids.
export function useSetInvoiceReceipts() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: ({ id, ...body }: { id: string } & SetReceiptsBody) =>
      invoiceService.setReceipts(id, body),
    onSuccess: async (data, { id }) => {
      await Promise.all([
        // Fix-round 1 (Minor 2): ['invoices', id] and ['invoices', id, 'agreements']
        // don't prefix-match the list view's key (['invoices', filters]) — its
        // second element is a filters object, not this invoice's id, so without
        // this broader invalidation the Unmatched Queue / invoice list kept
        // showing the pre-mutation receipt_ids/legacy_settlement after a save.
        // A single ['invoices'] entry prefix-matches everything under it,
        // including the two more specific keys below, but they're left in
        // place for clarity about exactly what this mutation is known to affect.
        queryClient.invalidateQueries({ queryKey: ['invoices'] }),
        queryClient.invalidateQueries({ queryKey: ['invoices', id] }),
        queryClient.invalidateQueries({ queryKey: ['invoices', id, 'agreements'] }),
        // Whole-branch review (M1): this mutation flips agreement_receipts
        // rows between `open` and `reconciled` server-side
        // (crud/invoice.py set_receipts → agreement_receipt.claim/release),
        // so the two receipt-side caches are stale the moment it returns.
        // The reverse direction (useVoidReceiptAny / useApReviewReceiptAny in
        // hooks/useAgreementReceipts.ts) already invalidates both; only this
        // direction was one-way. Under the multi-tab shell, /receipts open
        // beside an invoice showed a just-claimed receipt as `open` with its
        // Void button live — clicking it 409s.
        //
        // agreement_id comes off the mutation RESULT, not the variables:
        // the request body carries only receipt ids, and the response is the
        // updated invoice (services/invoices.ts ApiInvoice.agreement_id). No
        // bare ['agreements'] invalidate — that prefix-matches every
        // agreement's data app-wide (see useCreateReceipt's comment).
        queryClient.invalidateQueries({ queryKey: ['agreement-receipts'] }),
        ...(data.agreement_id
          ? [queryClient.invalidateQueries({ queryKey: ['agreements', data.agreement_id, 'receipts'] })]
          : []),
      ])
    },
  })
}

// Task 7/8: explicit "no receipt evidence" declaration. Same await-before-
// onSuccess reasoning as useSetInvoiceReceipts above.
// Assigning the billing period changes the invoice AND consumes a schedule
// row, so both the invoice views and the agreement's schedule have to refresh —
// the agreement detail page renders that schedule, and a period left showing
// "pending" after it has been claimed is the same class of lie the receipt
// views were fixed for.
export function useAssignBillingPeriod() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: ({ id, schedule_id }: { id: string; schedule_id: string }) =>
      invoiceService.assignBillingPeriod(id, schedule_id),
    onSuccess: async (data, { id }) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['invoices'] }),
        queryClient.invalidateQueries({ queryKey: ['invoices', id] }),
        queryClient.invalidateQueries({ queryKey: ['tasks'] }),
        ...(data.agreement_id
          ? [queryClient.invalidateQueries({ queryKey: ['agreements', data.agreement_id, 'schedule'] })]
          : []),
      ])
    },
  })
}

export function useSettleWithoutReceipt() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: ({ id, reason }: { id: string; reason: string }) =>
      invoiceService.settleWithoutReceipt(id, reason),
    onSuccess: async (data, { id }) => {
      await Promise.all([
        // Fix-round 1 (Minor 2): ['invoices', id] and ['invoices', id, 'agreements']
        // don't prefix-match the list view's key (['invoices', filters]) — its
        // second element is a filters object, not this invoice's id, so without
        // this broader invalidation the Unmatched Queue / invoice list kept
        // showing the pre-mutation receipt_ids/legacy_settlement after a save.
        // A single ['invoices'] entry prefix-matches everything under it,
        // including the two more specific keys below, but they're left in
        // place for clarity about exactly what this mutation is known to affect.
        queryClient.invalidateQueries({ queryKey: ['invoices'] }),
        queryClient.invalidateQueries({ queryKey: ['invoices', id] }),
        queryClient.invalidateQueries({ queryKey: ['invoices', id, 'agreements'] }),
        // Whole-branch review (M1): declaring "no receipt evidence" RELEASES
        // every receipt this invoice currently holds back to `open`
        // (crud/invoice.py settle_without_receipt →
        // _release_agreement_evidence), so the two receipt-side caches are
        // stale the moment it returns.
        // The reverse direction (useVoidReceiptAny / useApReviewReceiptAny in
        // hooks/useAgreementReceipts.ts) already invalidates both; only this
        // direction was one-way. Under the multi-tab shell, /receipts open
        // beside an invoice showed a just-claimed receipt as `open` with its
        // Void button live — clicking it 409s.
        //
        // agreement_id comes off the mutation RESULT, not the variables:
        // the request body carries only receipt ids, and the response is the
        // updated invoice (services/invoices.ts ApiInvoice.agreement_id). No
        // bare ['agreements'] invalidate — that prefix-matches every
        // agreement's data app-wide (see useCreateReceipt's comment).
        queryClient.invalidateQueries({ queryKey: ['agreement-receipts'] }),
        ...(data.agreement_id
          ? [queryClient.invalidateQueries({ queryKey: ['agreements', data.agreement_id, 'receipts'] })]
          : []),
      ])
    },
  })
}

export function useResolveException() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: ({
      id,
      resolution,
      note,
    }: {
      id: string
      resolution: 'accepted' | 'credit_note_requested'
      note?: string
    }) => invoiceService.resolveException(id, resolution, note),
    onSuccess: (_data, { id }) => {
      queryClient.invalidateQueries({ queryKey: ['invoices'] })
      queryClient.invalidateQueries({ queryKey: ['invoices', id] })
      queryClient.invalidateQueries({ queryKey: ['tasks'] })
    },
  })
}
