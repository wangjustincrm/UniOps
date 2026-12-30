import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight } from 'lucide-react'
import { cn } from '../lib/cn'
import { Select } from './controls'

const PAGE_SIZE_OPTIONS = [10, 20, 50, 100]

interface PaginationProps {
  page: number
  pageSize: number
  total: number
  onPageChange: (page: number) => void
  /** Leave out when the page size is fixed (e.g. set by the server): the
   *  "Per page" choice is then not shown. */
  onPageSizeChange?: (size: number) => void
  /** Plural noun after the count, e.g. "invoices" → "1–50 of 230 invoices". */
  noun?: string
  /** A page is loading: the page buttons are disabled. */
  busy?: boolean
  /** Replaces the outer spacing / divider (default: a table-card footer). */
  className?: string
}

/**
 * The one pager of every module (ISS-0350): count on the left, page buttons on
 * the right. A module does not write its own Prev / Next row (rules-guard
 * UI-PAG-001).
 */
export function Pagination({ page, pageSize, total, onPageChange, onPageSizeChange, noun, busy, className }: PaginationProps) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize))
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1
  const to = Math.min(page * pageSize, total)
  const n = (v: number) => v.toLocaleString('en-US')

  // Build page number array: always show first, last, current ± 1, with ellipsis
  const pages: (number | '...')[] = []
  if (totalPages <= 7) {
    for (let i = 1; i <= totalPages; i++) pages.push(i)
  } else {
    pages.push(1)
    if (page > 3) pages.push('...')
    for (let i = Math.max(2, page - 1); i <= Math.min(totalPages - 1, page + 1); i++) pages.push(i)
    if (page < totalPages - 2) pages.push('...')
    pages.push(totalPages)
  }

  return (
    <div className={cn('flex flex-col sm:flex-row items-center justify-between gap-3', className ?? 'border-t border-line px-4 py-3')}>
      {/* Left: count + per-page selector */}
      <div className="flex items-center gap-3 text-sm text-fg-muted">
        <span>
          {total === 0 ? 'No results' : `${n(from)}–${n(to)} of ${n(total)}${noun ? ` ${noun}` : ''}`}
        </span>
        {onPageSizeChange && (
          <div className="flex items-center gap-1.5">
            <span className="text-xs text-fg-muted">Per page:</span>
            {/* The Shell Select, so it opens the themed list like every other (ISS-0432). */}
            <Select
              selectSize="sm"
              narrow
              aria-label="Per page"
              value={pageSize}
              onChange={(e) => { onPageSizeChange(Number(e.target.value)); onPageChange(1) }}
            >
              {PAGE_SIZE_OPTIONS.map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
            </Select>
          </div>
        )}
      </div>

      {/* Right: page controls */}
      <div className="flex items-center gap-1">
        <PageBtn onClick={() => onPageChange(1)} disabled={busy || page === 1} title="First page">
          <ChevronsLeft className="h-3.5 w-3.5" />
        </PageBtn>
        <PageBtn onClick={() => onPageChange(page - 1)} disabled={busy || page === 1} title="Previous page">
          <ChevronLeft className="h-3.5 w-3.5" />
        </PageBtn>

        {pages.map((p, i) =>
          p === '...'
            ? <span key={`ellipsis-${i}`} className="px-1 text-xs text-fg-muted">…</span>
            : (
              <button
                type="button"
                key={p}
                onClick={() => onPageChange(p)}
                disabled={busy}
                aria-current={p === page ? 'page' : undefined}
                className={cn(
                  'flex h-7 w-7 items-center justify-center rounded text-xs font-medium transition-colors disabled:cursor-not-allowed',
                  p === page
                    ? 'bg-accent-fill text-fg-on-accent-fill'
                    : 'text-fg-secondary hover:bg-surface-sunken',
                )}
              >
                {p}
              </button>
            )
        )}

        <PageBtn onClick={() => onPageChange(page + 1)} disabled={busy || page >= totalPages} title="Next page">
          <ChevronRight className="h-3.5 w-3.5" />
        </PageBtn>
        <PageBtn onClick={() => onPageChange(totalPages)} disabled={busy || page >= totalPages} title="Last page">
          <ChevronsRight className="h-3.5 w-3.5" />
        </PageBtn>
      </div>
    </div>
  )
}

function PageBtn({ onClick, disabled, title, children }: {
  onClick: () => void
  disabled: boolean
  title: string
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      title={title}
      aria-label={title}
      className="flex h-7 w-7 items-center justify-center rounded text-fg-muted transition-colors hover:bg-surface-sunken disabled:cursor-not-allowed disabled:opacity-30"
    >
      {children}
    </button>
  )
}
