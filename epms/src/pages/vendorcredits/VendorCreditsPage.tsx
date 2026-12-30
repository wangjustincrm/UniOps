import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { AlertTriangle, Plus } from 'lucide-react'

import { useRolePermissions } from '@/hooks/useConfig'
import { useReviewVendorCredit, useVendorCredit, useVendorCredits } from '@/hooks/useVendorCredits'
import type { VendorCredit } from '@/services/vendorCredits'
import { useAuthStore } from '@/stores/auth.store'
import { canApproveVendorCredit } from '@/lib/documentActions'
import { formatAmount, formatDate } from '@/lib/utils'
import { RowAction, PageTitle, PageDescription, Alert, Button, Modal, Pagination, SortTh, TBody, THead, Table, Tabs, Td, Textarea, Th, Tr, sortParams, useSort, Badge, ClampText, TableActions, TableScroll, errorText, SearchInput } from '@uniops/shell'

type CreditSortKey =
  | 'credit_number' | 'vendor_name' | 'vendor_credit_number' | 'credit_date'
  | 'total_amount' | 'applied_amount' | 'remaining_amount' | 'po_number'

import { CreditDetailDrawer } from './CreditDetailDrawer'
import { ManualCreditModal } from './ManualCreditModal'

const TABS = [
  { key: 'pending_review', label: 'Pending Review' },
  { key: 'available',      label: 'Available' },
  { key: 'exhausted',      label: 'Exhausted' },
  { key: 'void',           label: 'Void' },
] as const

// Screen money format, "CA$1,234.00" (was "CAD 1,234.00"; ISS-0307).
const fmt = (v: string, ccy: string) => formatAmount(Number(v), ccy)

type TabKey = (typeof TABS)[number]['key']
const isTab = (k: string | null): k is TabKey => TABS.some((t) => t.key === k)

export function VendorCreditsPage() {
  // ?tab=available opens that tab (a link to it opened Pending Review, ISS-0455 A6).
  const [searchParams] = useSearchParams()
  const linkedTab = searchParams.get('tab')
  const [tab, setTab] = useState<TabKey>(isTab(linkedTab) ? linkedTab : 'pending_review')
  // One box for a vendor or a credit number, read by finance-api so it
  // searches every page, not just the one shown (ISS-0455 A6).
  const [search, setSearch] = useState('')
  const [q, setQ] = useState('')
  const [noteFor, setNoteFor] = useState<{ credit: VendorCredit; action: 'reject' | 'void' } | null>(null)
  const [note, setNote] = useState('')
  const [showManual, setShowManual] = useState(false)
  // Held as an id, not the row: after an Add file / review the list refetches
  // and the drawer should show the fresh row, or close once it leaves this tab.
  const [openId, setOpenId] = useState<string | null>(null)
  // The create response of a just-recorded manual credit, shown in the drawer
  // until the by-id fetch lands.
  const [createdCredit, setCreatedCredit] = useState<VendorCredit | null>(null)

  // Paged and sorted by finance-api (limit/offset + sort/dir); a tab or sort
  // change goes back to page 1.
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [sort, onSort] = useSort<CreditSortKey>(null, () => setPage(1))
  useEffect(() => {
    const t = setTimeout(() => { setQ(search.trim()); setPage(1) }, 300)
    return () => clearTimeout(t)
  }, [search])
  const { data, isLoading } = useVendorCredits(tab, { page, pageSize, ...sortParams(sort), ...(q ? { q } : {}) })
  const total = data?.total ?? 0
  // A review can move the last row of the last page to another tab.
  useEffect(() => {
    const last = Math.max(1, Math.ceil(total / pageSize))
    if (data && page > last) setPage(last)
  }, [data, total, page, pageSize])
  const review = useReviewVendorCredit()

  const user  = useAuthStore((s) => s.user)
  const perms = useRolePermissions().data?.permissions
  const canManage = user?.role === 'system_admin' || !!perms?.['epms.vendor_credit.manage']

  const rows = data?.items ?? []
  // The open credit is fetched by id, so it shows whatever page or sort is
  // active (a just-created credit need not be on the page in view). The row
  // from the current page is used when present. The drawer still closes once
  // the credit leaves this tab (approve / reject / void).
  const byId = useVendorCredit(openId, createdCredit).data
  const openCredit =
    rows.find((c) => c.id === openId)
    ?? (byId && byId.id === openId && byId.status === tab ? byId : null)

  // The single `review` mutation backs both the inline Approve buttons and the
  // note modal's Confirm button. Route its error to the right spot by looking
  // at which action the failed call was for.
  const approveError =
    review.isError && review.variables?.action === 'approve'
      ? errorText(review.error, 'Approve failed', (e) => e instanceof Error)
      : null

  return (
    <div>
      <div className="flex items-start justify-between gap-4">
        <div>
          <PageTitle>Vendor Credits</PageTitle>
          <PageDescription>
            Credit notes received from vendors. Approved credits are netted off the next payment to that vendor.
          </PageDescription>
        </div>
        <Button size="md" onClick={() => setShowManual(true)}
                title="For a credit the vendor confirmed by email but will not issue a credit note for"
                className="shrink-0">
          <Plus className="h-4 w-4" />
          Record Manual Credit
        </Button>
      </div>

      <div className="mt-4 flex flex-wrap items-end justify-between gap-3">
        <Tabs items={TABS.map((t) => ({ key: t.key, label: t.label }))} value={tab} onChange={(k) => { setTab(k as typeof tab); setPage(1) }} />
        <SearchInput className="w-full max-w-xs" placeholder="Search vendor or credit number…"
          aria-label="Search vendor or credit number" inputSize="sm"
          value={search} onChange={(e) => setSearch(e.target.value)} onClear={() => setSearch('')} />
      </div>

      {approveError && !openCredit && (
        <div className="mt-4 flex items-center gap-2 rounded-lg border border-danger-line bg-danger-soft px-3 py-2 text-xs text-danger-fg">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
          {approveError}
        </div>
      )}

      {isLoading ? (
        <p className="mt-6 text-sm text-fg-muted">Loading…</p>
      ) : rows.length === 0 ? (
        <p className="mt-6 text-sm text-fg-muted">{q ? 'No credits in this state match the search.' : 'No credits in this state.'}</p>
      ) : (
        // ISS-0322: scrolls sideways only on a narrow window; the actions stay pinned
        <TableScroll scroll="x" bare className="mt-4">
        <Table fit>
          <THead>
            <Tr>
              <SortTh label="Credit #" sortKey="credit_number" sort={sort} onSort={onSort} className="py-2" />
              <SortTh label="Vendor" sortKey="vendor_name" sort={sort} onSort={onSort} className="py-2" />
              <SortTh label="Vendor Doc #" sortKey="vendor_credit_number" sort={sort} onSort={onSort} className="py-2" />
              <SortTh label="Date" sortKey="credit_date" sort={sort} onSort={onSort} className="py-2" />
              <SortTh label="Original" sortKey="total_amount" sort={sort} onSort={onSort} align="right" className="py-2" />
              <SortTh label="Applied" sortKey="applied_amount" sort={sort} onSort={onSort} align="right" className="py-2" />
              <SortTh label="Remaining" sortKey="remaining_amount" sort={sort} onSort={onSort} align="right" className="py-2" />
              <SortTh label="PO" sortKey="po_number" sort={sort} onSort={onSort} className="py-2" />
              <Th pin="end" />
            </Tr>
          </THead>
          <TBody>
            {rows.map((c) => (
              <Tr key={c.id} onClick={() => setOpenId(c.id)}
                  className="cursor-pointer hover:bg-surface-subtle">
                <Td className="font-mono text-xs">
                  {c.credit_number}
                  {c.opening_balance && (
                    <Badge size="sm" className="ml-2">
                      Opening balance
                    </Badge>
                  )}
                  {c.source === 'manual' && (
                    <Badge variant="warning" size="sm" className="ml-2" title="No credit note issued — recorded from the vendor's email">
                      Manual
                    </Badge>
                  )}
                </Td>
                <Td><ClampText className="min-w-36 max-w-56">{c.vendor_name}</ClampText></Td>
                <Td className="font-mono text-xs">{c.vendor_credit_number}</Td>
                <Td>{formatDate(c.credit_date)}</Td>
                <Td align="right" className="font-mono">{fmt(c.total_amount, c.currency)}</Td>
                <Td align="right" className="font-mono">{fmt(c.applied_amount, c.currency)}</Td>
                {/* A voided credit can no longer be applied, so its Remaining
                    reads 0 (ISS-0189). Display only; the stored amount is kept. */}
                <Td align="right" className="font-mono font-semibold">{fmt(c.status === 'void' ? '0' : c.remaining_amount, c.currency)}</Td>
                <Td className="text-xs text-fg-muted">{c.po_number ?? '—'}</Td>
                <Td align="right" pin="end" className="whitespace-nowrap bg-canvas" onClick={(e) => e.stopPropagation()}>
                  <TableActions align="end">
                  {/* A manual credit's evidence is the attached email, so it is
                      reviewed in the drawer where that file can be opened. */}
                  {canManage && c.status === 'pending_review' && c.source === 'manual' && (
                    <RowAction action="view" onClick={() => { review.reset(); setOpenId(c.id) }}>Review</RowAction>
                  )}
                  {canManage && c.status === 'pending_review' && c.source !== 'manual' && (
                    <>
                      {/* ISS-0239: not offered to the person who recorded it. */}
                      {canApproveVendorCredit(c, user ?? {}, canManage) && (
                        <RowAction action="approve"
                          disabled={review.isPending}
                          onClick={() => review.mutate({ id: c.id, action: 'approve' })}>
                          Approve
                        </RowAction>
                      )}
                      <RowAction action="reject"
                        onClick={() => { review.reset(); setNoteFor({ credit: c, action: 'reject' }); setNote('') }}>
                        Reject
                      </RowAction>
                    </>
                  )}
                  {canManage && c.status === 'available' && Number(c.applied_amount) === 0 && (
                    <RowAction action="void"
                      onClick={() => { review.reset(); setNoteFor({ credit: c, action: 'void' }); setNote('') }}>
                      Void
                    </RowAction>
                  )}
                  </TableActions>
                </Td>
              </Tr>
            ))}
          </TBody>
        </Table>
        </TableScroll>
      )}
      {total > 0 && (
        <Pagination page={page} pageSize={pageSize} total={total} onPageChange={setPage}
                    onPageSizeChange={(s) => { setPageSize(s); setPage(1) }} />
      )}

      {showManual && (
        <ManualCreditModal
          onClose={() => setShowManual(false)}
          onCreated={(credit) => {
            setShowManual(false); setTab('pending_review'); setPage(1)
            setCreatedCredit(credit); setOpenId(credit.id)
          }}
        />
      )}

      {openCredit && (
        <CreditDetailDrawer
          credit={openCredit}
          canManage={canManage}
          canApprove={canApproveVendorCredit(openCredit, user ?? {}, canManage)}
          reviewPending={review.isPending}
          approveError={approveError}
          onClose={() => { setOpenId(null); review.reset() }}
          onApprove={() => review.mutate({ id: openCredit.id, action: 'approve' },
                                         { onSuccess: () => setOpenId(null) })}
          onReject={() => { review.reset(); setNoteFor({ credit: openCredit, action: 'reject' }); setNote('') }}
          onVoid={() => { review.reset(); setNoteFor({ credit: openCredit, action: 'void' }); setNote('') }}
        />
      )}

      {noteFor && (
        <Modal
          open
          onClose={() => setNoteFor(null)}
          // Closed only by its buttons, as before.
          closeOnEscape={false}
          size="sm"
          title={<>{noteFor.action === 'reject' ? 'Reject' : 'Void'} <span className="font-mono">{noteFor.credit.credit_number}</span></>}
          bodyClassName="flex flex-col gap-3"
          footer={<>
              <Button variant="secondary" size="sm"
                      onClick={() => setNoteFor(null)}>
                Cancel
              </Button>
              <Button variant="danger" size="sm"
               
                disabled={!note.trim() || review.isPending}
                onClick={() => {
                  review.mutate(
                    { id: noteFor.credit.id, action: noteFor.action, note: note.trim() },
                    { onSuccess: () => { setNoteFor(null); setOpenId(null) } },
                  )
                }}>
                Confirm
              </Button>
          </>}
        >
            <Textarea
              aria-label="Reason"
              rows={3} value={note} onChange={(e) => setNote(e.target.value)}
              placeholder="Reason (required)" />
            {review.isError && review.variables?.action === noteFor.action && (
              <Alert tone="danger">{errorText(review.error, `${noteFor.action === 'reject' ? 'Reject' : 'Void'} failed`, (e) => e instanceof Error)}
              </Alert>
            )}
        </Modal>
      )}
    </div>
  )
}
