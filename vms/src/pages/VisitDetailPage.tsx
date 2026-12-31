import { useState } from 'react'
import { useParams, Link, useNavigate } from 'react-router-dom'
import { BackLink, useDocTabTitle } from '@/components/BackLink'
import {
  AlertCircle, ArrowLeft, Calendar, Check, Clock, Eye, HardHat, Pencil, RotateCw, Send, ShieldAlert, ShieldCheck, ThumbsDown, ThumbsUp, Undo2, Users,
} from 'lucide-react'
import {
  useVisit, useVisitor, useUserBrief, useCancelVisit, useVerifyVisitorId,
  useBadgeHistory, useCheckOutVisit, useHealthDeclarations,
  useMyVmsTasks, useVisitAction, isComplianceFresh, useAreaRules, useSubmitVisit, useFeatures,
  type Visitor, type VisitApprovalAction, type HealthDeclaration,
} from '@/services/api'
import { StatusBadge, AccessAreaBadge, OverdueBadge, isVisitOverdue } from '@/components/StatusBadge'
import { CheckOutConfirm } from '@/components/CheckOutConfirm'
import { HealthDeclForm } from '@/components/HealthDeclForm'
import { HealthDeclView } from '@/components/HealthDeclView'
import { VisitAttachments } from '@/components/VisitAttachments'
import { PersonalLink } from '@/components/PersonalLink'
import { EditVisitModal } from '@/components/EditVisitModal'
import { formatDateTime, isoDateInZone, localToday } from '@/lib/utils'
import { vmsRoleLabel } from '@/lib/vmsRoles'
import { PURPOSES, healthDeclLabel } from '@/lib/visitOptions'

import { Button, Checkbox, Modal, Spinner, Textarea, Badge, useConfirmDialog, DetailHeader, DetailBackButton, DocAction, Card as ShellCard, CardHeader, CardTitle, CardContent, docTabTitle, stepOnScreen } from '@uniops/shell'
function getRole(): string | null {
  try {
    for (const key of ['vms-auth', 'portal-auth']) {
      const raw = localStorage.getItem(key)
      const r = raw ? JSON.parse(raw)?.state?.user?.role : null
      if (r) return r
    }
    return null
  } catch { return null }
}

/** Stored codes as the words VMS shows elsewhere (New Visit purpose list, VMS.md VMS-PR-004). Display only. */
function purposeLabel(code: string): string {
  return PURPOSES.find((p) => p.value === code)?.label ?? code.replace(/_/g, ' ')
}

export default function VisitDetailPage() {
  const { visitId } = useParams<{ visitId: string }>()
  const navigate = useNavigate()

  const { data: visit, isLoading, error } = useVisit(visitId)
  const { data: visitor, isLoading: visitorLoading } = useVisitor(visit?.visitor_id)
  useDocTabTitle(docTabTitle('Visit', { loading: isLoading || visitorLoading, found: !!visitor, number: visitor && `${visitor.first_name} ${visitor.last_name}`, prefix: 'Visit ' }))
  const { data: host }          = useUserBrief(visit?.host_id)
  const { data: prints }        = useBadgeHistory(visitId)
  const { data: healthDecls }   = useHealthDeclarations(visitId)
  // Invitations release switch: the links to the invitation and to the
  // visitor's QR code / check-in page show only while they work.
  const { data: features }      = useFeatures()
  const { data: myTasks }       = useMyVmsTasks()
  const cancel                  = useCancelVisit(visitId)
  const dlg                     = useConfirmDialog()
  const verifyId                = useVerifyVisitorId()
  const checkOut                = useCheckOutVisit(visitId)
  const action                  = useVisitAction(visitId ?? '')
  const submit                  = useSubmitVisit(visitId)
  const { data: areaRules }     = useAreaRules()
  const [showEdit, setShowEdit] = useState(false)

  // Am I the assigned approver for this visit? Only an open *approve* task
  // counts — the requester's "Revise" task after a return is also a
  // vms_visit task on this visit, and used to show them Approve / Reject
  // buttons that could only fail.
  const myTaskForThisVisit = myTasks?.find(
    (t) => t.document_id === visitId && t.type === 'approve_vms_visit',
  )

  // Approve / Reject / Return modal
  const [approvalKind, setApprovalKind] = useState<VisitApprovalAction | null>(null)
  const [approvalComment, setApprovalComment] = useState('')

  // Reprint flow (visit already checked in)
  const [reprintReason, setReprintReason] = useState<string>('')
  const [showReprintModal, setShowReprintModal] = useState(false)
  const [showCheckoutModal, setShowCheckoutModal] = useState(false)
  const [declaringVisitor, setDeclaringVisitor] = useState<{ id: string; name: string } | null>(null)
  const [viewDecl, setViewDecl] = useState<{ name: string; decl: HealthDeclaration } | null>(null)

  if (isLoading) {
    return <p className="text-sm text-fg-muted">Loading…</p>
  }

  if (error || !visit) {
    return (
      <div className="rounded-md border border-danger-line bg-danger-soft p-4 text-sm text-danger-fg">
        <p className="flex items-center gap-2 font-medium">
          <AlertCircle className="h-4 w-4" />
          {error?.message ?? 'Visit not found'}
        </p>
        <BackLink to="/" className="mt-2 inline-flex items-center gap-1 text-xs text-danger-fg hover:underline">
          <ArrowLeft className="h-3 w-3" />
          Back to today's visits
        </BackLink>
      </div>
    )
  }

  const isCancellable = visit.status === 'confirmed' || visit.status === 'pending_approval'
  const isPendingApproval = visit.status === 'pending_approval'
  const isFirstPrint = visit.actual_arrival === null
  const isCheckedIn = visit.status === 'checked_in'
  const isClosed = visit.status === 'cancelled' || visit.status === 'checked_out' || visit.status === 'no_show'
  const hasVisitorId = !!visitor

  // Zone rules come from vms-api (the rules it enforces): GMP-grade zones
  // (VMS Admin → Zones) need a passing health declaration for every visitor.
  const rule = areaRules?.[visit.access_area]
  const isGmpZone = !!rule?.requires_health_declaration
  const showComplianceGate = !!rule?.compliance_tasks_at_check_in
  const healthPassed = visit.health_decl_status === 'passed'
  const healthRequired = isGmpZone && !healthPassed   // any state other than `passed` blocks GMP print
  const canManage = !!visit.can_manage
  const awaitingSubmit = isPendingApproval && visit.approval_status === 'draft'
  const returnedForEdit = isPendingApproval && visit.approval_status === 'returned'
  const canEdit = canManage && !isClosed && !isCheckedIn

  // Every person on the visit (primary + companions). Both gates below are
  // per-visitor: ID verification and health declarations apply to each one.
  const gateVisitors = [visitor, ...visit.additional_visitors].filter(
    (v): v is Visitor => !!v,
  )
  const declByVisitor: Record<string, HealthDeclaration> = {}
  for (const d of healthDecls ?? []) declByVisitor[d.visitor_id] = d

  // Badge prints only when EVERY visitor's ID is verified (not just the primary).
  const allIdVerified = gateVisitors.length > 0 && gateVisitors.every((v) => v.id_verified)

  // Declarations can only be filed while the visit is still open for it
  // (confirmed, pre-arrival). After check-in / close, the list is view-only.
  const canDeclare = !isClosed && !isCheckedIn

  // Invitation visits: answers the contact gave count only once the visitor
  // confirmed them today on the check-in page (the server's badge gate too).
  const needsVisitorConfirm = isGmpZone && !!visit.invitation_id && (healthDecls ?? []).some(
    (d) => d.questionnaire_data.filled_by === 'invitation_contact'
      && !(d.visitor_confirmed_at && isoDateInZone(new Date(d.visitor_confirmed_at)) === localToday()),
  )

  const canPrint = hasVisitorId && allIdVerified && !isPendingApproval && !isClosed && !healthRequired
    && !needsVisitorConfirm
  // Say what is actually missing — the hint used to read "Verify visitor ID
  // first" even when the blocker was a health declaration.
  const printBlockers = [
    !allIdVerified && 'tick “ID Verified” for every visitor',
    isGmpZone && visit.health_decl_status === 'failed' && 'a health declaration failed — use “Edit visit” to move the visit to a non-GMP zone (e.g. Office), or cancel it',
    isGmpZone && visit.health_decl_status !== 'failed' && !healthPassed && 'every visitor needs a passing health declaration',
    healthPassed && needsVisitorConfirm && 'the visitor confirms today, on the check-in page (scan their QR code), the health answers their contact gave',
  ].filter(Boolean) as string[]

  // A failure shows under the buttons, as before.
  const onCancel = () => dlg.ask({
    title: 'Cancel visit', tone: 'danger',
    message: 'Cancel this visit? Its approval tasks are closed and the Host is notified if it is not you.',
    confirmLabel: 'Cancel visit', cancelLabel: 'Keep visit',
    onConfirm: () => cancel.mutate(undefined, { onSuccess: () => navigate('/') }),
  })

  const goPrint = (reason?: string) => {
    const qs = reason ? `?reason=${encodeURIComponent(reason)}` : ''
    navigate(`/badge/${visit.id}${qs}`)
  }

  const onReprintSubmit = () => {
    const reason = reprintReason.trim()
    if (!reason) return
    setShowReprintModal(false)
    goPrint(reason)
  }

  return (
    <div className="max-w-3xl">
      {dlg.dialog}
      <DetailHeader
        back={<BackLink to="/"><DetailBackButton>Back to Today’s Visits</DetailBackButton></BackLink>}
        title={<>
          {visitor ? `${visitor.first_name} ${visitor.last_name}` : 'Unknown visitor'}
          {visit.additional_visitors.length > 0 && (
            <span className="ml-2 text-sm font-medium text-fg-muted">
              + {visit.additional_visitors.length} {visit.additional_visitors.length === 1 ? 'companion' : 'companions'}
            </span>
          )}
        </>}
        status={<>
          {isVisitOverdue(visit) && <OverdueBadge />}
          <StatusBadge status={visit.status} />
          <AccessAreaBadge area={visit.access_area} />
        </>}
        subtitle={visitor && visitor.company_name}
        actions={<>
          {!isPendingApproval && !isClosed && isFirstPrint && (
            <DocAction action="check-in" variant="primary"
              onClick={() => goPrint()}
              disabled={!canPrint}
              // No title: a disabled button never shows it; the page writes
              // "Before printing: …" as text already (ISS-0452 E).
            >
              Print badge &amp; check in
            </DocAction>
          )}

          {isCheckedIn && (
            <>
              <DocAction action="check-out" variant="primary"
                onClick={() => setShowCheckoutModal(true)}
              >
                Check out
              </DocAction>
              <DocAction action="print"
                onClick={() => setShowReprintModal(true)}
              >
                Reprint badge
              </DocAction>
            </>
          )}

          {canEdit && !returnedForEdit && (
            <DocAction action="edit"
              onClick={() => setShowEdit(true)}
            >
              Edit visit
            </DocAction>
          )}

          {isCancellable && canManage && (
            <DocAction action="cancel"
              onClick={onCancel}
              disabled={cancel.isPending}
              loading={cancel.isPending}
            >
              Cancel visit
            </DocAction>
          )}
        </>}
        error={cancel.error?.message}
      >
        {isPendingApproval && !myTaskForThisVisit && !awaitingSubmit && !returnedForEdit ? (
          <p className="rounded-md border border-warning-line bg-warning-soft px-3 py-2 text-sm text-warning-fg">
            Awaiting approval — badge cannot print yet.
          </p>
        ) : !canPrint && !isPendingApproval && !isClosed && isFirstPrint && printBlockers.length > 0 ? (
          <p className="text-xs text-fg-muted">Before printing: {printBlockers.join('; ')}.</p>
        ) : null}
      </DetailHeader>

      <div className="mt-6 grid grid-cols-1 gap-4 md:grid-cols-2">
        <InfoCard title="Schedule" icon={<Calendar className="h-4 w-4" />}>
          <Row label="Planned arrival"   value={formatDateTime(visit.planned_arrival)} />
          <Row label="Planned departure" value={formatDateTime(visit.planned_departure)} />
          <Row label="Actual arrival"    value={formatDateTime(visit.actual_arrival) ?? '—'} />
          <Row label="Actual departure"  value={formatDateTime(visit.actual_departure) ?? '—'} />
        </InfoCard>

        <InfoCard title="Visit" icon={<Clock className="h-4 w-4" />}>
          <Row label="Purpose"  value={purposeLabel(visit.visit_purpose)} />
          <Row label="Host"     value={host?.full_name ?? '—'} />
          <Row label="Health declaration" value={visit.health_decl_status ? healthDeclLabel(visit.health_decl_status) : '—'} />
          <Row label="Vehicle plate" value={visit.vehicle_plate ?? '—'} />
          {visit.invitation_id && features?.invitations && (
            <Row label="Invitation" value={
              <Link to={`/invitations/${visit.invitation_id}`} className="text-primary-700 hover:underline">
                Open the invitation
              </Link>
            } />
          )}
          {visit.my_visit_url && features?.invitation_check_in && (
            <Row label="Visitor's QR code" value={<PersonalLink url={visit.my_visit_url} />} />
          )}
          {visit.my_visit_url && features?.invitation_check_in && !isClosed && (
            // What the visitor's QR code opens, for when it cannot be scanned.
            <Row label="Check-in" value={
              <Link to={`/check-in/${visit.my_visit_url.split('/').pop()}`} className="text-primary-700 hover:underline">
                Open the check-in page
              </Link>
            } />
          )}
        </InfoCard>
      </div>

      {/* An invitation's visit has the Host's PPE note but no per-visitor sizes. */}
      {visit.ppe_requested && (visit.ppe_requested.items.length > 0 || visit.ppe_requested.notes) && (
        <InfoCard title="PPE requested by Host" icon={<HardHat className="h-4 w-4" />} className="mt-4">
          {visit.ppe_requested.items.map((item) => {
            const allVisitors = [visitor, ...visit.additional_visitors].filter(
              (v): v is NonNullable<typeof v> => v != null,
            )
            const matched = allVisitors.find((v) => v.id === item.visitor_id)
            const label = matched
              ? `${matched.first_name} ${matched.last_name}`
              : 'Visitor'
            const clothing =
              item.clothing_size === 'other'
                ? (item.clothing_size_other || 'other')
                : item.clothing_size
            const footwear =
              item.footwear === 'shoes'
                ? `Safety shoes (size ${
                    item.shoe_size === 'other'
                      ? (item.shoe_size_other || 'other')
                      : item.shoe_size ?? '—'
                  })`
                : 'Shoe covers'
            return (
              <div key={item.visitor_id} className="py-2">
                <p className="text-xs font-semibold text-fg-muted">
                  {label}
                </p>
                <Row label="Clothing size" value={clothing} />
                <Row label="Footwear" value={footwear} />
              </div>
            )
          })}
          {visit.ppe_requested.notes && (
            <Row label="Notes" value={visit.ppe_requested.notes} />
          )}
          <p className="pt-2 text-xs text-fg-muted">
            {visit.ppe_notified_at
              ? `Janitor notified ${formatDateTime(visit.ppe_notified_at)}.`
              : 'Janitor will be emailed once the visit is approved.'}
          </p>
        </InfoCard>
      )}

      {visit.additional_visitors.length > 0 && (
        <InfoCard title="Companions" icon={<Users className="h-4 w-4" />} className="mt-4">
          <ul className="divide-y divide-line-subtle text-sm">
            {visit.additional_visitors.map((v) => (
              <li key={v.id} className="flex flex-wrap justify-between gap-2 py-2">
                <div className="min-w-0">
                  <p className="font-medium text-fg">{v.first_name} {v.last_name}</p>
                  <p className="text-xs text-fg-muted">{v.company_name}</p>
                </div>
                <Badge variant={v.id_verified ? 'success' : 'warning'}>
                  {v.id_verified ? 'ID verified' : 'ID not verified'}
                </Badge>
              </li>
            ))}
          </ul>
        </InfoCard>
      )}

      {visit.notes && (
        <InfoCard title="Notes" className="mt-4">
          <p className="whitespace-pre-line text-sm text-fg-secondary">{visit.notes}</p>
        </InfoCard>
      )}

      {/* Attachments (S2-E / PRD §6.5.6) */}
      <div className="mt-4">
        <VisitAttachments visitId={visit.id} readOnly={getRole() === 'auditor'} />
      </div>

      {/* Badge prints */}
      {prints && prints.length > 0 && (
        <InfoCard title="Badge prints" className="mt-4">
          <ul className="space-y-1 text-sm">
            {prints.map((p, idx) => (
              <li key={p.id} className="flex flex-wrap justify-between gap-2 py-1.5">
                <span className="text-fg-secondary">
                  {idx === 0 ? 'Original' : `Reprint #${idx}`}
                  {p.reprint_reason && (
                    <span className="ml-2 text-xs text-fg-muted">({p.reprint_reason})</span>
                  )}
                </span>
                <span className="text-xs text-fg-muted">
                  {formatDateTime(p.printed_at)}
                  {p.printed_by_name && ` by ${p.printed_by_name}`}
                </span>
              </li>
            ))}
          </ul>
        </InfoCard>
      )}

      {/* Training + PPE compliance gate (GMP / Lab only) */}
      {!isClosed && !isPendingApproval && showComplianceGate && visitor && (
        <ComplianceGate primary={visitor} extras={visit.additional_visitors} />
      )}

      {/* Health declarations (PRD §2.2.2 / VMS-CI-010) — GMP / Lab only.
          Every visitor files their own; the badge prints only once all are
          cleared. Stays visible (view-only) after the visit closes so signed
          declarations remain auditable. */}
      {isGmpZone && !isPendingApproval && (
        <div className="mt-6 space-y-2">
          <div className="flex items-center justify-between">
            <p className="text-xs font-semibold text-fg-muted">
              Health declarations
            </p>
            <span className="text-xs text-fg-muted">
              {gateVisitors.filter((v) => declByVisitor[v.id]?.result === 'passed').length} of{' '}
              {gateVisitors.length} cleared
            </span>
          </div>
          {gateVisitors.map((v) => {
            const decl = declByVisitor[v.id]
            const status = decl?.result
            const name = `${v.first_name} ${v.last_name}`
            const tone = status === 'passed'
              ? 'border-success-line bg-success-soft'
              : status === 'failed'
              ? 'border-danger-line bg-danger-soft'
              : 'border-warning-line bg-warning-soft'
            return (
              <div key={v.id} className={`flex items-center justify-between gap-2 rounded-md border px-3 py-2 ${tone}`}>
                <div className="min-w-0">
                  <p className="flex items-center gap-1.5 text-sm font-medium text-fg">
                    {status === 'passed'
                      ? <ShieldCheck className="h-4 w-4 text-success-fg" />
                      : <ShieldAlert className={`h-4 w-4 ${status === 'failed' ? 'text-danger-fg' : 'text-warning-fg'}`} />}
                    {name}
                  </p>
                  <p className="mt-0.5 text-xs text-fg-muted">
                    {status === 'passed'
                      ? `Cleared${decl ? ` · ${formatDateTime(decl.updated_at)}` : ''}`
                      : status === 'failed'
                      ? 'Failed — cannot enter this area today'
                      : 'Not declared yet'}
                  </p>
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  {decl && (
                    <Button variant="secondary" size="xs"
                      onClick={() => setViewDecl({ name, decl })}
                     
                    >
                      <Eye className="h-3.5 w-3.5" /> View
                    </Button>
                  )}
                  {canDeclare && (
                    <Button
                      size="xs"
                      variant={status === undefined ? 'warning' : 'secondary'}
                      onClick={() => setDeclaringVisitor({ id: v.id, name })}
                    >
                      {status === undefined ? <ShieldCheck className="h-3.5 w-3.5" /> : <RotateCw className="h-3 w-3" />}
                      {status === undefined ? 'Declare' : 'Re-file'}
                    </Button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}

      {/* ID verification gate (PRD VMS-CI-005) — per visitor. Each person on a
          multi-visitor visit must have their photo ID checked. */}
      {!isClosed && !isPendingApproval && gateVisitors.length > 0 && (
        <div className="mt-6 space-y-2">
          <div className="flex items-center justify-between">
            <p className="text-xs font-semibold text-fg-muted">
              ID verification
            </p>
            <span className="text-xs text-fg-muted">
              {gateVisitors.filter((v) => v.id_verified).length} of {gateVisitors.length} verified
            </span>
          </div>
          {gateVisitors.map((v) => {
            const name = `${v.first_name} ${v.last_name}`
            const pending = verifyId.isPending && verifyId.variables === v.id
            return v.id_verified ? (
              <p key={v.id} className="flex items-center gap-1.5 rounded-md border border-success-line bg-success-soft px-3 py-2 text-xs text-success-fg">
                <ShieldCheck className="h-4 w-4" />
                {name} — ID verified.
              </p>
            ) : (
              <label key={v.id} className="flex cursor-pointer items-start gap-2.5 rounded-md border border-warning-line bg-warning-soft px-3 py-2.5 text-sm text-warning-fg">
                <Checkbox
                 
                  checked={false}
                  disabled={pending}
                  onChange={() => verifyId.mutate(v.id)}
                  className="mt-0.5"
                />
                <div className="leading-tight">
                  <p className="font-medium">ID Verified — {name}</p>
                  <p className="text-xs">
                    Confirm you have checked this visitor's photo ID (driver's license,
                    passport, etc.). Required before the badge can print (PRD VMS-CI-005).
                  </p>
                </div>
                {pending && <Spinner className="ml-auto text-current" />}
              </label>
            )
          })}
        </div>
      )}

      {/* Not yet with the approvers: the first hand-off failed. */}
      {awaitingSubmit && (
        <div className="mt-6 rounded-lg border border-warning-line bg-warning-soft p-4 text-sm text-warning-fg">
          <p className="font-semibold">Not sent for approval yet</p>
          {/* The reason when it is known (PRD 2.1.5, ISS-0406); after a failed Submit it is below. */}
          {!(visit.approval_submit_error && submit.error) && (
            <p className="mt-0.5 text-xs">
              {visit.approval_submit_error
                ?? 'The approval service did not accept this visit when it was created.'}
              {' '}The visit is saved, but nobody has been asked to approve it and the badge cannot print
              until it is submitted.
            </p>
          )}
          {canManage && (
            <Button size="sm"
              onClick={() => submit.mutate()}
              disabled={submit.isPending}
              className="mt-3"
              loading={submit.isPending} icon={<Send className="h-4 w-4" />}
            >
              Submit for approval
            </Button>
          )}
          {submit.error && <p className="mt-2 text-xs text-danger-fg">{submit.error.message}</p>}
        </div>
      )}

      {/* Returned for edit: show why, let the Host fix it and resubmit. */}
      {returnedForEdit && (
        <div className="mt-6 rounded-lg border border-warning-line bg-warning-soft p-4 text-sm text-warning-fg">
          <p className="flex items-center gap-1.5 font-semibold">
            <Undo2 className="h-4 w-4" />
            Returned for edit{visit.approval_note?.actor_name ? ` by ${visit.approval_note.actor_name}` : ''}
          </p>
          {visit.approval_note?.comment && (
            <p className="mt-1 whitespace-pre-line rounded border border-warning-line bg-surface px-3 py-2 text-sm text-fg">
              {visit.approval_note.comment}
            </p>
          )}
          {canManage ? (
            <div className="mt-3 flex flex-wrap gap-2">
              <Button variant="secondary" size="sm"
                onClick={() => setShowEdit(true)}
               
              >
                <Pencil className="h-4 w-4" /> Edit visit
              </Button>
              <Button size="sm"
                onClick={() => submit.mutate()}
                disabled={submit.isPending}
               
                loading={submit.isPending} icon={<Send className="h-4 w-4" />}
              >
                Submit for approval
              </Button>
            </div>
          ) : (
            <p className="mt-1 text-xs">Waiting for the person who booked it, or the Host, to edit and resubmit.</p>
          )}
          {submit.error && <p className="mt-2 text-xs text-danger-fg">{submit.error.message}</p>}
        </div>
      )}

      {/* Rejected: the visit shows as Cancelled; say who rejected it and why. */}
      {visit.status === 'cancelled' && visit.approval_status === 'rejected' && visit.approval_note && (
        <div className="mt-6 rounded-lg border border-danger-line bg-danger-soft p-4 text-sm text-danger-fg">
          <p className="font-semibold">
            Rejected{visit.approval_note.actor_name ? ` by ${visit.approval_note.actor_name}` : ''}
          </p>
          {visit.approval_note.comment && (
            <p className="mt-1 whitespace-pre-line text-fg">{visit.approval_note.comment}</p>
          )}
        </div>
      )}

      {/* Approval panel — only when I'm the assigned approver. */}
      {isPendingApproval && myTaskForThisVisit && (
        <div className="mt-6 rounded-lg border border-primary-200 bg-primary-50/40 p-4">
          <p className="flex items-center gap-1.5 text-sm font-semibold text-primary-700">
            <ShieldCheck className="h-4 w-4" />
            This visit needs your approval ({vmsRoleLabel(myTaskForThisVisit.assigned_role)})
          </p>
          <p className="mt-0.5 text-xs text-fg-secondary">
            Review the visitor + host + access area, then approve, return for
            edit, or reject.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button variant="success" size="sm"
              onClick={() => { setApprovalKind('approve'); setApprovalComment('') }}
              disabled={action.isPending}
             
            >
              <ThumbsUp className="h-4 w-4" />
              Approve
            </Button>
            <Button variant="warning-outline" size="sm"
              onClick={() => { setApprovalKind('return'); setApprovalComment('') }}
              disabled={action.isPending}
             
            >
              <Undo2 className="h-4 w-4" />
              Return for edit
            </Button>
            <Button variant="danger-outline" size="sm"
              onClick={() => { setApprovalKind('reject'); setApprovalComment('') }}
              disabled={action.isPending}
             
            >
              <ThumbsDown className="h-4 w-4" />
              Reject
            </Button>
          </div>
        </div>
      )}

      {showEdit && <EditVisitModal visit={visit} onClose={() => setShowEdit(false)} />}

      {/* Health declaration modal */}
      {declaringVisitor && (
        <HealthDeclForm
          visitId={visit.id}
          visitorId={declaringVisitor.id}
          visitorName={declaringVisitor.name}
          onClose={() => setDeclaringVisitor(null)}
        />
      )}

      {viewDecl && (
        <HealthDeclView
          visitorName={viewDecl.name}
          result={viewDecl.decl.result}
          answers={viewDecl.decl.questionnaire_data.answers}
          signature={viewDecl.decl.signature}
          submittedAt={viewDecl.decl.updated_at}
          onClose={() => setViewDecl(null)}
        />
      )}

      {/* Check-out modal */}
      {showCheckoutModal && (
        <CheckOutConfirm
          visit={visit}
          visitor={visitor}
          host={host}
          isPending={checkOut.isPending}
          error={checkOut.error}
          onCancel={() => { setShowCheckoutModal(false); checkOut.reset() }}
          onConfirm={(payload) => checkOut.mutate(payload, {
            onSuccess: () => setShowCheckoutModal(false),
          })}
        />
      )}

      {/* Reprint modal */}
      {showReprintModal && (
        <Modal
          open
          onClose={() => { setShowReprintModal(false); setReprintReason('') }}
          title="Reprint badge"
          // Closes by Cancel / the close button only (no Escape, no backdrop), as before.
          closeOnEscape={false}
          size="full"
          className="max-w-md"
          footer={<>
            <Button variant="secondary" size="sm" type="button"
              onClick={() => { setShowReprintModal(false); setReprintReason('') }}
            >
              Cancel
            </Button>
            <Button size="sm" type="button"
              onClick={onReprintSubmit}
              disabled={!reprintReason.trim()}
            >
              Reprint
            </Button>
          </>}
        >
          <div>
            <p className="mt-1 text-xs text-fg-muted">
              Reprints are logged. Tell us why a new badge is needed.
            </p>
            <Textarea
              value={reprintReason}
              onChange={(e) => setReprintReason(e.target.value)}
              rows={3}
              placeholder="Damaged badge / lost / info change / …"
              className="mt-3 w-full"
              autoFocus
            />
          </div>
        </Modal>
      )}

      {/* Approval modal — comment is required for reject/return, optional for approve. */}
      {approvalKind && (
        <Modal
          open
          onClose={() => { setApprovalKind(null); setApprovalComment(''); action.reset() }}
          busy={action.isPending}
          title={approvalKind === 'approve' ? 'Approve visit' : approvalKind === 'return' ? 'Return for edit' : 'Reject visit'}
          // Closes by Cancel / the close button only (no Escape, no backdrop), as before.
          closeOnEscape={false}
          size="full"
          className="max-w-md"
          footer={<>
            <Button variant="secondary" size="sm" type="button"
              onClick={() => { setApprovalKind(null); setApprovalComment(''); action.reset() }}
              disabled={action.isPending}
            >
              Cancel
            </Button>
            <Button
              type="button"
              size="sm"
              variant={approvalKind === 'approve' ? 'success' : approvalKind === 'reject' ? 'danger' : 'warning'}
              onClick={() => action.mutate(
                { action: approvalKind, comment: approvalComment.trim() || undefined,
                  expected_step: stepOnScreen(visit) },
                { onSuccess: () => { setApprovalKind(null); setApprovalComment('') } },
              )}
              disabled={
                action.isPending
                || (approvalKind !== 'approve' && !approvalComment.trim())
              }
              loading={action.isPending}
            >
              Confirm
            </Button>
          </>}
        >
          <div>
            <p className="mt-1 text-xs text-fg-muted">
              {approvalKind === 'approve'
                ? 'Optional comment — visible in the visit history.'
                : 'Tell the requester why so they can fix it.'}
            </p>
            <Textarea
              value={approvalComment}
              onChange={(e) => setApprovalComment(e.target.value)}
              rows={3}
              placeholder={
                approvalKind === 'approve'
                  ? 'Optional note…'
                  : 'Reason (required)…'
              }
              className="mt-3 w-full"
              autoFocus
            />
            {action.error && (
              <p className="mt-3 text-xs text-danger-fg">{action.error.message}</p>
            )}
          </div>
        </Modal>
      )}
    </div>
  )
}

// ── Bits ────────────────────────────────────────────────────────────────────-

/** A titled block of the visit: the Shell card with its title row. */
function InfoCard({
  title, icon, children, className,
}: { title: string; icon?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <ShellCard inset className={className}>
      <CardHeader><CardTitle icon={icon}>{title}</CardTitle></CardHeader>
      <CardContent className="divide-y divide-line-subtle py-3">{children}</CardContent>
    </ShellCard>
  )
}

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-3 py-1.5 text-sm">
      <span className="text-fg-muted">{label}</span>
      <span className="font-medium text-fg">{value}</span>
    </div>
  )
}

function ComplianceGate({ primary, extras }: { primary: Visitor; extras: Visitor[] }) {
  const visitors = [primary, ...extras]
  // Surface a single status line per visitor; deep-link to their compliance
  // page if either gate is stale so HR / Janitor can clear it from here.
  const allClear = visitors.every(
    (v) => isComplianceFresh(v.safety_training_confirmed_at)
        && isComplianceFresh(v.ppe_issued_at),
  )

  if (allClear) {
    return (
      <p className="mt-6 flex items-center gap-1.5 rounded-md border border-success-line bg-success-soft px-3 py-2 text-xs text-success-fg">
        <ShieldCheck className="h-4 w-4" />
        Training + PPE up to date for all visitors on this appointment.
      </p>
    )
  }

  return (
    <div className="mt-6 rounded-md border border-warning-line bg-warning-soft p-3 text-sm text-warning-fg">
      <p className="flex items-center gap-1.5 font-medium">
        <HardHat className="h-4 w-4" />
        Training / PPE confirmation required
      </p>
      <p className="mt-1 text-xs">
        GMP, Laboratory and Entire Plant access need a fresh training + PPE record (within 12
        months) for every visitor. Confirmations are done by HR (training)
        and Janitor (PPE) on the visitor's compliance page.
      </p>
      <ul className="mt-2 space-y-1 text-xs">
        {visitors.map((v) => {
          const tFresh = isComplianceFresh(v.safety_training_confirmed_at)
          const pFresh = isComplianceFresh(v.ppe_issued_at)
          if (tFresh && pFresh) {
            return (
              <li key={v.id} className="text-success-fg">
                <Check aria-hidden className="mr-1 inline h-3.5 w-3.5" />{v.first_name} {v.last_name} — training + PPE on file
              </li>
            )
          }
          return (
            <li key={v.id}>
              <Link
                to={`/visitor/${v.id}/compliance`}
                className="text-primary-700 hover:underline"
              >
                {v.first_name} {v.last_name}
              </Link>
              {' '}
              <span className="text-warning-fg">
                — pending: {[!tFresh && 'training', !pFresh && 'PPE'].filter(Boolean).join(' + ')}
              </span>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
