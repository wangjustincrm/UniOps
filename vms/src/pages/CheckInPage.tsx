/** Check-in page of an invitation visit (/check-in/<token>), opened by the
 *  Host's phone camera from the visitor's personal QR code. Needs a login
 *  (AppLayout sends anyone without a session to the Portal and back) and
 *  shows the visit only to someone who may see it.
 *
 *  GMP-grade zones: the visitor confirms with one tap the health answers
 *  their contact gave, or answers the questions again if something changed.
 *  Then the Host prints the badge on the existing badge page (which also
 *  checks in). A checked-in visitor is checked out here too. */
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { AlertCircle, CheckCircle2, Printer, RotateCw, ShieldAlert, ShieldCheck } from 'lucide-react'
import { Badge, Button, Card, Checkbox, Spinner, docTabTitle, formatDateTime } from '@uniops/shell'
import { useDocTabTitle } from '@/components/BackLink'
import { CheckOutConfirm } from '@/components/CheckOutConfirm'
import { HealthDeclForm } from '@/components/HealthDeclForm'
import { StatusBadge } from '@/components/StatusBadge'
import { formatDate } from '@/lib/utils'
import { useCheckOutVisit, useFeatures, useUserBrief, useVerifyVisitorId, useVisit, useVisitor } from '@/services/api'
import { useCheckIn, useConfirmDeclaration, type CheckInView } from '@/services/invitations'

export default function CheckInPage() {
  const { token } = useParams<{ token: string }>()
  const { data: view, isLoading, error, refetch } = useCheckIn(token)
  useDocTabTitle(docTabTitle('Check-in', {
    loading: isLoading, found: !!view, number: view && `${view.first_name} ${view.last_name}`, prefix: 'Check-in ',
  }))

  if (isLoading) return <div className="flex justify-center py-16"><Spinner /></div>
  if (error || !view) {
    return (
      <div className="mx-auto max-w-md rounded-md border border-danger-line bg-danger-soft p-4 text-sm text-danger-fg">
        <p className="flex items-center gap-2 font-medium">
          <AlertCircle className="h-4 w-4" />
          {error?.message ?? 'Visit not found'}
        </p>
        <p className="mt-1 text-xs">The QR code may belong to a visit you cannot see. Ask the visitor's Host.</p>
      </div>
    )
  }
  return <CheckInBody token={token ?? ''} view={view} reload={() => void refetch()} />
}

function CheckInBody({ token, view, reload }: { token: string; view: CheckInView; reload: () => void }) {
  const navigate = useNavigate()
  const confirm = useConfirmDeclaration(token)
  const verifyId = useVerifyVisitorId()
  const { data: visit } = useVisit(view.visit_id)
  const { data: features } = useFeatures()
  const { data: visitor } = useVisitor(view.visitor_id)
  const { data: host } = useUserBrief(visit?.host_id)
  const checkOut = useCheckOutVisit(view.visit_id)
  const [declaring, setDeclaring] = useState(false)
  const [checkingOut, setCheckingOut] = useState(false)

  const decl = view.declaration
  const beforeArrival = view.status === 'confirmed'
  const canConfirm = beforeArrival && !!decl && decl.filled_by_contact && decl.result === 'passed' && !decl.confirmed_today
  const name = `${view.first_name} ${view.last_name}`

  return (
    <div className="mx-auto max-w-md space-y-4">
      <Card inset className="p-4">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <h1 className="text-lg font-semibold text-fg">{name}</h1>
            {view.company_name && <p className="text-sm text-fg-secondary">{view.company_name}</p>}
          </div>
          <StatusBadge status={view.status} />
        </div>
        <dl className="mt-3 space-y-1 text-sm">
          <Line label="Date" value={formatDate(view.visit_date)} />
          <Line label="Planned arrival" value={formatDateTime(view.planned_arrival)} />
          <Line label="Area" value={view.zone_label} />
          <Line label="Host" value={view.host_name || '—'} />
          {view.actual_arrival && <Line label="Checked in" value={formatDateTime(view.actual_arrival)} />}
        </dl>
        <p className="mt-3 flex gap-3 text-xs">
          <Link to={`/${view.visit_id}`} className="text-primary-700 hover:underline">Open the visit</Link>
          {view.invitation_id && features?.invitations && (
            <Link to={`/invitations/${view.invitation_id}`} className="text-primary-700 hover:underline">Open the invitation</Link>
          )}
        </p>
      </Card>

      {beforeArrival && view.missing.length > 0 && (
        <Card inset className="border-warning-line bg-warning-soft p-4 text-sm text-warning-fg">
          <p className="font-medium">Still needed before the badge</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-5">
            {view.missing.map((m) => <li key={m}>{m}</li>)}
          </ul>
        </Card>
      )}

      {beforeArrival && !view.id_verified && (
        <label className="flex cursor-pointer items-start gap-3 rounded-md border border-warning-line bg-surface p-4 text-sm">
          <Checkbox
            checked={false}
            disabled={verifyId.isPending}
            onChange={() => verifyId.mutate(view.visitor_id, { onSuccess: reload })}
            className="mt-0.5"
          />
          <span>
            <span className="font-medium text-fg">ID verified — {name}</span>
            <span className="block text-xs text-fg-muted">I have checked this visitor's photo ID.</span>
          </span>
          {verifyId.isPending && <Spinner className="ml-auto" />}
        </label>
      )}

      {view.health_required && (
        <Card inset className="p-4">
          <p className="flex items-center gap-1.5 text-sm font-semibold text-fg">
            {view.health_decl_status === 'passed'
              ? <ShieldCheck className="h-4 w-4 text-success-fg" />
              : <ShieldAlert className={`h-4 w-4 ${view.health_decl_status === 'failed' ? 'text-danger-fg' : 'text-warning-fg'}`} />}
            Health declaration
            {decl && (
              <Badge size="sm" variant={decl.result === 'passed' ? 'success' : 'danger'} className="ml-auto">
                {decl.result === 'passed' ? 'Passed' : 'Failed'}
              </Badge>
            )}
          </p>

          {!decl && (
            <p className="mt-2 text-sm text-fg-secondary">
              No answers yet. Hand the phone to the visitor to answer the questions.
            </p>
          )}

          {decl && (
            <>
              <p className="mt-2 text-xs text-fg-muted">
                {decl.filled_by_contact ? 'Answers given by their contact on the registration form:' : 'Answers:'}
              </p>
              <ul className="mt-1 divide-y divide-line-subtle text-sm">
                {decl.answers.map((a) => (
                  <li key={a.id} className="flex justify-between gap-3 py-1.5">
                    <span className="text-fg-secondary">{a.text}</span>
                    <span className={`shrink-0 font-semibold capitalize ${a.answer === 'yes' ? 'text-danger-fg' : 'text-fg'}`}>{a.answer}</span>
                  </li>
                ))}
              </ul>
              {decl.filled_by_contact && decl.confirmed_today && (
                <p className="mt-2 flex items-center gap-1.5 text-xs text-success-fg">
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  Confirmed by the visitor {decl.visitor_confirmed_at ? formatDateTime(decl.visitor_confirmed_at) : ''}
                  {decl.confirmed_by_name ? ` (on ${decl.confirmed_by_name}'s phone)` : ''}
                </p>
              )}
              {decl.result === 'failed' && (
                <p className="mt-2 text-xs text-danger-fg">
                  This visitor cannot enter this area today. Other visitors are not affected.
                </p>
              )}
            </>
          )}

          {canConfirm && (
            <Button size="lg" variant="success" className="mt-3 w-full"
              onClick={() => confirm.mutate()}
              disabled={confirm.isPending}
              loading={confirm.isPending}
              icon={<CheckCircle2 className="h-5 w-5" />}
            >
              I confirm these answers are true today
            </Button>
          )}
          {beforeArrival && (
            <Button size="md" variant={decl ? 'secondary' : 'primary'} className="mt-2 w-full"
              onClick={() => setDeclaring(true)}
              disabled={confirm.isPending}
              icon={decl ? <RotateCw className="h-4 w-4" /> : <ShieldCheck className="h-4 w-4" />}
            >
              {decl ? 'Something changed: answer again' : 'Answer the health questions'}
            </Button>
          )}
          {confirm.error && <p className="mt-2 text-xs text-danger-fg">{confirm.error.message}</p>}
        </Card>
      )}

      {beforeArrival && (
        <Button size="lg" className="w-full"
          onClick={() => navigate(`/badge/${view.visit_id}`)}
          disabled={!view.can_print}
          icon={<Printer className="h-5 w-5" />}
        >
          Print badge &amp; check in
        </Button>
      )}

      {view.status === 'checked_in' && (
        <Button size="lg" className="w-full" onClick={() => { checkOut.reset(); setCheckingOut(true) }}
          disabled={!visit}>
          Check out
        </Button>
      )}

      {declaring && (
        <HealthDeclForm
          visitId={view.visit_id}
          visitorId={view.visitor_id}
          visitorName={name}
          onClose={() => { setDeclaring(false); reload() }}
          onSubmitted={reload}
        />
      )}

      {checkingOut && visit && (
        <CheckOutConfirm
          visit={visit}
          visitor={visitor}
          host={host}
          isPending={checkOut.isPending}
          error={checkOut.error}
          onCancel={() => { setCheckingOut(false); checkOut.reset() }}
          onConfirm={(payload) => checkOut.mutate(payload, {
            onSuccess: () => { setCheckingOut(false); reload() },
          })}
        />
      )}
    </div>
  )
}

function Line({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-3">
      <dt className="text-fg-muted">{label}</dt>
      <dd className="text-right font-medium text-fg">{value}</dd>
    </div>
  )
}
