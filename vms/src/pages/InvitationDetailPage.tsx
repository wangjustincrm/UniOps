import { useState } from 'react'
import { useParams } from 'react-router-dom'
import { QRCodeSVG } from 'qrcode.react'
import { AlertCircle, ArrowLeft, Calendar, Link2, Users } from 'lucide-react'
import {
  Badge, Button, Card, CardContent, CardHeader, CardTitle, DetailBackButton, DetailHeader, DocAction, Input,
  TBody, THead, Table, TableScroll, Td, Th, Tr, docTabTitle, formatDateTime, useConfirmDialog,
} from '@uniops/shell'
import { BackLink, useDocTabTitle } from '@/components/BackLink'
import { AccessAreaBadge } from '@/components/StatusBadge'
import { InvitationStatusBadge } from '@/components/InvitationStatusBadge'
import { PURPOSES, visitorTypeLabel, zoneName } from '@/lib/visitOptions'
import { formatDate } from '@/lib/utils'
import { useAreaRules } from '@/services/api'
import {
  dateRange, useInvitation, useInvitationAction, type InvitationEntry,
} from '@/services/invitations'

const hhmm = (t: string | null) => (t ? t.slice(0, 5) : '—')

function healthText(e: InvitationEntry): string {
  const answers = e.health_answers?.answers
  if (!answers) return '—'
  const yes = Object.values(answers).filter((a) => a === 'yes').length
  return yes ? `Answered (${yes} “yes”)` : 'Answered (all “no”)'
}

export default function InvitationDetailPage() {
  const { invitationId } = useParams<{ invitationId: string }>()
  const { data: inv, isLoading, error } = useInvitation(invitationId)
  useDocTabTitle(docTabTitle('Invitation', { loading: isLoading, found: !!inv, number: inv?.company_or_event }))
  const { data: areaRules } = useAreaRules()
  const cancel = useInvitationAction(invitationId, 'cancel')
  const regenerate = useInvitationAction(invitationId, 'regenerate-link')
  const resend = useInvitationAction(invitationId, 'resend')
  const dlg = useConfirmDialog()
  const [copied, setCopied] = useState(false)

  if (isLoading) return <p className="text-sm text-fg-muted">Loading…</p>
  if (error || !inv) {
    return (
      <div className="rounded-md border border-danger-line bg-danger-soft p-4 text-sm text-danger-fg">
        <p className="flex items-center gap-2 font-medium">
          <AlertCircle className="h-4 w-4" />
          {error?.message ?? 'Invitation not found'}
        </p>
        <BackLink to="/invitations" className="mt-2 inline-flex items-center gap-1 text-xs text-danger-fg hover:underline">
          <ArrowLeft className="h-3 w-3" />
          Back to Invitations
        </BackLink>
      </div>
    )
  }

  const open = inv.status === 'open'
  const url = inv.registration_url ?? null
  const manage = !!inv.can_manage && open
  const entries = inv.entries ?? []
  const actionError = cancel.error?.message ?? regenerate.error?.message ?? resend.error?.message

  const onCancel = () => dlg.ask({
    title: 'Cancel invitation', tone: 'danger',
    message: 'Cancel this invitation? The registration link and its QR code stop working at once.',
    confirmLabel: 'Cancel invitation', cancelLabel: 'Keep it',
    onConfirm: () => cancel.mutate(),
  })
  const onNewLink = () => dlg.ask({
    title: 'Get a new link',
    message: 'Use this only if the link has reached the wrong people. The current link, and every QR code already printed or posted, stop working at once; reprint the new QR code and send the contact the new link (Resend). Visitors already entered stay.',
    confirmLabel: 'Get a new link', cancelLabel: 'Keep the current link',
    onConfirm: () => regenerate.mutate(),
  })
  const onResend = () => dlg.ask({
    title: 'Resend to the contact',
    message: `The same link is emailed again to ${inv.contact_email}, with a copy to the Host. Printed QR codes keep working.`,
    confirmLabel: 'Send again', cancelLabel: 'Do not send',
    onConfirm: () => resend.mutate(),
  })
  const copy = async () => {
    if (!url) return
    try {
      await navigator.clipboard.writeText(url)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch { /* no clipboard (not HTTPS): the field is selectable */ }
  }

  return (
    <div className="max-w-4xl">
      {dlg.dialog}
      <div className="print:hidden">
        <DetailHeader
          back={<BackLink to="/invitations"><DetailBackButton>Back to Invitations</DetailBackButton></BackLink>}
          title={inv.company_or_event}
          status={<>
            <InvitationStatusBadge status={inv.status} />
            <AccessAreaBadge area={inv.access_area} />
          </>}
          subtitle={`${dateRange(inv)} · ${hhmm(inv.arrival_time)}–${hhmm(inv.departure_time)} · Host: ${inv.host_name ?? '—'}`}
          actions={manage ? <>
            <DocAction action="send" onClick={onResend} disabled={resend.isPending} loading={resend.isPending}>
              Resend to contact
            </DocAction>
            <DocAction action="refresh" onClick={onNewLink} disabled={regenerate.isPending} loading={regenerate.isPending}>
              Get a new link
            </DocAction>
            <DocAction action="cancel" onClick={onCancel} disabled={cancel.isPending} loading={cancel.isPending}>
              Cancel invitation
            </DocAction>
          </> : undefined}
          error={actionError}
        >
          {inv.email_sent === false && (
            <p className="rounded-md border border-warning-line bg-warning-soft px-3 py-2 text-sm text-warning-fg">
              The email could not be sent (no mail server set up). Copy the link below and send it yourself.
            </p>
          )}
        </DetailHeader>

        <div className="mt-6 grid grid-cols-1 gap-4 md:grid-cols-2">
          <Card inset>
            <CardHeader><CardTitle icon={<Link2 className="h-4 w-4" />}>Registration link and QR code</CardTitle></CardHeader>
            <CardContent className="space-y-3 py-3 text-sm">
              {!open ? (
                <p className="text-fg-muted">This invitation is {inv.status}; its link no longer works.</p>
              ) : url && (
                <>
                  <div className="flex gap-2">
                    <Input readOnly value={url} onFocus={(e) => e.currentTarget.select()} aria-label="Registration link" />
                    <Button variant="secondary" size="sm" type="button" onClick={copy}>{copied ? 'Copied' : 'Copy'}</Button>
                  </div>
                  <div className="flex items-end gap-4">
                    <div className="rounded-md bg-white p-2"><QRCodeSVG value={url} size={140} /></div>
                    <Button variant="secondary" size="sm" type="button" onClick={() => window.print()}>Print QR code</Button>
                  </div>
                  <p className="text-xs text-fg-muted">
                    Anyone with this link or QR code can add visitors to this invitation until{' '}
                    {formatDateTime(inv.token_expires_at)}; they see only the visitors they add themselves. It can be printed and posted at reception.
                  </p>
                </>
              )}
            </CardContent>
          </Card>

          <Card inset>
            <CardHeader><CardTitle icon={<Calendar className="h-4 w-4" />}>Visit</CardTitle></CardHeader>
            <CardContent className="divide-y divide-line-subtle py-3">
              <Row label="Purpose" value={PURPOSES.find((p) => p.value === inv.visit_purpose)?.label ?? inv.visit_purpose} />
              <Row label="Area" value={zoneName(areaRules, inv.access_area)} />
              <Row label="Contact" value={`${inv.contact_name} · ${inv.contact_email}`} />
              <Row label="Expected visitors" value={inv.expected_visitors} />
              <Row label="PPE" value={inv.ppe_needed ? (inv.ppe_notes || 'Needed') : 'Not needed'} />
              <Row label="Link sent" value={inv.link_sent_at ? formatDateTime(inv.link_sent_at) : '—'} />
              {inv.message && <Row label="Message" value={<span className="whitespace-pre-line">{inv.message}</span>} />}
            </CardContent>
          </Card>
        </div>

        <Card inset className="mt-4 overflow-hidden">
          <CardHeader><CardTitle icon={<Users className="h-4 w-4" />}>Visitors entered ({entries.length})</CardTitle></CardHeader>
          <TableScroll scroll="x" bare>
            <Table density="compact" fit className="min-w-full divide-y divide-line">
              <THead>
                <Tr>
                  <Th>Name</Th><Th>Company</Th><Th className="hidden md:table-cell">Job title</Th>
                  <Th className="hidden md:table-cell">Phone</Th><Th className="hidden lg:table-cell">Email</Th>
                  <Th>Type</Th><Th>Date</Th><Th>Health</Th>
                </Tr>
              </THead>
              <TBody className="text-sm">
                {entries.length === 0 && (
                  <Tr><Td align="center" colSpan={8} className="text-fg-muted">No visitors entered yet.</Td></Tr>
                )}
                {entries.map((e) => (
                  <Tr key={e.id}>
                    <Td>
                      {e.first_name} {e.last_name}
                      {e.is_late && <Badge size="sm" variant="warning" className="ml-2">Late</Badge>}
                    </Td>
                    <Td className="text-fg-secondary">{e.company_name || '—'}</Td>
                    <Td className="hidden md:table-cell text-fg-secondary">{e.job_title ?? '—'}</Td>
                    <Td className="hidden md:table-cell text-fg-secondary">{e.phone ?? '—'}</Td>
                    <Td className="hidden lg:table-cell text-fg-secondary">{e.email ?? '—'}</Td>
                    <Td className="text-fg-secondary">{visitorTypeLabel(e.visitor_type)}</Td>
                    <Td className="whitespace-nowrap text-fg-secondary">{formatDate(e.visit_date)}</Td>
                    <Td className="text-fg-secondary">{healthText(e)}</Td>
                  </Tr>
                ))}
              </TBody>
            </Table>
          </TableScroll>
        </Card>
      </div>

      {/* Printed: the QR code poster only (Print QR code). */}
      {url && open && (
        <div className="hidden print:block print:text-center">
          <p className="text-2xl font-semibold">{inv.company_or_event}</p>
          <p className="mt-1 text-lg">{dateRange(inv)}</p>
          <p className="mt-6 text-xl">Visitors: scan to register</p>
          <div className="mt-4 inline-block"><QRCodeSVG value={url} size={320} /></div>
          <p className="mt-4 break-all text-xs">{url}</p>
        </div>
      )}
    </div>
  )
}

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-3 py-1.5 text-sm">
      <span className="text-fg-muted">{label}</span>
      <span className="text-right font-medium text-fg">{value}</span>
    </div>
  )
}
