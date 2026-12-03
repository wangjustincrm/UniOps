/**
 * NotificationsPage — /admin/notifications
 *
 * Filters: status, notif_type
 * Table: created_at, type, recipients (joined + truncated), status badge,
 *        retry_count, error (truncated w/ title), sent_at, Resend button
 *
 * Resend: disabled while in flight; row refreshes after success.
 * Banner warns that resend duplicates emails for already-sent logs.
 */
import { useState } from 'react'
import { SortTh, useSort, sortParams, Input, Select, TBody, THead, Table, Td, Th, Tr, Button, Badge, type BadgeTone, Card, ClampText, TableScroll } from '@uniops/shell'
import {
  Loader2,
  AlertCircle,
  X as XIcon,
  Info,
  RefreshCw,
} from 'lucide-react'
import { cn, formatDateTime } from '@/lib/utils'
import {
  useAdminNotifications,
  useAdminResendNotification,
} from '@/services/api'
import type { NotificationLogOut } from '@/lib/types'

// ── Helpers ───────────────────────────────────────────────────────────────────

const STATUS_TONE: Record<string, BadgeTone> = {
  sent:     'success',
  pending:  'warning',
  failed:   'danger',
  retrying: 'warning',
}

const TYPE_LABELS: Record<string, string> = {
  cancelled_occ: 'cancelled occurrence',
}

function NotifStatusBadge({ status }: { status: string }) {
  const tone = STATUS_TONE[status] ?? 'neutral'
  const label = status.charAt(0).toUpperCase() + status.slice(1)
  return (
    <Badge variant={tone}>
      {label}
    </Badge>
  )
}

function truncateRecipients(recipients: string[], maxLen = 40): { display: string; full: string } {
  const full = Array.isArray(recipients) ? recipients.join(', ') : String(recipients)
  return { display: full.length > maxLen ? full.slice(0, maxLen) + '…' : full, full }
}

// ── Row ───────────────────────────────────────────────────────────────────────

interface RowProps {
  log: NotificationLogOut
  resendingId: string | null
  onResend: (id: string) => void
}

function NotifRow({ log, resendingId, onResend }: RowProps) {
  // ISS-0322: recipients and error wrap to two lines (full text on hover)
  // instead of being cut to a fixed number of characters.
  const { full: recipFull } = truncateRecipients(log.recipients)
  const isResending = resendingId === log.id
  const typeFmt = TYPE_LABELS[log.notif_type] ?? log.notif_type.replace(/_/g, ' ')

  const tdCls = 'py-3 text-sm'

  return (
    <Tr className="group hover:bg-surface-subtle transition-colors">
      <Td className={cn(tdCls, 'text-fg-muted whitespace-nowrap text-xs')}>{formatDateTime(log.created_at)}</Td>
      <Td className={cn(tdCls, 'text-fg-secondary')}><ClampText>{typeFmt}</ClampText></Td>
      <Td className={cn(tdCls, 'text-fg-secondary max-w-[160px]')}>
        <ClampText title={recipFull}>{recipFull || '—'}</ClampText>
      </Td>
      <Td className={tdCls}><NotifStatusBadge status={log.status} /></Td>
      <Td className={cn(tdCls, 'text-fg-muted text-center')}>{log.retry_count}</Td>
      <Td className={cn(tdCls, 'text-danger-fg max-w-[180px] text-xs')}>
        {log.error ? <ClampText title={log.error}>{log.error}</ClampText> : '—'}
      </Td>
      <Td className={cn(tdCls, 'text-fg-muted whitespace-nowrap text-xs')}>
        {log.sent_at ? formatDateTime(log.sent_at) : '—'}
      </Td>
      <Td pin="end" className={cn(tdCls, 'group-hover:bg-surface-subtle')}>
        <Button variant="secondary" size="xs"
          type="button"
          disabled={isResending}
          onClick={() => onResend(log.id)}
         
        >
          {isResending ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
          Resend
        </Button>
      </Td>
    </Tr>
  )
}

// ── Main page ─────────────────────────────────────────────────────────────────

const PAGE_SIZE = 50

export default function NotificationsPage() {
  const [statusFilter, setStatusFilter] = useState('')
  const [typeFilter, setTypeFilter] = useState('')
  const [offset, setOffset] = useState(0)
  // Server-sorted: paged by limit/offset (no sort = newest first).
  const [sort, onSort] = useSort<'created_at' | 'notif_type' | 'recipients' | 'status' | 'retry_count' | 'error' | 'sent_at'>(
    null, () => setOffset(0))
  const [resendingId, setResendingId] = useState<string | null>(null)
  const [resendError, setResendError] = useState<string | null>(null)
  const [resendSuccess, setResendSuccess] = useState<string | null>(null)
  const [showWarning, setShowWarning] = useState(true)

  const filters = {
    status: statusFilter || undefined,
    notif_type: typeFilter || undefined,
    limit: PAGE_SIZE,
    offset,
    ...sortParams(sort),
  }

  const { data, isLoading, error, refetch } = useAdminNotifications(filters)
  const resendMut = useAdminResendNotification()

  const total = data?.total ?? 0
  const totalPages = Math.ceil(total / PAGE_SIZE)
  const currentPage = Math.floor(offset / PAGE_SIZE) + 1

  function handleResend(id: string) {
    setResendingId(id)
    setResendError(null)
    resendMut.mutate(id, {
      onSuccess: () => {
        setResendingId(null)
        setResendSuccess('Notification queued for resend.')
        void refetch()
      },
      onError: (err) => {
        setResendingId(null)
        setResendError(err.message)
      },
    })
  }

  const thCls = 'py-3 text-xs font-semibold text-fg-muted text-left'

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6 space-y-4">
        {/* Header */}
        <h1 className="text-2xl font-semibold text-fg">Notification Log</h1>

        {/* Resend warning banner */}
        {showWarning && (
          <div className="flex items-start gap-2 rounded-md border border-warning-line bg-warning-soft px-4 py-3 text-sm text-warning-fg">
            <Info className="h-4 w-4 shrink-0 mt-0.5" />
            <span className="flex-1">
              Resending a notification will send a new email to the original recipients, even if the
              previous attempt succeeded. Use this to recover from delivery failures, not to correct content.
            </span>
            <Button aria-label="Dismiss" variant="subtle" size="icon-xs" type="button" onClick={() => setShowWarning(false)}>
              <XIcon className="h-4 w-4" />
            </Button>
          </div>
        )}

        {/* Banners */}
        {resendSuccess && (
          <div className="flex items-center justify-between rounded-md border border-success-line bg-success-soft px-4 py-2.5 text-sm text-success-fg">
            <span>{resendSuccess}</span>
            <Button variant="subtle" size="icon-xs" aria-label="Clear" type="button" onClick={() => setResendSuccess(null)}><XIcon className="h-4 w-4 text-success-fg" /></Button>
          </div>
        )}
        {resendError && (
          <div className="flex items-center gap-2 rounded-md border border-danger-line bg-danger-soft px-4 py-2.5 text-sm text-danger-fg">
            <AlertCircle className="h-4 w-4 shrink-0" />
            {resendError}
            <Button aria-label="Dismiss" variant="subtle" size="icon-xs" type="button" onClick={() => setResendError(null)} className="ml-auto"><XIcon className="h-4 w-4" /></Button>
          </div>
        )}

        {/* Filters */}
        <div className="flex flex-wrap gap-3">
          <Select
            value={statusFilter}
            onChange={(e) => { setStatusFilter(e.target.value); setOffset(0) }}
           
          >
            <option value="">All Statuses</option>
            <option value="sent">Sent</option>
            <option value="pending">Pending</option>
            <option value="failed">Failed</option>
            <option value="retrying">Retrying</option>
          </Select>
          <Input
            value={typeFilter}
            onChange={(e) => { setTypeFilter(e.target.value); setOffset(0) }}
            placeholder="Type filter…"
            className="w-44"
          />
        </div>

        {/* Content */}
        {isLoading && (
          <div className="flex items-center justify-center py-16 text-sm text-fg-muted">
            <Loader2 className="h-5 w-5 animate-spin mr-2" />
            Loading notifications…
          </div>
        )}
        {!isLoading && error && (
          <div className="flex items-center gap-2 rounded-md border border-danger-line bg-danger-soft px-4 py-3 text-sm text-danger-fg">
            <AlertCircle className="h-4 w-4 shrink-0" />
            Failed to load notifications.
          </div>
        )}
        {!isLoading && !error && (
          <>
            <Card className="overflow-hidden">
              <TableScroll scroll="x" bare>
              <Table fit className="text-left">
                <THead>
                  <Tr>
                    <SortTh label="Created" sortKey="created_at" sort={sort} onSort={onSort} className={thCls} />
                    <SortTh label="Type" sortKey="notif_type" sort={sort} onSort={onSort} className={thCls} />
                    <SortTh label="Recipients" sortKey="recipients" sort={sort} onSort={onSort} className={thCls} />
                    <SortTh label="Status" sortKey="status" sort={sort} onSort={onSort} className={thCls} />
                    <SortTh label="Retries" sortKey="retry_count" sort={sort} onSort={onSort} align="center" className={cn(thCls, 'text-center')} />
                    <SortTh label="Error" sortKey="error" sort={sort} onSort={onSort} className={thCls} />
                    <SortTh label="Sent At" sortKey="sent_at" sort={sort} onSort={onSort} className={thCls} />
                    <Th pin="end" className={thCls}>Actions</Th>
                  </Tr>
                </THead>
                <TBody>
                  {(data?.items ?? []).length === 0 ? (
                    <Tr>
                      <Td align="center" colSpan={8} className="text-sm text-fg-muted">
                        No notifications found.
                      </Td>
                    </Tr>
                  ) : (
                    (data?.items ?? []).map((log) => (
                      <NotifRow
                        key={log.id}
                        log={log}
                        resendingId={resendingId}
                        onResend={handleResend}
                      />
                    ))
                  )}
                </TBody>
              </Table>
              </TableScroll>
            </Card>

            {/* Pagination */}
            {total > PAGE_SIZE && (
              <div className="flex items-center justify-between text-sm text-fg-secondary">
                <span>{total} total</span>
                <div className="flex items-center gap-2">
                  <Button variant="secondary" size="xs"
                    type="button"
                    disabled={offset === 0}
                    onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
                   
                  >
                    Previous
                  </Button>
                  <span>Page {currentPage} of {totalPages}</span>
                  <Button variant="secondary" size="xs"
                    type="button"
                    disabled={offset + PAGE_SIZE >= total}
                    onClick={() => setOffset((o) => o + PAGE_SIZE)}
                   
                  >
                    Next
                  </Button>
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}
