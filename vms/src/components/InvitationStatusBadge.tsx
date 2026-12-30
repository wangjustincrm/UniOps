import { Badge } from '@uniops/shell'
import { INVITATION_STATUS_LABEL, type InvitationStatus } from '@/services/invitations'

export function InvitationStatusBadge({ status }: { status: InvitationStatus }) {
  const variant = status === 'open' ? 'success' : status === 'cancelled' ? 'danger' : 'neutral'
  return <Badge variant={variant}>{INVITATION_STATUS_LABEL[status] ?? status}</Badge>
}
