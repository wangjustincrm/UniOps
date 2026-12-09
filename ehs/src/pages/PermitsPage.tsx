/**
 * Work permits — confined space, hot work, height, lockout, excavation, live
 * electrical.
 *
 * The page is built around one question and answers it before anything else:
 * what is open right now. A permit board in a workshop is read by somebody
 * walking past who needs to know whether a space is occupied, and that has to
 * be the first thing on screen rather than something behind a filter.
 *
 * The second idea is that the system refuses rather than warns. A permit
 * cannot be issued with an unticked precaution, a failing or stale gas test, or
 * a missing signature — and the whole list of what is outstanding is shown at
 * once, because sending somebody round the loop five times is how a checklist
 * turns into a formality.
 *
 * Status shown here is always the computed one. A permit that ran out at 18:00
 * reads as expired at 18:01 whether or not the server's sweep has run; "the
 * board still says ACTIVE" is how a crew re-enters a space on yesterday's
 * authorisation.
 */
import { EquipmentName } from '@/components/EquipmentSelect'
import EquipmentMultiSelect, {
  equipmentSummary, type EquipmentPick,
} from '@/components/EquipmentMultiSelect'
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useTabTitle } from '@uniops/shell'
import { ehsRoutes } from '@/app/routes'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle, Check, ClipboardCheck, Gauge, Plus, ShieldCheck, X,
} from 'lucide-react'
import { api, ApiError } from '@/lib/api'
import { Pagination, SearchBox, useListView, DateRangeFilter } from '@/components/ListView'
import QrPanel from '@/components/QrPanel'
import { formatDateTime } from '@/lib/formatDate'
import { usePermissions } from '@/hooks/usePermissions'
import { useMyProfile } from '@/hooks/useMyProfile'
import { useEhsAuth } from '@/store/auth'
import { LocationSelect } from '@/components/LocationSelect'
import { PersonPicker, EMPTY_PERSON, type PersonValue } from '@/components/PersonPicker'
import { SignaturePad } from '@/components/SignaturePad'
import { VocabularyMultiSelect } from '@/components/VocabularyPicker'
import { PhotoCapture } from '@/components/PhotoCapture'
import { RecordPhotos, uploadPhotos } from '@/components/RecordPhotos'
import type { CompressedImage } from '@/lib/imageCompress'
import {
  Card, Empty, ErrorNote, Field, inputClass, LoadFailedNote, PageHeader, primaryButton,
  secondaryButton, SectionTitle, Tabs,
} from '@/components/ui'
// ★ Round 20: HSE's paper confined space and group LOTO permits.
import { PaperForm } from '@/components/permits/PaperForm'
import { CsCloseDialog } from '@/components/permits/CsCloseDialog'
import {
  FORM_CS, FORM_LOTO, formOf, usePaper, usePaperLists,
} from '@/components/permits/paper'

interface Precaution { key: string; label: string; help?: string }
interface PermitType {
  id: string; code: string; name: string; description: string | null
  precautions: Precaution[]; requires_gas_test: boolean
  required_signatures: string[]; max_duration_hours: number
  requires_all_gases?: boolean
}
interface Permit {
  id: string; permit_no: string; type_id: string | null; type_label: string
  work_description: string; location_id: string | null; location_path: string | null
  equipment_id?: string | null
  /** ★ Round 23: every machine named, in order; the first is equipment_id. */
  equipment_items?: EquipmentPick[]
  department_name: string | null; contractor_company: string | null
  requested_by: string | null; requested_by_name: string | null
  valid_from: string | null; valid_to: string | null
  /** {key: true} while prepared; {key: wording} once issued (round 7). */
  precautions_confirmed: Record<string, boolean | string>
  issued_at: string | null; issued_by_name: string | null
  suspended_reason: string | null
  closed_at: string | null; closed_by_name: string | null; closeout_note: string | null
  qr_token: string | null
  /** Round 12, PMT-01: picked from HSE's lists. */
  hazard_items?: { id: string; label: string }[]
  control_items?: { id: string; label: string }[]
  /** Round 20: the paper form's boxes; `details.form` names the paper. */
  details: Record<string, unknown>
  master_permit_id?: string | null
  /** Confined space: who is inside now. */
  inside_now?: string[]
  /** Group LOTO: how many are signed on, and so whether it is valid. */
  signed_on?: number | null
  loto_valid?: boolean | null
  status: string
  blockers: string[]
}
interface GasReading {
  id: string; taken_at: string; taken_by_name: string | null
  oxygen_pct: string | null; lel_pct: string | null
  h2s_ppm: string | null; co_ppm: string | null
  other_note: string | null; instrument: string | null
  place?: string | null; initials?: string | null
  is_acceptable: boolean; failed: string[]; is_fresh: boolean
}
interface Signature {
  id: string; phase: string; capacity: string; person_name: string
  person_role: string | null; external_company: string | null; signed_at: string
}

const CAPACITY_LABELS: Record<string, string> = {
  issuer: 'Issuer', receiver: 'Person in charge of the work',
  attendant: 'Attendant', gas_tester: 'Gas tester', fire_watch: 'Fire watch',
}

const STATUS: Record<string, { label: string; tone: string }> = {
  draft: { label: 'Draft', tone: 'bg-neutral-100 text-neutral-600' },
  scheduled: { label: 'Issued, not started', tone: 'bg-neutral-100 text-neutral-700' },
  issued: { label: 'Live', tone: 'bg-success-600 text-white' },
  suspended: { label: 'Suspended', tone: 'bg-warning-50 text-warning-700' },
  expired: { label: 'Expired', tone: 'bg-danger-600 text-white' },
  closed: { label: 'Closed', tone: 'bg-neutral-100 text-neutral-600' },
  cancelled: { label: 'Cancelled', tone: 'bg-neutral-100 text-neutral-500' },
}

const TABS = [
  { key: 'live', label: 'Open now' },
  { key: 'preparing', label: 'Being prepared' },
  { key: 'history', label: 'Finished' },
] as const
type TabKey = (typeof TABS)[number]['key']

export default function PermitsPage() {
  // ★ /permits/:id (task links, CAPA sources, the QR board) opens that permit.
  // It was found in the list of the latest 200 — so a worker's link to an
  // older one, or one not theirs, landed on the list in silence — and the tab
  // was shared, so a second link showed the first (B3/B4 review M3). It is
  // now fetched by its id, in a tab of its own.
  const { id: linked } = useParams()
  return linked ? <LinkedPermit id={linked} /> : <PermitList />
}

function LinkedPermit({ id }: { id: string }) {
  const { can } = usePermissions()
  const permit = useQuery({
    queryKey: ['permits', 'one', id],
    queryFn: () => api.get<Permit>(`/api/v1/permits/${id}`),
    refetchInterval: 30_000,
  })
  useTabTitle(ehsRoutes, permit.data?.permit_no)
  const back = (
    <Link to="/permits" className="text-sm font-medium text-primary-700 hover:underline">
      All work permits
    </Link>
  )
  if (permit.isPending) return <div className="p-4 text-sm text-neutral-500">Loading…</div>
  // ★ Re-review N2: only when there is nothing to show. A 30-second refresh
  // that failed once kept the permit but swapped the page for an error,
  // throwing away a gas reading or a signature half filled in.
  if (!permit.data) {
    const st = permit.error instanceof ApiError ? permit.error.status : 0
    return (
      <div className="p-4">
        <PageHeader title="Work permit" />
        <Empty>
          {st === 404 ? 'This permit no longer exists.'
            : st === 403 ? (can('ehs.permit.request')
              ? 'You can only open permits you raised.'
              : 'Your account cannot open work permits.')
              : 'The permit could not be loaded. Try again in a moment.'}
        </Empty>
        <div className="mt-3">{back}</div>
      </div>
    )
  }
  const p = permit.data
  return (
    <div className="p-4">
      <PageHeader title={`${p.type_label} · ${p.permit_no}`}
                  subtitle={[p.location_path, p.work_description].filter(Boolean).join(' · ')}>
        {back}
      </PageHeader>
      {permit.isError && (
        <p className="mb-2 rounded-lg bg-warning-50 px-3 py-2 text-xs text-warning-700">
          The permit could not be refreshed; what is shown may be out of date.
        </p>
      )}
      <Card className={'!p-0 ' + (p.status === 'expired' && !p.closed_at
        ? '!border-danger-400' : p.status === 'suspended' ? '!border-warning-400' : '')}>
        <div className="flex items-start gap-3 p-3.5" data-print-row="" data-print-target="">
          <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-neutral-400" aria-hidden />
          <span className="min-w-0 flex-1 text-xs text-neutral-500">
            {p.permit_no}<PermitEquipmentName permit={p} />
            {p.contractor_company && ` · ${p.contractor_company}`}
            {p.valid_to && <span className="mt-0.5 block">
              {validityNote(p)}
            </span>}
            {p.suspended_reason && <span className="mt-1 block font-medium text-warning-700">
              Suspended: {p.suspended_reason}
            </span>}
            <PaperNote permit={p} />
          </span>
          <StatusPill status={p.status} />
        </div>
        <PermitDetail permit={p} mayIssue={can('ehs.permit.issue')} />
      </Card>
    </div>
  )
}

function PermitList() {
  const { can } = usePermissions()
  const mayIssue = can('ehs.permit.issue')
  const [tab, setTab] = useState<TabKey>('live')
  const [creating, setCreating] = useState(false)
  const [open, setOpen] = useState<string | null>(null)

  // `list_permits` caps at 200 with no parameter to raise it.
  //
  // ★ It truncates by `created_at` while this page filters by `valid_from`.
  // The two are not the same field, so at the cap the date range would be
  // reading a set chosen on a different date — which is exactly the kind of
  // thing nobody would see. The pager says when the list came back full.
  const PERMIT_LIMIT = 200

  const permits = useQuery({
    queryKey: ['permits'],
    queryFn: () => api.get<Permit[]>('/api/v1/permits'),
    // A permit board goes stale in a way that matters. Thirty seconds is the
    // difference between "expired" showing up and somebody trusting the row.
    refetchInterval: 30_000,
  })

  const rows = permits.data ?? []
  const live = rows.filter((p) => p.status === 'issued' || p.status === 'suspended')
  // Issued for later is not open now: nobody may start on it yet.
  const preparing = rows.filter((p) => p.status === 'draft' || p.status === 'scheduled')
  const history = rows.filter(
    (p) => p.status === 'closed' || p.status === 'expired' || p.status === 'cancelled')
  const expiredOpen = rows.filter((p) => p.status === 'expired' && !p.closed_at)

  const shown = tab === 'live' ? live : tab === 'preparing' ? preparing : history
  // Searched within the tab rather than across all of them: somebody on
  // "Being prepared" is asking about those, and a hit from the history would
  // read as the filter having failed.
  const list = useListView(shown, (x) => [
    x.permit_no, x.type_label, x.work_description, x.location_path,
    x.contractor_company, x.requested_by_name, x.status,
    ...(x.equipment_items ?? []).map((e) => e.label),
  ], { dateOf: (x) => x.valid_from ?? x.issued_at })
  const tabs = TABS.map((t) => ({
    ...t,
    count: t.key === 'live' ? live.length
      : t.key === 'preparing' ? preparing.length : undefined,
  }))

  return (
    <div className="p-4">
      <PageHeader
        title="Work permits"
        subtitle="Confined space, hot work, height, lockout, excavation, live electrical"
      >
        <button type="button" className={primaryButton} onClick={() => setCreating(true)}>
          <Plus className="h-4 w-4" aria-hidden />
          Raise a permit
        </button>
      </PageHeader>

      {expiredOpen.length > 0 && (
        <div className="mb-4 rounded-xl border-l-4 border-danger-600 bg-danger-50 p-3.5">
          <p className="flex items-center gap-1.5 text-sm font-semibold text-danger-700">
            <AlertTriangle className="h-4 w-4" aria-hidden />
            {expiredOpen.length} permit{expiredOpen.length === 1 ? '' : 's'} ran out
            without being closed
          </p>
          <p className="mt-0.5 text-xs text-danger-700">
            Somebody has to confirm the area was left safe. Until that happens
            nobody knows whether the space is clear.
          </p>
        </div>
      )}

      {creating && <NewPermitForm onClose={() => setCreating(false)} />}

      <Tabs tabs={tabs} active={tab} onChange={setTab} />


      <SearchBox value={list.query} onChange={list.setQuery}

                 placeholder="Search by number, type, work, area, equipment or contractor">
        <DateRangeFilter {...list.dateFilter} />
      </SearchBox>


      {shown.length === 0 ? (
        <Empty>
          {tab === 'live'
            ? 'Nothing is open. No confined space, hot work or lockout is authorised right now.'
            : tab === 'preparing'
              ? 'Nothing being prepared.'
              : 'No finished permits yet.'}
        </Empty>
      ) : (
        <ul className="flex flex-col gap-2">
          {list.pageRows.map((p) => (
            <li key={p.id} data-print-row="" {...(open === p.id ? { 'data-print-target': '' } : {})}>
              <Card className={'!p-0 ' + (p.status === 'expired' && !p.closed_at
                ? '!border-danger-400' : p.status === 'suspended' ? '!border-warning-400' : '')}>
                <button type="button" data-print="keep" onClick={() => setOpen(open === p.id ? null : p.id)}
                        className="flex w-full items-start gap-3 p-3.5 text-left">
                  <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-neutral-400" aria-hidden />
                  <span className="min-w-0 flex-1">
                    <span className="block text-sm font-semibold text-neutral-900">
                      {p.type_label}
                    </span>
                    <span className="mt-0.5 block text-xs text-neutral-500">
                      {p.permit_no}
                      {p.location_path && ` · ${p.location_path}`}<PermitEquipmentName permit={p} />
                      {p.contractor_company && ` · ${p.contractor_company}`}
                    </span>
                    <span className="mt-1 block text-sm text-neutral-700">
                      {p.work_description}
                    </span>
                    {p.valid_to && (
                      <span className="mt-0.5 block text-xs text-neutral-500">
                        {validityNote(p)}
                      </span>
                    )}
                    {p.suspended_reason && (
                      <span className="mt-1 block text-xs font-medium text-warning-700">
                        Suspended: {p.suspended_reason}
                      </span>
                    )}
                    <PaperNote permit={p} />
                  </span>
                  <StatusPill status={p.status} />
                </button>

                {open === p.id && <PermitDetail permit={p} mayIssue={mayIssue} />}
              </Card>
            </li>
          ))}
        </ul>
      )}

      <Pagination page={list.page} pageCount={list.pageCount} total={list.total}
                  onPage={list.setPage} noun="permits"
                  capped={(permits.data ?? []).length >= PERMIT_LIMIT}
                  loaded={(permits.data ?? []).length} />
    </div>
  )
}

/** " · EQ-12 — Capper, EQ-14 — Filler +1 more" after the permit number. */
function PermitEquipmentName({ permit }: { permit: Permit }) {
  const items = permit.equipment_items ?? []
  // A permit read before round 23's list (none should remain) names one by id.
  if (!items.length) return <EquipmentName id={permit.equipment_id} />
  return <>{` · ${equipmentSummary(items)}`}</>
}

/** When it runs, in the words its status calls for. */
function validityNote(p: Permit): string {
  const until = formatDateTime(p.valid_to)
  if (p.status === 'scheduled') return `Starts ${formatDateTime(p.valid_from)}, until ${until}`
  if (p.status === 'draft') return `Until ${until}`
  return `${p.status === 'issued' ? 'Valid until' : 'Ran to'} ${until}`
}

/**
 * ★ Round 20: what the paper form says at a glance — who is inside a confined
 * space, and a group LOTO that nobody is signed on to: "If no one is signed
 * on, the LOTO is not valid."
 */
function PaperNote({ permit }: { permit: Permit }) {
  const form = formOf(permit)
  if (form === FORM_CS && (permit.inside_now?.length ?? 0) > 0) {
    return (
      <span className="mt-1 block text-xs font-semibold text-warning-700">
        Inside now: {permit.inside_now?.join(', ')}
      </span>
    )
  }
  if (form === FORM_LOTO) {
    return (
      <span className="mt-0.5 block text-xs text-neutral-500">
        {permit.status === 'issued' && (permit.loto_valid
          ? <>{permit.signed_on} signed on</>
          : <span className="font-semibold text-danger-700">Not valid: nobody signed on</span>)}
      </span>
    )
  }
  return null
}

function StatusPill({ status }: { status: string }) {
  const spec = STATUS[status] ?? { label: status, tone: 'bg-neutral-100 text-neutral-600' }
  return (
    <span className={`shrink-0 rounded-full px-2.5 py-0.5 text-[11px] font-bold ${spec.tone}`}>
      {spec.label}
    </span>
  )
}

function PermitDetail({ permit, mayIssue }: { permit: Permit; mayIssue: boolean }) {
  const queryClient = useQueryClient()
  const [closing, setClosing] = useState(false)

  const types = useQuery({
    queryKey: ['permit-types'],
    queryFn: () => api.get<PermitType[]>('/api/v1/permit-types'),
    staleTime: 30 * 60_000,
  })
  const readings = useQuery({
    queryKey: ['permit-gas', permit.id],
    queryFn: () => api.get<GasReading[]>(`/api/v1/permits/${permit.id}/gas`),
  })
  const signatures = useQuery({
    queryKey: ['permit-signatures', permit.id],
    queryFn: () => api.get<Signature[]>(`/api/v1/permits/${permit.id}/signatures`),
  })

  const type = types.data?.find((t) => t.id === permit.type_id)
  const form = formOf(permit)
  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['permits'] })
    queryClient.invalidateQueries({ queryKey: ['permit-gas', permit.id] })
    queryClient.invalidateQueries({ queryKey: ['permit-signatures', permit.id] })
    queryClient.invalidateQueries({ queryKey: ['permit-paper', permit.id] })
  }

  const issue = useMutation({
    mutationFn: () => api.post(`/api/v1/permits/${permit.id}/issue`, {}),
    onSuccess: invalidate,
  })
  const suspend = useMutation({
    mutationFn: (reason: string) =>
      api.post(`/api/v1/permits/${permit.id}/suspend`, { reason }),
    onSuccess: invalidate,
  })

  const editable = permit.status === 'draft' || permit.status === 'suspended'
  // ★ The same rule as the server's (permits._editable): whoever raised it, or
  // whoever issues permits. On status alone, an auditor opening somebody
  // else's draft was offered boxes that answered 403 on saving. Raised in
  // review by uniops-55.
  const me = useEhsAuth((st) => st.user?.id) ?? null
  const mayChange = editable && (permit.requested_by === me || mayIssue)
  const mayRequest = usePermissions().can('ehs.permit.request')

  return (
    <div className="border-t border-neutral-100 p-3.5">
      {/* Round 10: this permit printed on its own, with the company logo. */}
      <div className="mb-2 flex justify-end" data-print="hide">
        <button type="button" className="text-xs font-semibold text-primary-700 hover:underline"
                onClick={() => {
                  // ★ Review (uniops-8b): cleared on `afterprint`, not straight
                  // after print() — where printing does not block (Safari on a
                  // phone, some Chromium builds) the flag was gone before the
                  // page was laid out, and the whole list was printed.
                  document.body.dataset.printing = 'one'
                  window.addEventListener('afterprint',
                    () => { delete document.body.dataset.printing }, { once: true })
                  window.print()
                }}>
          Print this permit
        </button>
      </div>
      {permit.blockers.length > 0 && (
        <div className="mb-4 rounded-lg border-l-3 border-warning-500 bg-warning-50 p-3">
          <p className="text-sm font-semibold text-warning-700">
            Before this can be issued
          </p>
          <ul className="mt-1 list-disc pl-5 text-sm text-warning-700">
            {permit.blockers.map((b) => <li key={b}>{b}</li>)}
          </ul>
        </div>
      )}

      {mayChange && <PermitTimes key={permit.id} permit={permit} onSaved={invalidate} />}

      <PermitEquipment key={`eq-${permit.id}`} permit={permit} editable={mayChange}
                       onSaved={invalidate} />

      <PermitHazards key={`hz-${permit.id}`} permit={permit} editable={mayChange} onSaved={invalidate} />

      {type && (
        <PrecautionList permit={permit} type={type} editable={mayChange}
                        onSaved={invalidate} />
      )}

      {form && (
        <PaperForm permit={permit} editable={mayChange}
                   mayRecord={permit.requested_by === me || mayIssue} />
      )}

      {type?.requires_gas_test && (
        <GasPanel permit={permit} readings={readings.data ?? []} onSaved={invalidate}
                  allGases={type.requires_all_gases ?? false} paperCs={form === FORM_CS}
                  mayRecord={(permit.requested_by === me || mayIssue)
                    && permit.status !== 'closed' && permit.status !== 'cancelled'} />
      )}

      {/* ★ A failed fetch used to fall through `?? []` and draw an empty
          signature list, which is what somebody who had just signed was shown.
          An empty list and a refused one have to look different: one of them
          means the signature is not there, and the other means you were not
          allowed to look. */}
      {(signatures.isError || readings.isError) && (
        <LoadFailedNote what="Some of this permit" />
      )}

      <SignaturePanel permit={permit} type={type} signatures={signatures.data ?? []}
                      editable={mayChange && !form} onSaved={invalidate} paperForm={Boolean(form)} />

      {permit.issued_at && (
        <p className="mt-3 text-xs text-neutral-500">
          Issued {formatDateTime(permit.issued_at)} by {permit.issued_by_name}
        </p>
      )}
      {permit.closed_at && (
        <p className="mt-1 rounded-lg bg-neutral-50 px-3 py-2 text-sm text-neutral-700">
          Closed {formatDateTime(permit.closed_at)} by {permit.closed_by_name}
          {permit.closeout_note && <> — {permit.closeout_note}</>}
        </p>
      )}

      <ErrorNote error={issue.error || suspend.error} />

      {mayIssue && (
        <div className="mt-3 flex flex-wrap justify-end gap-2">
          {editable && (
            <button type="button" className={primaryButton}
                    disabled={permit.blockers.length > 0 || issue.isPending}
                    onClick={() => { if (!issue.isPending) issue.mutate() }}>
              {issue.isPending ? 'Issuing…'
                : form === FORM_CS ? 'Make it live (CS supervisor)' : 'Issue the permit'}
            </button>
          )}
          {(permit.status === 'issued' || permit.status === 'scheduled') && (
            <>
              <button type="button" className={secondaryButton}
                      disabled={suspend.isPending}
                      onClick={() => {
                        const reason = window.prompt('Why is the work stopping?')
                        if (reason && !suspend.isPending) suspend.mutate(reason)
                      }}>
                Stop the work
              </button>
              <button type="button" className={primaryButton}
                      onClick={() => setClosing(true)}>
                Close it out
              </button>
            </>
          )}
          {(permit.status === 'expired' || permit.status === 'suspended') && !permit.closed_at && (
            <button type="button" className={primaryButton} onClick={() => setClosing(true)}>
              Close it out
            </button>
          )}
        </div>
      )}

      {closing && (form === FORM_CS
        ? <CsClosing permit={permit} onClose={() => setClosing(false)} onDone={invalidate} />
        : <CloseDialog permit={permit} onClose={() => setClosing(false)} onDone={invalidate} />
      )}

      {/* ★ Round 12, HAZ-03 ("pictures on all forms"): permits this round. */}
      <div data-print="hide">
        <RecordPhotos type="permit" ownerId={permit.id} canAdd={mayRequest} />
      </div>
    </div>
  )
}

/**
 * ★ Round 23, HSE: "on the loto permit, add a way to add multiple pieces of
 * equipment." Every machine the permit names, from the equipment register;
 * changed while it can be (draft or suspended). Shown on the printout.
 */
function PermitEquipment({ permit, editable, onSaved }: {
  permit: Permit; editable: boolean; onSaved: () => void
}) {
  const items = permit.equipment_items ?? []
  const [ids, setIds] = useState(items.map((e) => e.id))
  const [dirty, setDirty] = useState(false)
  const save = useMutation({
    mutationFn: () => api.patch(`/api/v1/permits/${permit.id}`, { equipment_ids: ids }),
    onSuccess: () => { setDirty(false); onSaved() },
  })
  if (!editable) {
    if (!items.length) return null
    return (
      <div className="mb-4 text-sm">
        <p className="text-xs font-medium text-neutral-500">
          Equipment{items.length > 1 ? ` (${items.length})` : ''}
        </p>
        <ul className="mt-0.5 list-disc pl-5 text-neutral-900">
          {items.map((e) => <li key={e.id}>{e.label}</li>)}
        </ul>
      </div>
    )
  }
  return (
    <div className="mb-4">
      <EquipmentMultiSelect value={ids} known={items} locationId={permit.location_id}
                            hint="Add every piece of equipment this permit covers"
                            onChange={(next) => { setIds(next); setDirty(true) }} />
      {dirty && (
        <div className="mt-2 flex items-center justify-end gap-2" data-print="hide">
          <ErrorNote error={save.error} />
          <button type="button" className={primaryButton} disabled={save.isPending}
                  onClick={() => { if (!save.isPending) save.mutate() }}>
            {save.isPending ? 'Saving…' : 'Save the equipment'}
          </button>
        </div>
      )}
    </div>
  )
}

/**
 * ★ Round 12, PMT-01: the hazards of the work and the controls for them,
 * picked from HSE's lists. Shown on the permit and so on its printout;
 * changed while it can be (draft or suspended).
 */
function PermitHazards({ permit, editable, onSaved }: {
  permit: Permit; editable: boolean; onSaved: () => void
}) {
  const [hazardIds, setHazardIds] = useState((permit.hazard_items ?? []).map((h) => h.id))
  const [controlIds, setControlIds] = useState((permit.control_items ?? []).map((c) => c.id))
  const [dirty, setDirty] = useState(false)
  const save = useMutation({
    mutationFn: () => api.patch(`/api/v1/permits/${permit.id}`, {
      hazard_ids: hazardIds, control_ids: controlIds,
    }),
    onSuccess: () => { setDirty(false); onSaved() },
  })
  const hazards = (permit.hazard_items ?? []).map((h) => h.label)
  const controls = (permit.control_items ?? []).map((c) => c.label)
  if (!editable) {
    if (!hazards.length && !controls.length) return null
    return (
      <dl className="mb-4 grid gap-2 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-xs font-medium text-neutral-500">Hazards</dt>
          <dd className="text-neutral-900">{hazards.join(', ') || '—'}</dd>
        </div>
        <div>
          <dt className="text-xs font-medium text-neutral-500">Controls</dt>
          <dd className="text-neutral-900">{controls.join(', ') || '—'}</dd>
        </div>
      </dl>
    )
  }
  return (
    <div className="mb-4 grid gap-2 sm:grid-cols-2">
      <Field label="Hazards">
        <VocabularyMultiSelect vocabulary="hazard" value={hazardIds}
                               known={permit.hazard_items}
                               onChange={(ids) => { setHazardIds(ids); setDirty(true) }}
                               placeholder="Search the hazard list…" />
      </Field>
      <Field label="Controls">
        <VocabularyMultiSelect vocabulary="hazard_control" value={controlIds}
                               known={permit.control_items}
                               onChange={(ids) => { setControlIds(ids); setDirty(true) }}
                               placeholder="Search the hazard controls…" />
      </Field>
      {dirty && (
        <div className="flex items-center justify-end gap-2 sm:col-span-2" data-print="hide">
          <ErrorNote error={save.error} />
          <button type="button" className={primaryButton} disabled={save.isPending}
                  onClick={() => { if (!save.isPending) save.mutate() }}>
            {save.isPending ? 'Saving…' : 'Save hazards and controls'}
          </button>
        </div>
      )}
    </div>
  )
}

/** An ISO time as a datetime-local box reads it, in this browser's time. */
function toLocalInput(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/**
 * When the permit runs, while it can still be changed.
 *
 * ★ Round 7: "This permit cannot be issued yet: The end time is not after the
 * start time. but a way to correct this error is not available." The times
 * were set only when the permit was raised; the server accepted a change to
 * them all along, and nothing on screen offered one.
 */
function PermitTimes({ permit, onSaved }: { permit: Permit; onSaved: () => void }) {
  const initial = { from: toLocalInput(permit.valid_from), to: toLocalInput(permit.valid_to) }
  const [from, setFrom] = useState(initial.from)
  const [to, setTo] = useState(initial.to)
  const changed = from !== initial.from || to !== initial.to
  const save = useMutation({
    mutationFn: () => api.patch(`/api/v1/permits/${permit.id}`, {
      valid_from: from ? new Date(from).toISOString() : null,
      valid_to: to ? new Date(to).toISOString() : null,
    }),
    onSuccess: onSaved,
  })
  return (
    <div className="mb-4">
      <SectionTitle className="mb-1.5">When the work runs</SectionTitle>
      <div className="grid gap-2 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
        <Field label="Starts">
          <input type="datetime-local" className={inputClass} value={from}
                 onChange={(e) => setFrom(e.target.value)} />
        </Field>
        <Field label="Ends">
          <input type="datetime-local" className={inputClass} value={to}
                 onChange={(e) => setTo(e.target.value)} />
        </Field>
        <button type="button" className={secondaryButton}
                disabled={!changed || save.isPending}
                onClick={() => { if (!save.isPending) save.mutate() }}>
          {save.isPending ? 'Saving…' : 'Save the times'}
        </button>
      </div>
      <ErrorNote error={save.error} />
    </div>
  )
}

function PrecautionList(
  { permit, type, editable, onSaved }:
  { permit: Permit; type: PermitType; editable: boolean; onSaved: () => void },
) {
  const [draft, setDraft] = useState<Record<string, boolean | string>>(permit.precautions_confirmed ?? {})
  // ★ Round 7: the list is HSE's to edit now. An issued or closed permit shows
  // the wording it was issued against, which it recorded, not today's list.
  const recorded = permit.status !== 'draft' && permit.status !== 'suspended'
  const items: Precaution[] = recorded
    ? Object.entries(permit.precautions_confirmed ?? {}).filter(([, v]) => v).map(([key, v]) => ({
        key,
        label: typeof v === 'string' ? v
          : type.precautions.find((p) => p.key === key)?.label ?? key,
      }))
    : type.precautions
  const [dirty, setDirty] = useState(false)

  const save = useMutation({
    mutationFn: () => api.patch(`/api/v1/permits/${permit.id}`,
                                { precautions_confirmed: draft }),
    onSuccess: () => { setDirty(false); onSaved() },
  })

  return (
    <>
      <SectionTitle className="mb-1.5">Before work starts</SectionTitle>
      <ul className="flex flex-col gap-1">
        {items.map((p) => (
          <li key={p.key}>
            <label className={
              'flex items-start gap-2 rounded-lg px-2 py-1.5 text-sm ' +
              (editable ? 'cursor-pointer text-neutral-800 hover:bg-neutral-50'
                        : 'text-neutral-600')
            }>
              <input type="checkbox" className="mt-1" disabled={!editable}
                     checked={Boolean(draft[p.key])}
                     onChange={(e) => {
                       setDraft((d) => ({ ...d, [p.key]: e.target.checked }))
                       setDirty(true)
                     }} />
              <span className="min-w-0 flex-1">{p.label}</span>
            </label>
          </li>
        ))}
      </ul>
      <ErrorNote error={save.error} />
      {editable && dirty && (
        <div className="mt-2 flex justify-end">
          <button type="button" className={secondaryButton} disabled={save.isPending}
                  onClick={() => { if (!save.isPending) save.mutate() }}>
            Save what has been confirmed
          </button>
        </div>
      )}
    </>
  )
}

function GasPanel(
  { permit, readings, onSaved, allGases, mayRecord, paperCs }: {
    permit: Permit; readings: GasReading[]; onSaved: () => void
    /** Every gas must be measured, not oxygen alone. */
    allGases: boolean
    /** ★ Round 20, HSE-CS001: each reading carries the paper's Place and initials. */
    paperCs: boolean
    /** Whoever raised it or issues permits, until it is finished — the server's rule. */
    mayRecord: boolean
  },
) {
  const [adding, setAdding] = useState(false)
  const [o2, setO2] = useState('')
  const [lel, setLel] = useState('')
  const [h2s, setH2s] = useState('')
  const [co, setCo] = useState('')
  const [instrument, setInstrument] = useState('')
  const [place, setPlace] = useState('')
  const [initials, setInitials] = useState('')
  const lists = usePaperLists()
  const places = lists.data?.cs.gas_places ?? []

  const record = useMutation({
    mutationFn: () => api.post(`/api/v1/permits/${permit.id}/gas`, {
      oxygen_pct: o2 === '' ? null : Number(o2),
      lel_pct: lel === '' ? null : Number(lel),
      h2s_ppm: h2s === '' ? null : Number(h2s),
      co_ppm: co === '' ? null : Number(co),
      instrument: instrument || null,
      ...(paperCs ? { place, initials } : {}),
    }),
    onSuccess: () => {
      setAdding(false); setO2(''); setLel(''); setH2s(''); setCo(''); setPlace('')
      onSaved()
    },
  })

  const num = (v: string | null) => (v === null ? '—' : Number(v).toString())

  return (
    <div className="mt-4">
      <SectionTitle className="mb-1.5"><Gauge className="h-3.5 w-3.5" aria-hidden />
        Atmosphere</SectionTitle>

      {readings.length === 0 ? (
        <p className="text-sm text-neutral-500">No test recorded.</p>
      ) : (
        <ul className="flex flex-col gap-1.5">
          {readings.map((r) => (
            <li key={r.id}>
              <div className={
                'rounded-lg border px-3 py-2 ' +
                (r.is_acceptable ? 'border-neutral-200' : 'border-danger-300 bg-danger-50')
              }>
                <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 font-mono text-sm tabular-nums">
                  <span>O₂ {num(r.oxygen_pct)}%</span>
                  <span>LEL {num(r.lel_pct)}%</span>
                  <span>H₂S {num(r.h2s_ppm)}</span>
                  <span>CO {num(r.co_ppm)}</span>
                  {r.is_acceptable
                    ? <span className="flex items-center gap-1 font-sans text-xs font-semibold text-success-700">
                        <Check className="h-3.5 w-3.5" aria-hidden />
                        Acceptable
                      </span>
                    : <span className="font-sans text-xs font-semibold text-danger-700">
                        Not acceptable
                      </span>}
                  {r.is_acceptable && !r.is_fresh && (
                    <span className="font-sans text-xs font-semibold text-warning-700">
                      Too old to rely on — retest
                    </span>
                  )}
                </div>
                {r.failed.length > 0 && (
                  <p className="mt-1 text-xs text-danger-700">{r.failed.join('; ')}</p>
                )}
                <p className="mt-0.5 text-xs text-neutral-500">
                  {r.place && <span className="font-semibold text-neutral-700">
                    {places.find((x) => x.key === r.place)?.label ?? r.place} · </span>}
                  {formatDateTime(r.taken_at)}
                  {r.initials && ` · ${r.initials}`}
                  {r.taken_by_name && ` · ${r.taken_by_name}`}
                  {r.instrument && ` · ${r.instrument}`}
                </p>
              </div>
            </li>
          ))}
        </ul>
      )}

      {mayRecord && (
        adding ? (
          <div className="mt-2 rounded-lg border border-neutral-200 p-2.5">
            <div className="grid gap-2 sm:grid-cols-4">
              <Field label="O₂ %">
                <input className={inputClass} inputMode="decimal" value={o2}
                       onChange={(e) => setO2(e.target.value)} placeholder="20.9" />
              </Field>
              <Field label="LEL %">
                <input className={inputClass} inputMode="decimal" value={lel}
                       onChange={(e) => setLel(e.target.value)} placeholder="0" />
              </Field>
              <Field label="H₂S ppm">
                <input className={inputClass} inputMode="decimal" value={h2s}
                       onChange={(e) => setH2s(e.target.value)} />
              </Field>
              <Field label="CO ppm">
                <input className={inputClass} inputMode="decimal" value={co}
                       onChange={(e) => setCo(e.target.value)} />
              </Field>
            </div>
            {paperCs && (
              <div className="mt-2 grid gap-2 sm:grid-cols-2">
                <Field label="Place">
                  <select className={inputClass} value={place}
                          onChange={(e) => setPlace(e.target.value)}>
                    <option value="">Select…</option>
                    {places.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
                  </select>
                </Field>
                <Field label="Initials of the tester">
                  <input className={inputClass} value={initials} maxLength={10}
                         onChange={(e) => setInitials(e.target.value)} />
                </Field>
              </div>
            )}
            <div className="mt-2">
              <Field label="Instrument">
                <input className={inputClass} value={instrument}
                       onChange={(e) => setInstrument(e.target.value)}
                       placeholder="MSA Altair 4XR" />
              </Field>
            </div>
            <p className="mt-2 text-xs text-neutral-500">
              {allGases
                ? 'All four gases must be measured here. A blank one fails the test — '
                : 'Leave a gas blank if it was not measured. A blank oxygen reading fails — '}
              &ldquo;we did not measure it&rdquo; and &ldquo;it was fine&rdquo;
              must not look the same. Limits: O₂ 19.5–23.0%, LEL under 10%,
              CO under 25 ppm (25 fails), H₂S 10 ppm or less.
            </p>
            {paperCs && (
              // ★ Round 22, HSE: "only the after ventilation is mandatory as
              // some confined spaces stay open for weeks."
              <p className="mt-1 text-xs text-neutral-500">
                Before entry only the after-ventilation reading is required. The others are
                optional; one that is recorded near the space must pass.
              </p>
            )}
            <ErrorNote error={record.error} />
            <div className="mt-2 flex justify-end gap-2">
              <button type="button" className={secondaryButton}
                      onClick={() => setAdding(false)}>Cancel</button>
              <button type="button" className={primaryButton}
                      disabled={record.isPending || (paperCs && (!place || !initials.trim()))}
                      onClick={() => { if (!record.isPending) record.mutate() }}>
                {record.isPending ? 'Recording…' : 'Record the test'}
              </button>
            </div>
          </div>
        ) : (
          <button type="button" className={`${secondaryButton} mt-2`}
                  onClick={() => setAdding(true)}>
            <Gauge className="h-4 w-4" aria-hidden />
            Record a test
          </button>
        )
      )}
    </div>
  )
}

function SignaturePanel(
  { permit, type, signatures, editable, onSaved, paperForm }: {
    permit: Permit; type: PermitType | undefined
    signatures: Signature[]; editable: boolean; onSaved: () => void
    /** The paper form draws its own roster; only the QR code and the close
     *  signature are left to show here. */
    paperForm: boolean
  },
) {
  const profile = useMyProfile()
  const [capacity, setCapacity] = useState('')
  const [person, setPerson] = useState<PersonValue>(EMPTY_PERSON)
  const [signature, setSignature] = useState<string | null>(null)

  const sign = useMutation({
    mutationFn: () => api.post(`/api/v1/permits/${permit.id}/signatures`, {
      capacity,
      user_id: person.userId,
      person_name: person.name,
      external_company: person.externalCompany,
      signature,
    }),
    onSuccess: () => {
      setCapacity(''); setPerson(EMPTY_PERSON); setSignature(null)
      onSaved()
    },
  })

  const issueSigs = signatures.filter((s) => s.phase === 'issue')
  const needed = (type?.required_signatures ?? []).filter(
    (c) => !issueSigs.some((s) => s.capacity === c))

  return (
    <div className="mt-4">
      {permit.qr_token && (
        <div className="mb-4 border-b border-neutral-100 pb-3.5">
          <QrPanel
            token={permit.qr_token}
            caption={formOf(permit) === FORM_LOTO
              // ★ Round 22: the code opens the worker's sign on/off on a phone.
              ? 'Scan to sign on or off this LOTO'
              : 'Scan at the job for this permit'}
            sub={`${permit.permit_no}${permit.location_path ? ` · ${permit.location_path}` : ''}`}
          />
        </div>
      )}
      {paperForm ? (
        signatures.some((s) => s.phase === 'close') && (
          <p className="text-sm text-neutral-700">
            Signed off at close by {signatures.filter((s) => s.phase === 'close')
              .map((s) => s.person_name).join(', ')}
          </p>
        )
      ) : <>
      <SectionTitle className="mb-1.5">Signatures</SectionTitle>
      {signatures.length === 0 ? (
        <p className="text-sm text-neutral-500">Nobody has signed yet.</p>
      ) : (
        <ul className="flex flex-wrap gap-1.5">
          {signatures.map((s) => (
            <li key={s.id}
                className="rounded-full bg-neutral-100 px-2.5 py-1 text-xs text-neutral-600">
              <span className="font-semibold">{CAPACITY_LABELS[s.capacity] ?? s.capacity}</span>
              {' · '}{s.person_name}
              {s.phase === 'close' && <span className="ml-1 text-neutral-400">at close</span>}
            </li>
          ))}
        </ul>
      )}
      </>}

      {editable && needed.length > 0 && (
        <div className="mt-2 rounded-lg border border-neutral-200 p-2.5">
          <div className="grid gap-2 sm:grid-cols-2">
            <Field label="Signing as">
              <select className={inputClass} value={capacity}
                      onChange={(e) => setCapacity(e.target.value)}>
                <option value="">Select…</option>
                {needed.map((c) => (
                  <option key={c} value={c}>{CAPACITY_LABELS[c] ?? c}</option>
                ))}
              </select>
            </Field>
            <Field label="Who">
              <PersonPicker value={person} onChange={setPerson} />
            </Field>
          </div>
          <div className="mt-2">
            <SignaturePad value={signature} onChange={setSignature}
                          savedSignature={profile.data?.signature_image ?? null} />
          </div>
          <ErrorNote error={sign.error} />
          <div className="mt-2 flex justify-end">
            <button type="button" className={secondaryButton}
                    disabled={!capacity || !person.name.trim() || !signature || sign.isPending}
                    onClick={() => { if (!sign.isPending) sign.mutate() }}>
              Add the signature
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

/** The confined space closing (HSE-CS001 page 3), with the roster it signs from. */
function CsClosing({ permit, onClose, onDone }: {
  permit: Permit; onClose: () => void; onDone: () => void
}) {
  const lists = usePaperLists()
  const paper = usePaper(permit.id)
  if (!lists.data || !paper.data) return null
  return (
    <CsCloseDialog permitId={permit.id} permitNo={permit.permit_no}
                   checks={lists.data.cs.closing_checks} roster={paper.data.roster}
                   inside={paper.data.entries.filter((e) => !e.time_out).map((e) => e.person_name)}
                   onClose={onClose} onDone={onDone} />
  )
}

function CloseDialog(
  { permit, onClose, onDone }: { permit: Permit; onClose: () => void; onDone: () => void },
) {
  const profile = useMyProfile()
  const [note, setNote] = useState('')
  const [person, setPerson] = useState<PersonValue>(EMPTY_PERSON)
  const [signature, setSignature] = useState<string | null>(null)

  const close = useMutation({
    mutationFn: () => api.post(`/api/v1/permits/${permit.id}/close`, {
      closeout_note: note,
      signature: {
        capacity: 'issuer', user_id: person.userId,
        person_name: person.name, signature,
      },
    }),
    onSuccess: () => { onDone(); onClose() },
  })

  // ★ Round 21: the overlay scrolls and a full-height inner box aligns the
  // dialog, so on a phone its top is never pushed out of reach (as TC-15
  // found on the confined space closing, CsCloseDialog).
  return (
    <div className="fixed inset-0 z-40 overflow-y-auto bg-black/40">
      <div className="flex min-h-full items-end justify-center p-2 sm:items-center sm:p-4">
      <div role="dialog" aria-modal="true" aria-label="Close the permit"
           className="w-full max-w-lg rounded-xl bg-white p-3 shadow-xl sm:p-4">
        <div className="mb-3 flex items-start justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-neutral-900">
              Close {permit.permit_no}
            </h2>
            <p className="text-xs text-neutral-500">{permit.type_label}</p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close"
                  className="rounded p-1 text-neutral-400 hover:bg-neutral-50">
            <X className="h-4 w-4" />
          </button>
        </div>

        <Field label="What state the area was left in">
          <textarea className={`${inputClass} min-h-[80px] py-2`} value={note}
                    onChange={(e) => setNote(e.target.value)}
                    placeholder="Space empty, blinds removed, guards refitted, area handed back." />
        </Field>

        <div className="mt-3">
          <Field label="Signed by"
                 hint="This attests that everybody is out and the area is safe">
            <PersonPicker value={person} onChange={setPerson} />
          </Field>
        </div>
        <div className="mt-2">
          <SignaturePad value={signature} onChange={setSignature}
                        savedSignature={profile.data?.signature_image ?? null} />
        </div>

        <ErrorNote error={close.error} />

        <div className="mt-3 flex justify-end gap-2">
          <button type="button" className={secondaryButton} onClick={onClose}>Cancel</button>
          <button type="button" className={primaryButton}
                  disabled={!note.trim() || !person.name.trim() || !signature || close.isPending}
                  onClick={() => { if (!close.isPending) close.mutate() }}>
            <ClipboardCheck className="h-4 w-4" aria-hidden />
            {close.isPending ? 'Closing…' : 'Close the permit'}
          </button>
        </div>
      </div>
      </div>
    </div>
  )
}

function NewPermitForm({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const [typeId, setTypeId] = useState('')
  const [description, setDescription] = useState('')
  const [locationId, setLocationId] = useState<string | null>(null)
  const [equipmentIds, setEquipmentIds] = useState<string[]>([])
  const [contractor, setContractor] = useState('')
  const [hazardIds, setHazardIds] = useState<string[]>([])
  const [controlIds, setControlIds] = useState<string[]>([])
  const [photos, setPhotos] = useState<CompressedImage[]>([])
  const [madeId, setMadeId] = useState<string | null>(null)
  const [from, setFrom] = useState(() => toLocalInput(new Date().toISOString()))
  const [to, setTo] = useState('')
  // ★ Round 20, HSE's paper forms.
  const [spaceName, setSpaceName] = useState('')
  const [masterId, setMasterId] = useState('')

  const types = useQuery({
    queryKey: ['permit-types'],
    queryFn: () => api.get<PermitType[]>('/api/v1/permit-types'),
  })
  const type = types.data?.find((t) => t.id === typeId)
  const isCs = type?.code === 'CONFINED_SPACE'
  const isLoto = type?.code === 'LOTO'
  // A continuation is attached to a group LOTO master that is still open.
  const permits = useQuery({
    queryKey: ['permits'],
    queryFn: () => api.get<Permit[]>('/api/v1/permits'),
    enabled: isLoto,
  })
  const masters = (permits.data ?? []).filter((p) => formOf(p) === FORM_LOTO && !p.master_permit_id
    && ['draft', 'scheduled', 'issued', 'suspended'].includes(p.status))

  const create = useMutation({
    mutationFn: async () => {
      // Remembered once made: a failed photo upload must not raise it twice.
      const id = madeId ?? (await api.post<Permit>('/api/v1/permits', {
        type_id: typeId,
        work_description: description,
        location_id: locationId,
        equipment_ids: equipmentIds,
        contractor_company: contractor || null,
        valid_from: from ? new Date(from).toISOString() : null,
        valid_to: to ? new Date(to).toISOString() : null,
        hazard_ids: hazardIds,
        control_ids: controlIds,
        ...(isCs ? { space_name: spaceName || null } : {}),
        ...(isLoto ? { master_permit_id: masterId || null } : {}),
      })).id
      setMadeId(id)
      await uploadPhotos('permit', id, photos)
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['permits'] })
      onClose()
    },
  })

  return (
    <Card className="mb-4">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-neutral-900">Raise a permit</h2>
        <button type="button" onClick={onClose} aria-label="Close"
                className="rounded p-1 text-neutral-400 hover:bg-neutral-50">
          <X className="h-4 w-4" />
        </button>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Kind of work">
          <select className={inputClass} value={typeId}
                  onChange={(e) => setTypeId(e.target.value)}>
            <option value="">Select…</option>
            {types.data?.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
        </Field>
        <Field label="Where">
          <LocationSelect value={locationId} onChange={(id) => setLocationId(id)} />
        </Field>
        {/* Round 10: the equipment register, as on the incident forms.
            ★ Round 23: as many pieces as the work covers. */}
        <EquipmentMultiSelect value={equipmentIds} onChange={setEquipmentIds}
                              locationId={locationId}
                              hint="Pick one, then add more if the work covers several" />
        <div className="sm:col-span-2">
          <Field label="What is being done">
            <textarea className={`${inputClass} min-h-[60px] py-2`} value={description}
                      onChange={(e) => setDescription(e.target.value)}
                      placeholder="Internal inspection of the evaporator calandria" />
          </Field>
        </div>
        <Field label="From">
          <input type="datetime-local" className={inputClass} value={from}
                 onChange={(e) => setFrom(e.target.value)} />
        </Field>
        <Field label="Until"
               hint={type
                 ? `${type.name} may not run longer than ${type.max_duration_hours} hours`
                 : 'A permit that never expires is not a permit'}>
          <input type="datetime-local" className={inputClass} value={to}
                 onChange={(e) => setTo(e.target.value)} />
        </Field>
        {isCs && (
          <Field label="Space name" hint="As on HSE-CS001: the space being entered">
            <input className={inputClass} value={spaceName}
                   onChange={(e) => setSpaceName(e.target.value)} placeholder="Silo 3" />
          </Field>
        )}
        {isLoto && (
          <>
            <Field label="Master or continuation"
                   hint="A continuation extends an open master document and is linked to it">
              <select className={inputClass} value={masterId}
                      onChange={(e) => setMasterId(e.target.value)}>
                <option value="">Master document</option>
                {masters.map((m) => (
                  <option key={m.id} value={m.id}>
                    Continuation of {m.permit_no}
                  </option>
                ))}
              </select>
            </Field>
          </>
        )}
        <Field label="Contractor" hint="Leave blank for our own people">
          <input className={inputClass} value={contractor}
                 onChange={(e) => setContractor(e.target.value)} />
        </Field>
        {/* ★ Round 12, PMT-01. */}
        <Field label="Hazards">
          <VocabularyMultiSelect vocabulary="hazard" value={hazardIds}
                                 onChange={(ids) => setHazardIds(ids)}
                                 placeholder="Search the hazard list…" />
        </Field>
        <Field label="Controls">
          <VocabularyMultiSelect vocabulary="hazard_control" value={controlIds}
                                 onChange={(ids) => setControlIds(ids)}
                                 placeholder="Search the hazard controls…" />
        </Field>
      </div>

      <div className="mt-3">
        <SectionTitle className="mb-1.5">Photographs</SectionTitle>
        <PhotoCapture photos={photos} onChange={setPhotos} />
      </div>

      {type && (isCs || isLoto) && (
        <p className="mt-3 rounded-lg bg-neutral-50 px-3 py-2 text-xs text-neutral-600">
          {isCs
            ? 'Follows HSE-CS001: once raised, fill in the permit boxes, name and sign the rescue team, first aid attendant, supervisors, attendant, workers and gas tester, and record the pre-entry gas test. The Confined Space Supervisor makes it live.'
            : 'Follows the Group LOTO permit ENG-F600.01: name every piece of equipment above (more can be added while it is being prepared); once raised, list the isolation points, sign approved / prepared / completed / verified, then issue it. Authorized workers sign on and off on ENG-F601.01.'}
        </p>
      )}
      {type && !isCs && !isLoto && (
        <p className="mt-3 rounded-lg bg-neutral-50 px-3 py-2 text-xs text-neutral-600">
          {type.name} needs {type.precautions.length} precautions confirmed
          {type.requires_gas_test && ', an atmospheric test'}
          {' and signatures from the '}
          {type.required_signatures.map((c) => CAPACITY_LABELS[c] ?? c).join(', ')}.
        </p>
      )}

      <ErrorNote error={create.error} />
      <div className="mt-3 flex justify-end gap-2">
        <button type="button" className={secondaryButton} onClick={onClose}>Cancel</button>
        <button type="button" className={primaryButton}
                disabled={!typeId || !description.trim() || create.isPending}
                onClick={() => { if (!create.isPending) create.mutate() }}>
          {create.isPending ? 'Raising…' : 'Raise it'}
        </button>
      </div>
    </Card>
  )
}
