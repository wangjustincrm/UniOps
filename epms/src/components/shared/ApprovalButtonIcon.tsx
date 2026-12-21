import { CheckCircle2, RotateCcw, XCircle } from 'lucide-react'

/** The icon inside an Approve / Reject / Return button. It takes the button's
 *  own text colour: the dialog's header icon carries a tone colour that showed
 *  as a different colour on the solid button (E1). */
export function ApprovalButtonIcon({ action }: { action: 'approve' | 'reject' | 'return' }) {
  const Icon = action === 'approve' ? CheckCircle2 : action === 'reject' ? XCircle : RotateCcw
  return <Icon aria-hidden className="h-4 w-4" />
}
