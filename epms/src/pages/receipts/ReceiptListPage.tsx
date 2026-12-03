import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { Search, Receipt, Plus, CheckCircle2, XCircle, Trash2, Paperclip, AlertTriangle, ExternalLink } from 'lucide-react'
import { ChipGroup, Input, Select, SortTh, TBody, THead, Table, Td, Th, Tr, sortParams, type Sort, useSort, Badge, Card, buttonVariants, ClampText } from '@uniops/shell'
import { Button } from '@/components/ui/button'
import { StatusBadge, statusLabel } from '@/components/ui/badge'
import { Pagination } from '@/components/ui/Pagination'
import { cn, formatAmount, formatDate } from '@/lib/utils'
import { useAuthStore } from '@/stores/auth.store'
import { useRolePermissions } from '@/hooks/useConfig'
import { useAllReceipts, useVoidReceiptAny, useApReviewReceiptAny } from '@/hooks/useAgreementReceipts'
import { useUserDirectory } from '@/hooks/useUsers'
import { VOIDABLE_STATUSES } from '@/components/agreements/ReceiptTable'
import { RejectReceiptDialog } from '@/components/agreements/RejectReceiptDialog'
import { useConfirmDialog } from '@/components/ui/ConfirmDialog'
import { errorMessage } from '@/lib/submitFailure'
import { receiptTotal, RECEIPT_TYPE_LABELS } from '@/services/agreementReceipts'
import type { ApiReceiptWithAgreement, ReceiptStatus, ReceiptType } from '@/services/agreementReceipts'
import type { DocumentStatus } from '@/types'

// ─── Filters ─────────────────────────────────────────────────────────────────

// The VALUES here are the `status` query param this page sends to
// GET /agreement-receipts (crud/agreement_receipt.py list_all filters on it
// verbatim) and are also what `VOIDABLE_STATUSES` / StatusBadge below key off
// — never touch them. Only the WORDS are derived, via badge.tsx's
// statusLabel(), which reads the same STATUS_CONFIG the rows' own StatusBadge
// renders from. This list used to spell the labels out by hand, so the same
// status could be called one thing in this dropdown and another on the row two
// lines below it — which is exactly what nearly happened when 'Voided' became
// 'Removed'. Same shape TYPE_FILTERS below already uses for RECEIPT_TYPE_LABELS.
//
// 'all' is deliberately NOT in this array and keeps its own literal: it is a
// sentinel meaning "send no status param", not a status, and statusLabel('all')
// would fall through to its raw-value fallback and render "all".
const STATUS_FILTER_VALUES: ReceiptStatus[] = [
  'pending_ap_review', 'open', 'reconciled', 'rejected', 'voided',
]

const STATUS_FILTERS: { value: ReceiptStatus | 'all'; label: string }[] = [
  { value: 'all', label: 'All' },
  ...STATUS_FILTER_VALUES.map((value) => ({ value, label: statusLabel(value) })),
]

const TYPE_FILTERS: { value: ReceiptType | 'all'; label: string }[] = [
  { value: 'all',           label: 'All Types' },
  { value: 'counter_slip',  label: RECEIPT_TYPE_LABELS.counter_slip },
  { value: 'delivery',      label: RECEIPT_TYPE_LABELS.delivery },
  { value: 'service',       label: RECEIPT_TYPE_LABELS.service },
]

// GET /agreement-receipts sort keys (epms-api crud/agreement_receipt.py SORTABLE).
type SortField =
  | 'receipt_date' | 'receipt_type' | 'receipt_ref' | 'vendor_name' | 'agreement_number'
  | 'total_amount' | 'received_by_name' | 'status' | 'attachment_count' | 'invoice_ref'

// ─── Page ─────────────────────────────────────────────────────────────────────

export default function ReceiptListPage() {
  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<ReceiptStatus | 'all'>('all')
  const [typeFilter, setTypeFilter] = useState<ReceiptType | 'all'>('all')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  // Paged by the API, so the API sorts; a new order starts again at page 1.
  const [sort, onSort] = useSort<SortField>(null, () => setPage(1))

  const { data, isLoading } = useAllReceipts({
    search: search || undefined,
    status: statusFilter !== 'all' ? statusFilter : undefined,
    receipt_type: typeFilter !== 'all' ? typeFilter : undefined,
    ...sortParams(sort),
    page,
    page_size: pageSize,
  })
  const receipts = data?.items ?? []
  const total = data?.total ?? 0

  // Resolves received_by (a bare user UUID on the wire) into a display name.
  // useUserDirectory(), NOT useUsers() — GET /users/directory is open to any
  // authenticated caller; GET /users is system_admin-only and would 403 for
  // everyone else who can reach this page via epms.agreement.read.
  const { data: directory } = useUserDirectory()
  const userNames = useMemo(() => {
    const map = new Map<string, string>()
    for (const u of directory?.items ?? []) map.set(u.id, u.full_name)
    return map
  }, [directory])

  // Same two permission keys AgreementDetailPage used to gate the (now-removed)
  // inline entry form and the ReceiptTable's write props — Task 10 fix round 1
  // moves the actual Void/AP-review UI here, since ReceiptTable's only call
  // site is readOnly now and this cross-agreement list is otherwise the only
  // page that can reach every receipt regardless of which agreement it's on.
  const { user } = useAuthStore()
  const perms = useRolePermissions().data?.permissions
  const canRecordReceipt = user?.role === 'system_admin' || !!perms?.['epms.agreement.receipt.write']
  const canApReview = user?.role === 'system_admin' || !!perms?.['epms.invoice.match']

  const voidReceipt = useVoidReceiptAny()
  const apReview = useApReviewReceiptAny()
  // Mirrors ReceiptTable's pendingRowId convention — see that file's comment:
  // both mutations are single shared objects, so isPending alone can't say
  // WHICH row (or which of Approve/Reject) is mid-flight without this.
  const [pendingVoidId, setPendingVoidId] = useState<string | null>(null)
  const [pendingReviewKey, setPendingReviewKey] = useState<string | null>(null)

  const confirmDlg = useConfirmDialog()
  const handleVoid = (agreementId: string, receiptId: string, receiptRef: string | null) => {
    // Asked in-page; a refusal shows in the dialog (both were browser pop-ups).
    confirmDlg.ask({
      title: 'Remove Receipt',
      subtitle: receiptRef ?? '(no reference #)',
      message: `Remove receipt ${receiptRef ?? '(no reference #)'}? This cannot be undone.`,
      confirmLabel: 'Remove',
      failureFallback: 'Failed to remove receipt',
      onConfirm: async () => {
        setPendingVoidId(receiptId)
        try { await voidReceipt.mutateAsync({ agreementId, receiptId }) } finally { setPendingVoidId(null) }
      },
    })
  }

  // Reject has no way back: crud/agreement_receipt.py writes status =
  // "rejected", which is in RETIRED (not EDITABLE, not VOIDABLE), and
  // ap_review only accepts FROM pending_ap_review — there is no endpoint
  // that can move a rejected receipt anywhere else. Approve and Reject sit
  // 8px apart in the same row (fix round 2, Important): a mis-click here is
  // not "undo available", it's "re-key the whole receipt from scratch".
  // So Reject asks first — in-page, not the browser's confirm() (ISS-0115).
  const [rejectTarget, setRejectTarget] = useState<{ agreementId: string; receiptId: string; label: string } | null>(null)

  const handleReview = (agreementId: string, receiptId: string, action: 'approve' | 'reject') => {
    setPendingReviewKey(`${receiptId}:${action}`)
    apReview.reset()
    apReview.mutate({ agreementId, receiptId, action }, { onSettled: () => setPendingReviewKey(null) })
  }

  return (
    <div className="flex flex-col gap-6">
      {/* Page header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-fg">Agreement Receipts</h1>
          <p className="mt-1 text-sm text-fg-muted">
            Counter slips, delivery notes, and service sign-offs recorded against house-account agreements
          </p>
        </div>
        {canRecordReceipt && (
          <Link to="/receipts/new">
            <Button className="gap-2">
              <Plus className="h-4 w-4" />
              New Receipt
            </Button>
          </Link>
        )}
      </div>

      {/* A refused Approve / Reject (was a browser alert). */}
      {apReview.isError && (
        <p role="alert" className="rounded-lg border border-danger-line bg-danger-soft px-3 py-2 text-sm text-danger-fg">
          {errorMessage(apReview.error, 'Failed to record AP review')}
        </p>
      )}

      {/* Filters */}
      <Card className="p-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:gap-4">
        <div className="relative flex-1 min-w-0">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-fg-muted" />
          <Input inputSize="sm"
            type="text"
            placeholder="Search by reference # or agreement #..."
            value={search}
            onChange={(e) => { setSearch(e.target.value); setPage(1) }}
            className="w-full pl-9 pr-3"
          />
        </div>
        <Select selectSize="sm"
          value={typeFilter}
          onChange={(e) => { setTypeFilter(e.target.value as ReceiptType | 'all'); setPage(1) }}
         
        >
          {TYPE_FILTERS.map((f) => (
            <option key={f.value} value={f.value}>{f.label}</option>
          ))}
        </Select>
        <div className="flex flex-wrap gap-1.5">
          <ChipGroup label="Status" items={STATUS_FILTERS.map((f) => ({ key: f.value, label: f.label }))} value={statusFilter} onChange={(k) => { setStatusFilter(k as typeof statusFilter); setPage(1) }} />
        </div>
      </Card>

      {/* Table (ISS-0322). Ten columns: at the usual desktop width (1920 at
          125%) they fit the card once the cells are a little tighter, the
          photo / proof note sits under Status and a long vendor name wraps
          to two lines instead of being cut. On a narrower window the table scrolls
          sideways inside the card with Actions pinned on the right, so
          Approve / Reject / Remove / Open stay in reach (before, the card
          cut them off). The rules live in the shell (<Table fit>, pin="end",
          <ClampText>) so every wide list follows the same ones. */}
      <Card className="overflow-x-auto">
        {isLoading || receipts.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-20 text-center">
            <Receipt className="h-10 w-10 text-fg-faint mb-3" />
            <p className="text-sm font-medium text-fg-muted">
              {isLoading ? 'Loading…' : 'No agreement receipts found'}
            </p>
            {!isLoading && <p className="text-xs text-fg-muted mt-1">Try adjusting your filters</p>}
          </div>
        ) : (
          <Table fit>
            <THead>
              <Tr className="bg-surface-subtle">
                <SortHead label="Date" sortKey="receipt_date" sort={sort} onSort={onSort} />
                <SortHead label="Type" sortKey="receipt_type" sort={sort} onSort={onSort} />
                <SortHead label="Reference #" sortKey="receipt_ref" sort={sort} onSort={onSort} />
                {/* Task 13: the merchant printed ON the slip, which is NOT
                    necessarily the vendor the house account is with. Showing
                    the agreement's own vendor here would have been free and
                    useless — it can never differ from the account it belongs
                    to, so it could never expose the mis-posting this column
                    exists to expose (shop A's slip charged to shop B's
                    account). */}
                <SortHead label="Vendor on Receipt" sortKey="vendor_name" sort={sort} onSort={onSort} />
                <SortHead label="Agreement" sortKey="agreement_number" sort={sort} onSort={onSort} />
                <SortHead label="Amount" sortKey="total_amount" sort={sort} onSort={onSort} align="right" />
                <SortHead label="Received By" sortKey="received_by_name" sort={sort} onSort={onSort} />
                <SortHead label="Status" sortKey="status" sort={sort} onSort={onSort} />
                <SortHead label="Linked Invoice" sortKey="invoice_ref" sort={sort} onSort={onSort} />
                <Th pin="end">Actions</Th>
              </Tr>
            </THead>
            <TBody>
              {receipts.map((receipt) => {
                const canVoid = canRecordReceipt && VOIDABLE_STATUSES.has(receipt.status)
                const canReview = canApReview && receipt.status === 'pending_ap_review'
                return (
                  <ReceiptRow
                    key={receipt.id}
                    receipt={receipt}
                    receivedByName={userNames.get(receipt.received_by)}
                    canVoid={canVoid}
                    canReview={canReview}
                    voidPending={voidReceipt.isPending && pendingVoidId === receipt.id}
                    approvePending={apReview.isPending && pendingReviewKey === `${receipt.id}:approve`}
                    rejectPending={apReview.isPending && pendingReviewKey === `${receipt.id}:reject`}
                    anyVoidPending={voidReceipt.isPending}
                    anyReviewPending={apReview.isPending}
                    onVoid={() => handleVoid(receipt.agreement_id, receipt.id, receipt.receipt_ref)}
                    onApprove={() => handleReview(receipt.agreement_id, receipt.id, 'approve')}
                    onReject={() => setRejectTarget({
                      agreementId: receipt.agreement_id,
                      receiptId: receipt.id,
                      label: `${receipt.receipt_ref ?? '(no reference #)'} · ${receipt.agreement_number}`,
                    })}
                  />
                )
              })}
            </TBody>
          </Table>
        )}
      </Card>

      <Card>
        <Pagination page={page} pageSize={pageSize} total={total} onPageChange={setPage} onPageSizeChange={(s) => { setPageSize(s); setPage(1) }} />
      </Card>

      {confirmDlg.dialog}
      {rejectTarget && (
        <RejectReceiptDialog
          receiptLabel={rejectTarget.label}
          onClose={() => setRejectTarget(null)}
          onConfirm={() => {
            handleReview(rejectTarget.agreementId, rejectTarget.receiptId, 'reject')
            setRejectTarget(null)
          }}
        />
      )}
    </div>
  )
}

// ─── Sub-components ───────────────────────────────────────────────────────────

function SortHead({ label, sortKey, sort, onSort, align = 'left' }: {
  label: string
  sortKey: SortField
  sort: Sort<SortField> | null
  onSort: (key: SortField) => void
  align?: 'left' | 'right'
}) {
  return (
    <SortTh
      label={label} sortKey={sortKey} sort={sort} onSort={onSort} align={align}
      className={cn(
        'py-3 text-xs font-semibold text-fg-muted',
        align === 'right' ? 'text-right' : 'text-left'
      )}
    />
  )
}


function ReceiptRow({
  receipt, receivedByName, canVoid, canReview,
  voidPending, approvePending, rejectPending, anyVoidPending, anyReviewPending,
  onVoid, onApprove, onReject,
}: {
  receipt: ApiReceiptWithAgreement
  receivedByName?: string
  canVoid: boolean
  canReview: boolean
  voidPending: boolean
  approvePending: boolean
  rejectPending: boolean
  anyVoidPending: boolean
  anyReviewPending: boolean
  onVoid: () => void
  onApprove: () => void
  onReject: () => void
}) {
  // Whole-branch review (I2): a pending_ap_review row gets a second, full-width
  // sub-row carrying missing_receipt_reason. Deliberately always-visible rather
  // than a collapsible/expandable table — the reviewer must not have to
  // discover that there is something to click to learn why this row is in
  // their queue, and no other row type has anything to show there.
  const showReason = receipt.status === 'pending_ap_review'
  const hasPhoto = receipt.attachment_count > 0
  return (
    <>
    <Tr className={cn(
      'group bg-surface hover:bg-primary-50/60 transition-colors',
      showReason ? 'border-b-0' : 'border-b border-line-subtle',
    )}>
      <Td className="text-fg-secondary whitespace-nowrap">{formatDate(receipt.receipt_date)}</Td>
      <Td className="text-fg-secondary">{RECEIPT_TYPE_LABELS[receipt.receipt_type]}</Td>
      <Td>
        {/* The way into the receipt itself (Task 12) — until this existed the
            only link on a row was the parent AGREEMENT's, so a recorder who
            needed to fix a receipt, add its photo, or just read its notes had
            nowhere to click. receipt_ref is optional, so the link text falls
            back to a label rather than disappearing: a row with no reference #
            must still be reachable, and it is exactly the kind of row (no
            paper slip) most likely to need editing. */}
        <Link
          to={`/receipts/${receipt.id}`}
          className={cn(
            'text-primary-600 hover:underline font-mono text-xs',
            !receipt.receipt_ref && 'italic text-fg-muted',
          )}
        >
          {receipt.receipt_ref ?? 'No reference #'}
        </Link>
      </Td>
      <Td>
        {receipt.vendor_name ? (
          <span className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-fg-secondary">
            <ClampText className="max-w-[9rem]">{receipt.vendor_name}</ClampText>
            {/* Bound to the vendor master, or just the text off the slip? The
                verdict beside it means different things in the two cases (an
                id comparison vs a spelling comparison), so the reader has to
                be able to tell which one they are looking at. Muted grey and
                NOT an error colour: a one-off counter merchant with no
                master-data row is the normal case, and dressing it as a fault
                would train people to ignore the amber badge that isn't. */}
            {!receipt.vendor_matched && (
              <Badge size="sm"
                title={`"${receipt.vendor_name}" is the text recorded from the receipt — it isn't linked to a vendor in the vendor list, so the check against agreement ${receipt.agreement_number} compares names, not records.`}
              >
                Text only
              </Badge>
            )}
            {/* A REMINDER, not an error — hence a badge on this one cell and
                deliberately NOT a red row: a slip from another trading name of
                the same group is a perfectly legal receipt. The title names
                both merchants, because "mismatch" on its own tells the reader
                nothing they can act on. The verdict itself is the server's
                (vendor_mismatch) — never recomputed here. */}
            {receipt.vendor_mismatch && (
              <Badge variant="warning" size="sm"
                title={`This receipt is from "${receipt.vendor_name}", but agreement ${receipt.agreement_number} is with "${receipt.agreement_vendor_name}". Check it was charged to the right house account.`}
              >
                <AlertTriangle className="h-3 w-3" />
                Different vendor
              </Badge>
            )}
          </span>
        ) : (
          // Blank is not a problem to flag: OCR returns nothing when the slip
          // header is illegible, and a blank vendor is never a mismatch.
          <span className="text-fg-faint">—</span>
        )}
      </Td>
      <Td>
        {/* Never a bare agreement_id UUID — the parent agreement's human number,
            linking through to its detail page. */}
        <Link to={`/agreements/${receipt.agreement_id}`} className="text-primary-600 hover:underline font-mono text-xs whitespace-nowrap">
          {receipt.agreement_number}
        </Link>
      </Td>
      <Td align="right" className="font-mono text-xs text-fg-secondary ">
        {/* This list spans multiple agreements, which can each be a
            different currency (fix round 1, Critical) — must use THIS row's
            own currency, never a hardcoded one. */}
        {/* Amount-less by design on a delivery note / service sign-off
            (ag09) — an em-dash rather than a CA$0.00 that was never on the
            document. */}
        {receiptTotal(receipt) === null
          ? <span className="text-fg-muted">—</span>
          : formatAmount(receiptTotal(receipt)!, receipt.currency)}
      </Td>
      <Td className="text-fg-secondary">{receivedByName ?? '—'}</Td>
      {/* Whole-branch review (I2): AP approves/rejects from THIS page and
          nowhere else, so the two facts that decision rests on have to be on
          it — whether a photo was ever attached (under the status) and, for a
          pending_ap_review row, the reason it was routed here (the sub-row
          below). The photo note was its own Evidence column until ISS-0322:
          under the status the table fits the card with one-line headers. */}
      <Td>
        <div className="flex flex-col items-start gap-1">
          <StatusBadge status={receipt.status as DocumentStatus} />
          {hasPhoto ? (
            <span className="inline-flex items-center gap-1 text-xs text-fg-secondary" title={`${receipt.attachment_count} file(s) attached`}>
              <Paperclip className="h-3.5 w-3.5" />
              {receipt.attachment_count}
            </span>
          ) : (
            // Not a neutral dash: "no photo" is the condition that sends a
            // receipt to AP review in the first place, and on an already-open
            // or reconciled row it is what a reviewer needs to notice.
            <span className="inline-flex items-center gap-1 text-xs font-medium text-warning-fg" title="No photo or proof file attached to this receipt">
              <AlertTriangle className="h-3.5 w-3.5" />
              No photo
            </span>
          )}
        </div>
      </Td>
      <Td>
        {receipt.invoice_id ? (
          <Link to={`/invoices/${receipt.invoice_id}`} className="text-primary-600 hover:underline font-mono text-xs whitespace-nowrap">
            {/* Never a bare UUID (fix round 1, Important 2) — fall back to a
                short id slice only when the server has no invoice_ref yet,
                same x_number ?? x_id.slice(0, 8) convention as
                InvoiceDetailPage.tsx's PO/agreement references. */}
            {receipt.invoice_ref ?? receipt.invoice_id.slice(0, 8)}
          </Link>
        ) : (
          <span className="text-fg-faint">—</span>
        )}
      </Td>
      {/* With a reason line under the row, the actions cell runs down beside
          it too, so the line reads as part of this receipt (ISS-0322). */}
      <Td pin="end" className="group-hover:bg-primary-50" rowSpan={showReason ? 2 : 1}>
        {/* One column of equal-width actions, icons and labels lined up on the
            left; Open is a quiet button of the same size so it lines up with
            them instead of floating as a bare link (ISS-0322). */}
        <div className="flex w-[6.5rem] flex-col items-stretch gap-1.5">
          {/* Void and Approve/Reject are two independent mutations sharing no
              lock — Task 10 fix round 2 (Minor): without this, mid-flight
              Void and mid-flight Approve/Reject could both be clicked on the
              same row. Neither ordering corrupts anything (a losing request
              just 409s or lands on a state its own button still permits), but
              disabling every button in this cell while EITHER mutation is in
              flight removes the race entirely rather than relying on that
              analysis holding up under future changes. */}
          {canReview && (
            <>
              <Button size="sm" variant="success-outline" onClick={onApprove} disabled={anyReviewPending || anyVoidPending} className="justify-start">
                <CheckCircle2 className="h-3.5 w-3.5" />
                {approvePending ? 'Working…' : 'Approve'}
              </Button>
              <Button size="sm" variant="secondary" onClick={onReject} disabled={anyReviewPending || anyVoidPending} className="justify-start">
                <XCircle className="h-3.5 w-3.5" />
                {rejectPending ? 'Working…' : 'Reject'}
              </Button>
            </>
          )}
          {canVoid && (
            <Button
              size="sm"
              variant="secondary"
              onClick={onVoid}
              disabled={anyVoidPending || anyReviewPending}
              className="justify-start text-danger-fg hover:text-danger-800"
            >
              <Trash2 className="h-3.5 w-3.5" />
              {voidPending ? 'Working…' : 'Remove'}
            </Button>
          )}
          {/* Always present: a reader with neither write permission still needs
              a way in, and this cell is where every other row action lives. */}
          <Link to={`/receipts/${receipt.id}`} className={cn(buttonVariants({ variant: 'ghost', size: 'sm' }), 'justify-start')}>
            <ExternalLink className="h-3.5 w-3.5" />
            Open
          </Link>
        </div>
      </Td>
    </Tr>
    {showReason && (
      <Tr className="bg-warning-50/40 border-b border-line-subtle">
        {/* colSpan = the header's column count less Actions, whose cell
            spans this line from the row above: Date, Type, Reference #,
            Vendor on Receipt, Agreement, Amount, Received By, Status,
            Linked Invoice = 9. */}
        <Td colSpan={9} className="text-xs text-warning-fg">
          {/* The sub-row is as wide as the table; the text stays at the
              visible left edge while the table scrolls sideways (ISS-0322). */}
          <div className="sticky left-4 w-fit max-w-[min(100%,60rem)]">
          <span className="font-medium">Why this needs AP review: </span>
          {/* The reason is what create()/update() route a receipt to
              pending_ap_review on — a receipt can only get here by carrying
              one, so an empty reason means the row was moved by hand
              (Data Maintenance) and the reviewer must be told that rather
              than shown a blank. */}
          {receipt.missing_receipt_reason?.trim()
            ? receipt.missing_receipt_reason
            : <span className="italic">no reason was recorded on this receipt.</span>}
          </div>
        </Td>
      </Tr>
    )}
    </>
  )
}
