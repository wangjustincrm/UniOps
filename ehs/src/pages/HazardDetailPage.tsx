/**
 * One hazard, every field, read-only.
 *
 * ★ Round 12, HAZ-04 / 09 / 10 and the default Kirk accepted: "Workers,
 * supervisors and HSE get one read-only hazard page with every field." There
 * was no page for a single hazard: the register showed a summary line and the
 * edit form, so a worker saw neither the causes nor the corrective actions
 * (14 causes and 8 CAPAs on dev were on file and on no screen), and a link to
 * a hazard dropped somebody into the whole register.
 *
 * Someone who cannot write hazards reaches one once it has been assessed
 * (Q11); before that the server answers 404.
 */
import RiskAssessmentSection from '@/components/RiskAssessmentSection'
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTabTitle } from '@uniops/shell'
import { ehsRoutes } from '@/app/routes'
import { api, ApiError } from '@/lib/api'
import { formatDate, formatDateTime } from '@/lib/formatDate'
import { usePermissions } from '@/hooks/usePermissions'
import { useEquipmentName } from '@/components/EquipmentSelect'
import { ActionHistory } from '@/components/ActionHistory'
import { ChangeHistory } from '@/components/ChangeHistory'
import { RecordPhotos } from '@/components/RecordPhotos'
import { RatingBadge } from '@/components/RiskScoring'
import { HseReviewCheck } from '@/components/HseReviewCheck'
import { Card, ErrorNote, inputClass, LoadFailedNote, LoadProblem, SectionTitle } from '@/components/ui'
import { CONTROL_LEVELS, HazardForm, hazardKinds, type Hazard } from '@/pages/HazardsPage'

interface Cause { id: string; cause_type: string; label: string; note: string | null }
interface CauseTree { immediate: Cause[]; root: Cause[] }

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-0.5 sm:grid-cols-[11rem_1fr] sm:gap-3">
      <dt className="text-xs font-medium text-neutral-500">{label}</dt>
      <dd className="whitespace-pre-wrap text-sm text-neutral-900">{children}</dd>
    </div>
  )
}

/**
 * ★ Round 19 answer, hazards: "mark this item closed." HSE's review closes a
 * hazard whose corrective actions are all done, and it is read-only from then
 * on. Reopen is HSE's and asks why; the reason goes on its History of changes,
 * and the hazard is open again so more corrective actions can be added.
 */
function ReopenHazard({ hazardId, onDone }: { hazardId: string; onDone: () => void }) {
  const queryClient = useQueryClient()
  const [asking, setAsking] = useState(false)
  const [reason, setReason] = useState('')
  const reopen = useMutation({
    mutationFn: () => api.post(`/api/v1/hazards/${hazardId}/reopen`, { reason: reason.trim() }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['hazard', hazardId] })
      queryClient.invalidateQueries({ queryKey: ['hazards'] })
      queryClient.invalidateQueries({ queryKey: ['change-log'] })
      setAsking(false); setReason(''); onDone()
    },
  })
  if (!asking) {
    return (
      <button type="button" onClick={() => setAsking(true)}
              className="inline-flex min-h-[40px] items-center rounded-lg border border-neutral-300 bg-white px-3 text-sm font-medium text-neutral-700">
        Reopen
      </button>
    )
  }
  return (
    <div className="w-full rounded-lg border border-neutral-200 bg-white p-3">
      <label htmlFor="reopen-reason" className="mb-1 block text-xs font-medium text-neutral-700">
        Why is it being reopened?
      </label>
      <textarea id="reopen-reason" rows={2} className={inputClass} value={reason}
                onChange={(e) => setReason(e.target.value)} maxLength={500} />
      <div className="mt-2 flex gap-2">
        <button type="button" disabled={reason.trim().length < 3 || reopen.isPending}
                onClick={() => { if (!reopen.isPending) reopen.mutate() }}
                className="inline-flex min-h-[40px] items-center rounded-lg bg-primary-600 px-3 text-sm font-medium text-white disabled:opacity-50">
          Reopen the hazard
        </button>
        <button type="button" onClick={() => { setAsking(false); setReason('') }}
                className="inline-flex min-h-[40px] items-center rounded-lg border border-neutral-300 bg-white px-3 text-sm font-medium text-neutral-700">
          Cancel
        </button>
      </div>
      <ErrorNote error={reopen.error} />
    </div>
  )
}

export default function HazardDetailPage() {
  const { id = '' } = useParams()
  const { can, roles } = usePermissions()
  const queryClient = useQueryClient()
  const isHse = roles.includes('ehs_manager')
  const [editing, setEditing] = useState(false)
  const hazard = useQuery({
    queryKey: ['hazard', id],
    queryFn: () => api.get<Hazard>(`/api/v1/hazards/${id}`),
    enabled: Boolean(id),
  })
  const causes = useQuery({
    queryKey: ['hazard', id, 'causes'],
    queryFn: () => api.get<CauseTree>(`/api/v1/hazards/${id}/causes`),
    enabled: Boolean(id) && hazard.isSuccess,
  })
  useTabTitle(ehsRoutes, hazard.data?.hazard_no)
  const equipment = useEquipmentName(hazard.data?.equipment_id)

  if (hazard.isLoading) return <p className="p-4 text-sm text-neutral-500">Loading…</p>
  // ★ Q11: someone who cannot write hazards is answered 404 until it has been
  // assessed. "No longer exists" would be untrue; say why it is not shown.
  if (hazard.isError && !can('ehs.action.write') && hazard.error instanceof ApiError && hazard.error.status === 404) {
    return (
      <div className="p-4 text-sm text-neutral-600">
        This hazard is shown once it has been assessed.{' '}
        <Link to="/hazards" className="font-medium text-primary-700 hover:underline">Hazard register</Link>
      </div>
    )
  }
  if (hazard.isError || !hazard.data) return <LoadProblem error={hazard.error ?? null} noun="hazard" />
  const h = hazard.data
  const closed = h.status === 'closed'
  // ★ Round 19: a closed hazard is read-only until HSE reopens it.
  const mayWrite = can('ehs.action.write') && !closed
  const kinds = hazardKinds(h)
  const level = CONTROL_LEVELS.find((c) => c.key === h.control_level)?.label ?? h.control_level

  return (
    <div className="mx-auto max-w-3xl p-4">
      <Link to="/hazards" className="text-xs font-medium text-primary-700 hover:underline">
        ← Hazard register
      </Link>
      <div className="mb-3 mt-2 flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <p className="font-mono text-xs text-neutral-500">{h.hazard_no}</p>
          <h1 className="text-lg font-bold text-neutral-900">{h.title}</h1>
        </div>
        <div className="flex flex-col items-end gap-1">
          <RatingBadge rating={h.current_rating} />
          {h.residual_rating && (
            <span className="text-[11px] text-neutral-500">
              after controls: <span className="capitalize">{h.residual_rating}</span>
            </span>
          )}
          <span className="rounded-full bg-neutral-100 px-2 py-0.5 text-[11px] font-semibold capitalize text-neutral-600">
            {h.status}
          </span>
        </div>
      </div>
      {closed && (
        <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-neutral-200 bg-neutral-50 px-3 py-2">
          <p className="flex-1 text-xs text-neutral-600">
            Closed: HSE reviewed it with every corrective action done. It cannot be changed
            {isHse ? ' until it is reopened.' : ' unless HSE reopens it.'}
          </p>
          {isHse && (
            <ReopenHazard hazardId={h.id}
                          onDone={() => queryClient.invalidateQueries({ queryKey: ['hse-review'] })} />
          )}
        </div>
      )}
      {mayWrite && (
        <div className="mb-3 flex gap-2">
          {/* ★ Edited here. It went back to the register with ?edit=, which
              found the hazard in the list it had loaded — the latest 300 not
              eliminated — and did nothing for any other (review M4). */}
          <button type="button" onClick={() => setEditing(true)}
                  className="inline-flex min-h-[40px] items-center rounded-lg border border-neutral-300 bg-white px-3 text-sm font-medium text-neutral-700">
            Edit
          </button>
        </div>
      )}

      {/* ★ UAT 18: HSE's review, ticked on the hazard itself. More corrective
          actions are added with Edit as before; one raised asks for the review
          again when it closes. */}
      <HseReviewCheck docType="ehs_haz" docId={h.id} className="mb-3" />

      <Card>
        <dl className="flex flex-col gap-2.5">
          <Row label="Recorded">
            {formatDateTime(h.created_at)}{h.created_by_name && ` by ${h.created_by_name}`}
          </Row>
          {h.revised_at && (
            <Row label="Last revised on">
              {formatDateTime(h.revised_at)}{h.revised_by_name && ` by ${h.revised_by_name}`}
            </Row>
          )}
          <Row label="Owner">{h.owner_name ?? '—'}</Row>
          {/* UAT 14: who else took part in the assessment. */}
          {(h.helpers ?? []).length > 0 && (
            <Row label="Also took part">{h.helpers!.map((p) => p.name).join(', ')}</Row>
          )}
          <Row label="Kind">{kinds.length ? kinds.join(', ') : '—'}</Row>
          <Row label="Where">{h.location_path ?? '—'}{h.department_name && ` · ${h.department_name}`}</Row>
          <Row label="Equipment">{equipment ?? '—'}</Row>
          <Row label="Description">{h.description || '—'}</Row>
          <Row label="What was found">{h.findings || '—'}</Row>
          <Row label="Controls">
            {(h.hazard_controls ?? []).length > 0 && (
              <span className="block">{h.hazard_controls!.map((c) => c.label).join(', ')}</span>
            )}
            {h.existing_controls && <span className="block">{h.existing_controls}</span>}
            {!(h.hazard_controls ?? []).length && !h.existing_controls && '—'}
          </Row>
          {/* UAT 15, TC-15: PPE, beside the controls. */}
          <Row label="PPE">{(h.hazard_ppe ?? []).length ? h.hazard_ppe!.map((p) => p.label).join(', ') : '—'}</Row>
          <Row label="Kind of control">{level ?? 'Not stated'}</Row>
          <Row label="Identified">{h.identified_on ? formatDate(h.identified_on) : '—'}</Row>
          <Row label="Review due">{h.review_due_on ? formatDate(h.review_due_on) : '—'}</Row>
        </dl>
      </Card>

      {/* ★ UAT 15: the risk assessment's button with what was assessed under
          it, as on an incident (it was a button at the top and a list at the
          bottom of the page). */}
      <RiskAssessmentSection sourceType="hazard" sourceId={h.id} mayAssess={mayWrite} className="mt-5"
        hazard={{ id: h.id, hazard_no: h.hazard_no, title: h.title, kinds }}
        emptyNote="This hazard has not been scored against the matrix yet." />

      <section className="mt-5">
        <SectionTitle className="mb-2">Causes</SectionTitle>
        {causes.isError ? <LoadFailedNote what="the causes" /> : (
          <div className="grid gap-3 sm:grid-cols-2">
            {(['immediate', 'root'] as const).map((kind) => (
              <div key={kind}>
                <p className="mb-1 text-xs font-semibold text-neutral-700">
                  {kind === 'immediate' ? 'Immediate causes' : 'Root causes'}
                </p>
                {(causes.data?.[kind] ?? []).length ? (
                  <ul className="flex flex-col gap-1 text-sm text-neutral-800">
                    {causes.data![kind].map((c) => (
                      <li key={c.id}>
                        {c.label}
                        {c.note && <span className="block text-xs text-neutral-500">{c.note}</span>}
                      </li>
                    ))}
                  </ul>
                ) : <p className="text-sm text-neutral-500">None recorded.</p>}
              </div>
            ))}
          </div>
        )}
      </section>

      <ActionHistory sourceType="hazard" sourceId={h.id} title="Corrective actions" />


      <RecordPhotos type="hazard" ownerId={h.id} canAdd={mayWrite} />

      <section className="mt-5">
        <ChangeHistory table="ehs_hazards" rowId={h.id} />
      </section>

      {editing && <HazardForm key={h.id} existing={h} onClose={() => setEditing(false)} />}
    </div>
  )
}
