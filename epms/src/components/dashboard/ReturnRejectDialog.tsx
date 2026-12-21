import { useEffect, useRef, useState } from 'react'
import { MessageSquare, RotateCcw, XCircle } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Alert, FormField, Modal, Textarea } from '@uniops/shell'

export type DashboardDecision = 'return' | 'reject'

const DOC_NAME = { PR: 'Purchase Requisition', PO: 'Purchase Order', PA: 'Payment Application' } as const

interface ReturnRejectDialogProps {
  action: DashboardDecision
  docType: 'PR' | 'PO' | 'PA'
  number: string
  onConfirm: (comment: string) => void
  onClose: () => void
  isPending: boolean
  /** The refusal of the last attempt, shown in the dialog. */
  error: string | null
}

/** Return / Reject from the dashboard's Pending Approvals card (ISS-0177). The
 *  same dialog as on the PR / PO / PA detail page: nothing happens on the first
 *  click, and the reason is required, so the requester can see why the document
 *  came back. */
export function ReturnRejectDialog({ action, docType, number, onConfirm, onClose, isPending, error }: ReturnRejectDialogProps) {
  const [comment, setComment] = useState('')
  // Set inside the click, so a quick double-click cannot send the decision twice
  // (as on the detail pages, ISS-0079); re-armed when the request settles.
  const sentRef = useRef(false)
  const [sent, setSent] = useState(false)
  useEffect(() => {
    if (!isPending) { sentRef.current = false; setSent(false) }
  }, [isPending])

  const cfg = action === 'reject'
    ? {
        title: `Reject ${DOC_NAME[docType]}`,
        label: 'Reject',
        icon: <XCircle className="h-5 w-5 text-danger-fg" />,
        variant: 'danger' as const,
        commentLabel: 'Reason for rejection *',
        placeholder: `Explain why this ${docType} is being rejected…`,
      }
    : {
        title: 'Return for Revision',
        label: 'Return',
        icon: <RotateCcw className="h-5 w-5 text-warning-fg" />,
        variant: 'warning' as const,
        commentLabel: 'Revision instructions *',
        placeholder: 'Describe what needs to be revised…',
      }
  const canSubmit = comment.trim().length > 0

  const handleConfirmClick = () => {
    if (sentRef.current || !canSubmit) return
    sentRef.current = true
    setSent(true)
    onConfirm(comment.trim())
  }

  return (
    <Modal
      open
      onClose={onClose}
      busy={isPending || sent}
      // Closed only by its buttons: Escape must not drop what was typed.
      closeOnEscape={false}
      size="sm"
      icon={cfg.icon}
      title={cfg.title}
      description={number}
      bodyClassName="flex flex-col gap-4"
      footer={<>
        <Button variant="secondary" size="sm" onClick={onClose}>Cancel</Button>
        <Button variant={cfg.variant} size="sm" disabled={!canSubmit || isPending || sent} onClick={handleConfirmClick}>
          {cfg.icon}
          {isPending || sent ? 'Working…' : cfg.label}
        </Button>
      </>}
    >
      <FormField label={cfg.commentLabel} htmlFor="dashboard-decision-comment">
        <div className="relative">
          <MessageSquare className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-fg-muted" />
          <Textarea
            id="dashboard-decision-comment"
            rows={3}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder={cfg.placeholder}
            autoFocus
            className="resize-none pl-8"
          />
        </div>
      </FormField>
      {error && <Alert tone="danger">{error}</Alert>}
    </Modal>
  )
}
