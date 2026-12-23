import { DashLink } from '@/components/dashboard/DashLink'
import { formatAmount } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { StatusBadge } from '@/components/ui/badge'
import { Link } from 'react-router-dom'
import { CheckCircle2, XCircle, RotateCcw } from 'lucide-react'
import type { DocumentStatus } from '@/types'
import { Badge } from '@uniops/shell'
import { moreApprovalsText } from '@/lib/pendingApprovals'

export interface ApprovalItem {
  id: string
  docType: 'PR' | 'PO' | 'PA'
  number: string
  title: string
  requester?: string
  department?: string
  amount: number
  /** The document's currency (ISS-0307: amounts showed as CAD whatever they were). */
  currency?: string
  status: DocumentStatus
  submittedDaysAgo: number
  extraBadge?: string
  href: string
  /** The approval step on screen, sent with a decision (ISS-0450). */
  stepIdx: number
}

interface PendingApprovalsProps {
  items: ApprovalItem[]
  /** Everything waiting for the viewer, as the Pending Approvals card. */
  total?: number
  onApprove?: (id: string) => void
  onReject?: (id: string) => void
  onReturn?: (id: string) => void
}

export function PendingApprovals({
  items,
  total,
  onApprove,
  onReject,
  onReturn,
}: PendingApprovalsProps) {
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <h2 className="text-base font-semibold text-fg">
          Pending Approvals
          <span className="ml-1.5 font-mono text-sm font-normal tabular-nums text-fg-muted">
            {Math.max(total ?? 0, items.length)}
          </span>
        </h2>
        <div className="flex items-center gap-2 text-xs text-fg-muted">
          Sort: Oldest first
        </div>
      </div>

      {moreApprovalsText(items.length, total) && (
        <p className="text-xs text-fg-muted">
          {moreApprovalsText(items.length, total)} —{' '}
          <Link to="/tasks" className="text-primary-600 hover:underline">see all in the Task Inbox</Link>
        </p>
      )}

      {items.length === 0 && (
        <div className="rounded-xl bg-surface shadow-sm py-10 text-center">
          <p className="text-sm text-fg-muted">No pending approvals</p>
        </div>
      )}

      <div className="flex flex-col gap-3">
        {items.map((item) => (
          <div
            key={item.id}
            className="rounded-xl bg-surface shadow-sm p-4"
          >
            <div className="flex items-start justify-between gap-3 mb-2">
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <Link
                    to={item.href}
                    className="text-sm font-semibold text-fg hover:text-primary-600"
                  >
                    {item.number}
                  </Link>
                  <StatusBadge status={item.status} />
                  {item.extraBadge && (
                    <Badge variant="success">
                      {item.extraBadge}
                    </Badge>
                  )}
                </div>
                <p className="mt-0.5 text-sm text-fg-secondary">{item.title}</p>
                {(item.requester || item.department) && (
                  <p className="mt-0.5 text-xs text-fg-muted">
                    {[item.requester, item.department].filter(Boolean).join(' · ')}
                  </p>
                )}
              </div>
              <div className="shrink-0 text-right">
                <p className="amount text-sm font-semibold text-fg">
                  {formatAmount(item.amount, item.currency ?? 'CAD')}
                </p>
                <p className="text-xs text-fg-muted">
                  {item.submittedDaysAgo === 0
                    ? 'Today'
                    : `${item.submittedDaysAgo} day${item.submittedDaysAgo > 1 ? 's' : ''} ago`}
                </p>
              </div>
            </div>

            <div className="flex items-center gap-2 pt-2 border-t border-line-subtle">
              <Button
                variant="success-outline"
                size="sm"
                onClick={() => onApprove?.(item.id)}
                className="flex-1 sm:flex-none"
              >
                <CheckCircle2 className="h-3.5 w-3.5" />
                Approve
              </Button>
              <Button
                variant="warning-outline"
                size="sm"
                onClick={() => onReturn?.(item.id)}
                className="flex-1 sm:flex-none"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Return
              </Button>
              <Button
                variant="danger-outline"
                size="sm"
                onClick={() => onReject?.(item.id)}
                className="flex-1 sm:flex-none"
              >
                <XCircle className="h-3.5 w-3.5" />
                Reject
              </Button>
              <DashLink
                to={item.href}
              >Full review</DashLink>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
