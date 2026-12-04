import { useEffect, useState } from 'react'
import { SortTh, useSort, Checkbox, Input, TBody, THead, Table, Td, Th, Tr, Button, formatMoney, ClampText, TableActions, TableScroll } from '@uniops/shell'
import type { EntitySchema } from '@/services/adminApi'
import { adminApi } from '@/services/adminApi'
import { useAdminList } from '@/hooks/useAdmin'
import { BulkDeleteConfirm } from './BulkDeleteConfirm'
import { cn, formatDate, formatDateTime } from '@/lib/utils'
import { codeLabel, humanizeCode } from '@/lib/labels'

// Column headers were the raw field names ("VENDOR_NAME", ISS-0183), then
// lower-case words ("vendor name"); now "Vendor Name", "PA Number" (ISS-0307).
const columnLabel = humanizeCode

// Code columns (status, type, document type, visit purpose, payment method,
// assigned role, …) hold stored codes ("in_review", "checked_in",
// "bank_transfer"); they are shown as words ("In Review", "On-Site",
// "Bank Transfer"), yes/no columns as Yes / No. Display only — the value is
// unchanged (ISS-0307; lib/labels.ts codeLabel).

// Money columns carry their currency before the number, from the row's own
// currency field: "CA$80.00", "US$1,200.00" (ISS-0307 money rule).
const MONEY_COLUMNS = new Set(['amount', 'total', 'total_amount', 'payment_amount'])

// ISO dates / timestamps print as YYYY-MMM-DD [HH:MM] (UI-DATE-002; was
// DD/MM/YYYY under UI-DATE-001, ISS-0183). Like every other screen, a
// timestamp with a zone is shown on the plant clock (Company Settings time
// zone, UI-DATE-003) — it used to stay in UTC with a "UTC" tag. Plain dates
// and zone-less wall-clock values are printed as written.
const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/
const ISO_TS = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:\d{2})?$/
function isDateCell(v: unknown): boolean {
  const s = String(v ?? '')
  return ISO_DATE.test(s) || ISO_TS.test(s)
}
// One word of at most 32 characters, e.g. "PO-2026-000123", "CRM-01".
function isShortToken(s: string): boolean {
  return s.length > 0 && s.length <= 32 && !/\s/.test(s)
}
function cellText(column: string, v: unknown, row: Record<string, unknown>, entity: string): string {
  if (MONEY_COLUMNS.has(column) && v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v))) {
    return formatMoney(v as number | string, typeof row.currency === 'string' ? row.currency : null)
  }
  const words = codeLabel(column, v, entity)
  if (words !== null) return words
  const s = String(v ?? '')
  const d = ISO_DATE.exec(s)
  if (d) return formatDate(s)
  if (ISO_TS.test(s)) return formatDateTime(s)
  return s
}

interface Props {
  schema: EntitySchema
  onEdit: (record: Record<string, unknown>) => void
  onDelete: (record: Record<string, unknown>) => void
}

export function EntityTable({ schema, onEdit, onDelete }: Props) {
  const [page, setPage] = useState(1)
  const [search, setSearch] = useState('')
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [allMatching, setAllMatching] = useState(false) // true once "select all N matching" is used
  const [bulkOpen, setBulkOpen] = useState(false)
  const [loadingAll, setLoadingAll] = useState(false)
  // Server-sorted (the list pages): the API whitelists schema.sortable_columns.
  const [sort, onSort, setSort] = useSort<string>(null, () => setPage(1))
  useEffect(() => { setSort(null) }, [schema.key, setSort])
  const { data, isLoading } = useAdminList(schema.system, schema.key, page, search, sort)

  const cols = schema.list_columns
  const sortable = new Set(schema.sortable_columns ?? [])
  // VMS compliance records are edit-only (backend refuses delete with 409).
  const canDelete = schema.allow_delete !== false
  const totalPages = data ? Math.max(1, Math.ceil(data.total / 20)) : 1
  const pageIds = (data?.items ?? []).map((r) => String(r.id))
  const allPageSelected = pageIds.length > 0 && pageIds.every((id) => selected.has(id))

  // Reset selection whenever the result set changes (entity / page / search).
  useEffect(() => { setSelected(new Set()); setAllMatching(false) }, [schema.key, page, search, sort])

  const toggleRow = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id); else next.add(id)
      return next
    })

  const togglePage = () =>
    setSelected((prev) => {
      const next = new Set(prev)
      if (allPageSelected) pageIds.forEach((id) => next.delete(id))
      else pageIds.forEach((id) => next.add(id))
      return next
    })

  const selectAllMatching = async () => {
    setLoadingAll(true)
    try {
      const ids = await adminApi.allIds(schema.system, schema.key, search || undefined)
      setSelected(new Set(ids))
      setAllMatching(true)
    } finally {
      setLoadingAll(false)
    }
  }

  const clearSelection = () => { setSelected(new Set()); setAllMatching(false) }

  const total = data?.total ?? 0
  const showSelectAllMatching = allPageSelected && !allMatching && total > pageIds.length

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-3">
        <Input inputSize="sm"
          value={search}
          onChange={(e) => { setSearch(e.target.value); setPage(1) }}
          placeholder={`Search ${schema.label}…`}
          className="w-72"
        />
        {canDelete && selected.size > 0 && (
          <div className="flex items-center gap-2">
            <Button variant="danger" size="sm"
              onClick={() => setBulkOpen(true)}
             
            >
              Delete selected ({selected.size})
            </Button>
            <Button variant="link" onClick={clearSelection} className="text-sm text-fg-muted">Clear</Button>
          </div>
        )}
      </div>

      {canDelete && (showSelectAllMatching || allMatching) && (
        <div className="rounded-lg bg-warning-soft border border-warning-line px-3 py-2 text-xs text-warning-fg">
          {allMatching ? (
            <>All <strong>{selected.size}</strong> matching {schema.label} records are selected.</>
          ) : (
            <>
              All {pageIds.length} on this page selected.{' '}
              <Button variant="link" onClick={selectAllMatching} disabled={loadingAll}>
                {loadingAll ? 'Selecting…' : `Select all ${total} matching`}
              </Button>
            </>
          )}
        </div>
      )}

      <TableScroll scroll="x" bare className="rounded-xl border border-line">
        <Table fit density="compact">
          <THead>
            <Tr>
              {canDelete && (
                <Th className="w-10">
                  <Checkbox aria-label="Select all on page"
                    checked={allPageSelected} onChange={togglePage}
                    />
                </Th>
              )}
              {cols.map((c) => sortable.has(c) ? (
                <SortTh key={c} label={columnLabel(c)} sortKey={c} sort={sort} onSort={onSort}
                  />
              ) : (
                <Th key={c}>{columnLabel(c)}</Th>
              ))}
              <Th pin="end" />
            </Tr>
          </THead>
          <TBody>
            {isLoading && <Tr><Td align="center" colSpan={cols.length + (canDelete ? 2 : 1)} className="text-fg-muted">Loading…</Td></Tr>}
            {data?.items.map((row) => {
              const id = String(row.id)
              return (
                <Tr key={id} className={`border-t border-line-subtle ${selected.has(id) ? 'bg-primary-50/40' : ''}`}>
                  {canDelete && (
                    <Td>
                      <Checkbox aria-label="Select row"
                        checked={selected.has(id)} onChange={() => toggleRow(id)}
                        />
                    </Td>
                  )}
                  {cols.map((c) => {
                    // Dates (ISS-0306 point 7) and amounts stay on one line on every row;
                    // other text wraps to at most two lines, full text on hover (ISS-0322).
                    // Short single-word values (document numbers, codes) never wrap either (ISS-0324 point 5).
                    const text = cellText(c, row[c], row, `${schema.system}:${schema.key}`)
                    return isDateCell(row[c]) || MONEY_COLUMNS.has(c) || isShortToken(text)
                      ? <Td key={c} className="whitespace-nowrap text-fg">{text}</Td>
                      : <Td key={c} className="text-fg"><ClampText>{text}</ClampText></Td>
                  })}
                  <Td pin="end" align="right" className={cn('whitespace-nowrap', selected.has(id) && 'bg-primary-50')}>
                    {/* gap: the two links used to run together as "EditDelete" (ISS-0306 point 7). */}
                    <TableActions align="end" className="gap-3">
                      {schema.allow_edit !== false && (
                        <Button variant="link" onClick={() => onEdit(row)} className="text-xs">Edit</Button>
                      )}
                      {canDelete && (
                        <Button variant="link" onClick={() => onDelete(row)} className="text-xs text-danger-fg">Delete</Button>
                      )}
                    </TableActions>
                  </Td>
                </Tr>
              )
            })}
            {data && data.items.length === 0 && (
              <Tr><Td align="center" colSpan={cols.length + (canDelete ? 2 : 1)} className="text-fg-muted">No records</Td></Tr>
            )}
          </TBody>
        </Table>
      </TableScroll>

      <div className="flex items-center gap-3 text-sm">
        <Button variant="secondary" size="xs" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Prev</Button>
        <span>Page {page} / {totalPages} · {total} total</span>
        <Button variant="secondary" size="xs" disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)}>Next</Button>
      </div>

      {bulkOpen && (
        <BulkDeleteConfirm
          schema={schema}
          ids={Array.from(selected)}
          onClose={() => setBulkOpen(false)}
          onDone={clearSelection}
        />
      )}
    </div>
  )
}
