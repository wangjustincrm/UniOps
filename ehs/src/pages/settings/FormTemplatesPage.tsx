/**
 * The forms HSE maintains, and the schedules that hand them out.
 *
 * Templates and schedules sit on one page because they are one decision: a
 * checklist nobody is asked to fill in is a document, and a schedule pointing
 * at nothing cannot exist. Keeping them apart would let either half be created
 * without the other and look complete.
 */
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Archive, CalendarClock, ClipboardList, Pencil, Plus } from 'lucide-react'
import { api, ApiError } from '@/lib/api'
import { formatDate } from '@/lib/formatDate'
import { LocationSelect } from '@/components/LocationSelect'
import {
  dangerButton, ErrorNote, PageHeader, secondaryButton,
} from '@/components/ui'

interface Template {
  id: string; code: string; name: string; description: string | null
  category: string; is_active: boolean
}
interface References {
  submissions: number; schedules: number; equipment: number
  /** 1 when this is the form Settings names for the committee's minutes. */
  settings: number
}

interface Schedule {
  id: string; template_id: string; name: string; frequency: string
  rotation: string; next_due_on: string; is_active: boolean; assigned_role: string | null
  department_ids: string[]; location_ids: string[]; lead_days: number
  assigned_user_id: string | null
  retired_at?: string | null
}

const ROLE_LABELS: Record<string, string> = {
  ehs_coordinator: 'HSE Coordinator', ehs_manager: 'HSE Manager',
  jhsc_member: 'JHSC Member', area_supervisor: 'Area Supervisor',
}

const inputClass =
  'min-h-[44px] w-full rounded-lg border border-neutral-300 bg-white px-3 text-sm ' +
  'focus:border-primary-400 focus:outline-none'

export default function FormTemplatesPage() {
  const queryClient = useQueryClient()
  const [adding, setAdding] = useState(false)
  const [scheduling, setScheduling] = useState<Template | null>(null)
  const [editingSchedule, setEditingSchedule] = useState<{ template: Template; schedule: Schedule } | null>(null)
  const [renaming, setRenaming] = useState<Template | null>(null)

  // ★ Round 5, box 7: "provide a way to delete or archive all the forms."
  // Archived ones are shown on request rather than vanishing, because the way
  // back has to be somewhere — an archive you cannot see is a delete.
  const [showArchived, setShowArchived] = useState(false)
  const templates = useQuery({
    queryKey: ['form-templates', showArchived],
    queryFn: () => api.get<Template[]>(
      `/api/v1/forms/templates${showArchived ? '?include_inactive=true' : ''}`),
  })
  const schedules = useQuery({
    queryKey: ['form-schedules', showArchived],
    // ★ UAT 20: retired schedules are shown with the archived forms only.
    queryFn: () => api.get<Schedule[]>(
      `/api/v1/forms/schedules${showArchived ? '?include_retired=true' : ''}`),
  })

  const byTemplate = new Map<string, Schedule[]>()
  for (const s of schedules.data ?? []) {
    byTemplate.set(s.template_id, [...(byTemplate.get(s.template_id) ?? []), s])
  }

  return (
    <div className="p-4">
      <PageHeader title="Forms">
        <button type="button" onClick={() => setAdding(true)}
                className="flex min-h-[40px] items-center gap-1.5 rounded-lg bg-primary-600 px-3 text-sm font-semibold text-white">
          <Plus className="h-4 w-4" aria-hidden />
          New form
        </button>
      </PageHeader>

      <label className="mb-3 flex items-center gap-2 text-xs text-neutral-600">
        <input type="checkbox" checked={showArchived}
               onChange={(e) => setShowArchived(e.target.checked)} />
        Include archived forms and retired schedules
      </label>

      {templates.data?.length === 0 && (
        <p className="rounded-lg border border-dashed border-neutral-300 p-6 text-center text-sm text-neutral-500">
          No forms yet. Create one, add its questions, then publish it.
        </p>
      )}

      <ul className="flex flex-col gap-2">
        {templates.data?.map((t) => (
          <li key={t.id} className="rounded-xl border border-neutral-200 bg-white p-3.5">
            <div className="flex flex-wrap items-start gap-x-3 gap-y-1.5">
              <ClipboardList className="mt-0.5 h-4 w-4 shrink-0 text-primary-600" aria-hidden />
              <span className="min-w-0 flex-1">
                <span className="block text-sm font-semibold text-neutral-900">{t.name}</span>
                <span className="mt-0.5 block font-mono text-xs text-neutral-400">{t.code}</span>
              </span>
              {/* ★ UAT 19, TC-10: "can not change a spelling mistake on the
                  form name." The code stays as it is. */}
              <button type="button" onClick={() => setRenaming(t)}
                      className="flex min-h-[36px] items-center gap-1 rounded-lg border border-neutral-300 px-2.5 text-xs font-medium text-neutral-700">
                <Pencil className="h-3.5 w-3.5" aria-hidden />
                Rename
              </button>
              <Link to={`/settings/forms/${t.id}`}
                    className="min-h-[36px] rounded-lg border border-neutral-300 px-2.5 pt-1.5 text-xs font-medium text-neutral-700">
                Questions
              </Link>
              <button type="button" onClick={() => setScheduling(t)}
                      className="flex min-h-[36px] items-center gap-1 rounded-lg border border-neutral-300 px-2.5 text-xs font-medium text-neutral-700">
                <CalendarClock className="h-3.5 w-3.5" aria-hidden />
                Schedule
              </button>
              <TemplateLifecycle template={t} onChanged={() => {
                queryClient.invalidateQueries({ queryKey: ['form-templates'] })
                queryClient.invalidateQueries({ queryKey: ['form-schedules'] })
              }} />
            </div>
            {!t.is_active && (
              <p className="mt-1.5 text-xs text-neutral-500">
                Archived — not offered on any form list. Everything filled in on
                it is still readable.
              </p>
            )}

            {(byTemplate.get(t.id) ?? []).map((s) => (
              <ScheduleRow key={s.id} schedule={s}
                           onEdit={() => setEditingSchedule({ template: t, schedule: s })}
                           onChanged={() => queryClient.invalidateQueries({ queryKey: ['form-schedules'] })} />
            ))}
          </li>
        ))}
      </ul>

      {adding && <NewTemplateDialog onClose={() => setAdding(false)}
                                    onDone={() => queryClient.invalidateQueries({ queryKey: ['form-templates'] })} />}
      {scheduling && <NewScheduleDialog template={scheduling} onClose={() => setScheduling(null)}
                                        onDone={() => queryClient.invalidateQueries({ queryKey: ['form-schedules'] })} />}
      {editingSchedule && (
        <NewScheduleDialog template={editingSchedule.template} existing={editingSchedule.schedule}
                           onClose={() => setEditingSchedule(null)}
                           onDone={() => queryClient.invalidateQueries({ queryKey: ['form-schedules'] })} />
      )}
      {renaming && <RenameTemplateDialog template={renaming} onClose={() => setRenaming(null)}
                                         onDone={() => queryClient.invalidateQueries({ queryKey: ['form-templates'] })} />}
    </div>
  )
}

/**
 * One schedule under its form, with what can be done to it.
 *
 * ★ UAT 19, TC-10: "can not retire a scheduled task on a form. i can archive
 * the entire form but not a schedule related to it." Edit (the same dialog it
 * was made in), Pause / Resume, and Retire. Retiring calls off the rounds it
 * raised that nobody has started; a schedule with rounds on the record is
 * retired (UAT 20) — off for good, out of the list, its history kept — and
 * one with none is deleted.
 */
function ScheduleRow({ schedule: s, onEdit, onChanged }: {
  schedule: Schedule; onEdit: () => void; onChanged: () => void
}) {
  const [confirming, setConfirming] = useState(false)
  const toggle = useMutation({
    mutationFn: () => api.post(`/api/v1/forms/schedules/${s.id}/active`, { is_active: !s.is_active }),
    onSuccess: onChanged,
  })
  const retire = useMutation({
    mutationFn: () => api.del<{ deleted: boolean; cancelled_rounds: number; kept_rounds: number }>(
      `/api/v1/forms/schedules/${s.id}`),
    onSuccess: () => {
      setConfirming(false)
      onChanged()
    },
  })
  const link = 'text-xs font-semibold text-primary-700 hover:underline disabled:opacity-50'
  return (
    <div className="mt-2 rounded-md bg-neutral-50 px-2.5 py-1.5 text-xs text-neutral-600">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="min-w-0 flex-1">
          {s.name} · {s.frequency}
          {s.rotation === 'department' && ' · one department per cycle'}
          {' · next '}{s.next_due_on}
          {s.assigned_role ? ` · ${ROLE_LABELS[s.assigned_role] ?? s.assigned_role}` : ''}
          {/* ★ UAT 20: its rounds reach nobody's area list without one. */}
          {s.assigned_role === 'area_supervisor' && !s.assigned_user_id && !(s.location_ids ?? []).length && (
            <span className="font-semibold text-warning-700"> · no plant area — its rounds go to HSE; press Edit</span>
          )}
          {s.retired_at
            ? ` · retired on ${formatDate(s.retired_at)}`
            : !s.is_active && ' · paused'}
        </span>
        {!s.retired_at && (<>
        <button type="button" className={link} onClick={onEdit}>Edit</button>
        <button type="button" className={link} disabled={toggle.isPending}
                onClick={() => { if (!toggle.isPending) toggle.mutate() }}>
          {s.is_active ? 'Pause' : 'Resume'}
        </button>
        {!confirming && (
          <button type="button" className="text-xs font-semibold text-danger-700 hover:underline"
                  onClick={() => setConfirming(true)}>
            Retire
          </button>
        )}
        </>)}
      </div>
      {confirming && (
        <div className="mt-1.5 flex flex-wrap items-center gap-2">
          <span className="flex-1">
            Retire this schedule? It raises no more rounds, and the rounds nobody has started are called off.
            Rounds already done and the forms filled in on them stay on the record.
          </span>
          <button type="button" className={dangerButton} disabled={retire.isPending}
                  onClick={() => { if (!retire.isPending) retire.mutate() }}>
            {retire.isPending ? 'Retiring…' : 'Retire'}
          </button>
          <button type="button" className={secondaryButton} onClick={() => setConfirming(false)}>
            Cancel
          </button>
        </div>
      )}
      <ErrorNote error={toggle.error ?? retire.error} />
    </div>
  )
}

function RenameTemplateDialog({ template, onClose, onDone }: {
  template: Template; onClose: () => void; onDone: () => void
}) {
  const [name, setName] = useState(template.name)
  const [description, setDescription] = useState(template.description ?? '')
  const save = useMutation({
    mutationFn: () => api.patch(`/api/v1/forms/templates/${template.id}`, {
      name: name.trim(), description: description.trim() || null,
    }),
    onSuccess: () => { onDone(); onClose() },
  })
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 sm:items-center sm:p-4">
      <div className="max-h-[92vh] w-full overflow-y-auto rounded-t-2xl bg-white p-4 sm:max-w-md sm:rounded-2xl">
        <h2 className="text-base font-bold text-neutral-900">Rename form</h2>
        <p className="mt-0.5 font-mono text-xs text-neutral-400">{template.code} — the code does not change</p>
        <label htmlFor="rename-name" className="mb-1 mt-3 block text-sm font-medium text-neutral-800">Name</label>
        <input id="rename-name" className={inputClass} value={name} maxLength={200}
               onChange={(e) => setName(e.target.value)} />
        <label htmlFor="rename-description" className="mb-1 mt-3 block text-sm font-medium text-neutral-800">Description</label>
        <textarea id="rename-description" rows={3}
                  className="w-full rounded-lg border border-neutral-300 bg-white px-3 py-2 text-sm focus:border-primary-400 focus:outline-none"
                  value={description} onChange={(e) => setDescription(e.target.value)} />
        <ErrorNote error={save.error} />
        <div className="mt-4 flex gap-2">
          <button type="button" onClick={onClose}
                  className="min-h-[44px] flex-1 rounded-lg border border-neutral-300 text-sm font-medium text-neutral-700">
            Cancel
          </button>
          <button type="button" disabled={!name.trim() || save.isPending}
                  onClick={() => { if (name.trim() && !save.isPending) save.mutate() }}
                  className="min-h-[44px] flex-[1.4] rounded-lg bg-primary-600 text-sm font-semibold text-white disabled:opacity-50">
            {save.isPending ? 'Saving…' : 'Save'}
          </button>
        </div>
      </div>
    </div>
  )
}

function NewTemplateDialog({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState('')
  const [code, setCode] = useState('')
  const [category, setCategory] = useState('inspection')
  const [error, setError] = useState<string | null>(null)

  const create = useMutation({
    mutationFn: () => api.post('/api/v1/forms/templates', {
      // Derived from the name, because a code nobody chose is one nobody has to
      // think about — but editable, since it appears on every submission number.
      code: code || name.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '').slice(0, 40),
      name, category, description: null,
    }),
    onSuccess: () => { onDone(); onClose() },
    onError: (e: unknown) => setError(e instanceof ApiError ? e.message : String(e)),
  })

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 sm:items-center sm:p-4">
      <div className="max-h-[92vh] w-full overflow-y-auto rounded-t-2xl bg-white p-4 sm:max-w-md sm:rounded-2xl">
        <h2 className="text-base font-bold text-neutral-900">New form</h2>
        <label className="mb-1 mt-3 block text-sm font-medium text-neutral-800">Name</label>
        <input className={inputClass} value={name} onChange={(e) => setName(e.target.value)}
               placeholder="Warehouse Monthly Racking Safety Inspection" />
        <label className="mb-1 mt-3 block text-sm font-medium text-neutral-800">Code</label>
        <input className={inputClass} value={code} onChange={(e) => setCode(e.target.value)}
               placeholder="Left blank, derived from the name" />
        <label className="mb-1 mt-3 block text-sm font-medium text-neutral-800">Kind</label>
        <select className={inputClass} value={category} onChange={(e) => setCategory(e.target.value)}>
          <option value="inspection">Inspection</option>
          <option value="jsa">JSA</option>
          <option value="permit">Permit</option>
          <option value="orientation">Orientation</option>
          <option value="toolbox_talk">Toolbox talk</option>
          <option value="audit">Audit</option>
          <option value="other">Other</option>
        </select>
        {error && <p className="mt-3 rounded-lg bg-danger-50 px-3 py-2 text-sm text-danger-700">{error}</p>}
        <div className="mt-4 flex gap-2">
          <button type="button" onClick={onClose}
                  className="min-h-[44px] flex-1 rounded-lg border border-neutral-300 text-sm font-medium text-neutral-700">
            Cancel
          </button>
          <button type="button" disabled={!name.trim() || create.isPending}
                  onClick={() => { if (name.trim() && !create.isPending) { setError(null); create.mutate() } }}
                  className="min-h-[44px] flex-[1.4] rounded-lg bg-primary-600 text-sm font-semibold text-white disabled:opacity-50">
            {create.isPending ? 'Creating…' : 'Create'}
          </button>
        </div>
      </div>
    </div>
  )
}

/** Make a schedule, or — ★ UAT 19, TC-10 — change one (`existing`). */
function NewScheduleDialog({ template, existing, onClose, onDone }: {
  template: Template; existing?: Schedule; onClose: () => void; onDone: () => void
}) {
  const [name, setName] = useState(existing?.name ?? `${template.name} — recurring`)
  const [frequency, setFrequency] = useState(existing?.frequency ?? 'monthly')
  const [rotation, setRotation] = useState(existing?.rotation ?? 'none')
  const [role, setRole] = useState(existing?.assigned_role ?? 'ehs_coordinator')
  const [leadDays, setLeadDays] = useState(existing?.lead_days ?? 7)
  // A week out, read off the local calendar. `toISOString` would push this a
  // day late for anyone west of UTC, which at UTC-4 means every evening.
  const [nextDue, setNextDue] = useState(() => {
    if (existing) return existing.next_due_on
    const d = new Date(); d.setDate(d.getDate() + 7)
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${
      String(d.getDate()).padStart(2, '0')}`
  })
  const [departments, setDepartments] = useState<string[]>(existing?.department_ids ?? [])
  // ★ UAT 20: the plant area it is filled in for. An Area Supervisor round
  // goes to whoever is responsible for that area; with none, it fell to HSE.
  const [areaId, setAreaId] = useState<string | null>(existing?.location_ids?.[0] ?? null)
  const [error, setError] = useState<string | null>(null)

  const depts = useQuery({
    queryKey: ['departments'],
    queryFn: () => api.get<{ id: string; name: string }[]>('/api/v1/settings/departments'),
    retry: false,
  })

  const create = useMutation({
    mutationFn: () => {
      const body = {
        template_id: template.id, name, frequency, rotation,
        department_ids: rotation === 'department' ? departments : [],
        location_ids: areaId ? [areaId] : [], assigned_role: role, lead_days: leadDays,
        assigned_user_id: existing?.assigned_user_id ?? null,
        next_due_on: nextDue, is_active: existing?.is_active ?? true,
      }
      return existing
        ? api.patch(`/api/v1/forms/schedules/${existing.id}`, body)
        : api.post('/api/v1/forms/schedules', body)
    },
    onSuccess: () => { onDone(); onClose() },
    onError: (e: unknown) => setError(e instanceof ApiError ? e.message : String(e)),
  })

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/40 sm:items-center sm:p-4">
      <div className="max-h-[92vh] w-full overflow-y-auto rounded-t-2xl bg-white p-4 sm:max-w-md sm:rounded-2xl">
        <h2 className="text-base font-bold text-neutral-900">{existing ? 'Edit schedule' : 'Schedule'}</h2>
        <p className="mt-0.5 text-xs text-neutral-500">{template.name}</p>

        <label className="mb-1 mt-3 block text-sm font-medium text-neutral-800">Name</label>
        <input className={inputClass} value={name} onChange={(e) => setName(e.target.value)} />

        <div className="mt-3 grid grid-cols-2 gap-2">
          <div>
            <label className="mb-1 block text-sm font-medium text-neutral-800">How often</label>
            <select className={inputClass} value={frequency} onChange={(e) => setFrequency(e.target.value)}>
              {['daily', 'weekly', 'monthly', 'quarterly', 'annual'].map((f) => (
                <option key={f} value={f}>{f}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-sm font-medium text-neutral-800">{existing ? 'Next due' : 'First due'}</label>
            <input type="date" className={inputClass} value={nextDue}
                   onChange={(e) => setNextDue(e.target.value)} />
          </div>
        </div>

        <label className="mb-1 mt-3 block text-sm font-medium text-neutral-800">Coverage</label>
        <select className={inputClass} value={rotation} onChange={(e) => setRotation(e.target.value)}>
          <option value="none">The same place every time</option>
          <option value="department">One department per cycle, in turn</option>
        </select>
        {rotation === 'department' && (
          <>
            <p className="mb-1.5 mt-2 text-xs text-neutral-500">
              Tick the departments in the order they should come round. This is how the JHSC
              inspection works — one a month, cycling through.
            </p>
            <div className="flex flex-wrap gap-1.5">
              {(depts.data ?? []).map((d) => {
                const on = departments.includes(d.id)
                return (
                  <button key={d.id} type="button"
                          onClick={() => setDepartments(on
                            ? departments.filter((x) => x !== d.id)
                            : [...departments, d.id])}
                          className={`min-h-[36px] rounded-full border px-2.5 text-xs font-medium ${
                            on ? 'border-primary-300 bg-primary-50 text-primary-700'
                               : 'border-neutral-300 bg-white text-neutral-700'}`}>
                    {on && `${departments.indexOf(d.id) + 1}. `}{d.name}
                  </button>
                )
              })}
            </div>
            {depts.isError && (
              <p className="mt-1 text-xs text-neutral-500">
                Department list unavailable — the rotation can be set from the API for now.
              </p>
            )}
          </>
        )}

        <label className="mb-1 mt-3 block text-sm font-medium text-neutral-800">Who is asked</label>
        <select className={inputClass} value={role} onChange={(e) => setRole(e.target.value)}>
          <option value="ehs_coordinator">HSE Coordinator</option>
          <option value="ehs_manager">HSE Manager</option>
          <option value="jhsc_member">JHSC Member</option>
          <option value="area_supervisor">Area Supervisor</option>
        </select>

        <label className="mb-1 mt-3 block text-sm font-medium text-neutral-800">
          Plant area{role === 'area_supervisor' && !existing?.assigned_user_id
            && <span className="text-danger-600"> *</span>}
        </label>
        <LocationSelect value={areaId} onChange={(id) => setAreaId(id)}
                        placeholder="Where is it filled in?" />
        <p className="mt-1 text-xs text-neutral-500">
          {role === 'area_supervisor'
            ? 'Each round goes to whoever is responsible for this area (Settings → Plant areas).'
            : 'Optional. The rounds are filed against it.'}
        </p>

        <label htmlFor="schedule-lead-days" className="mb-1 mt-3 block text-sm font-medium text-neutral-800">
          Days ahead it is handed out
        </label>
        <input id="schedule-lead-days" type="number" min={0} max={90} className={inputClass} value={leadDays}
               onChange={(e) => setLeadDays(Math.max(0, Math.min(90, Number(e.target.value) || 0)))} />

        {error && <p className="mt-3 rounded-lg bg-danger-50 px-3 py-2 text-sm text-danger-700">{error}</p>}
        <div className="mt-4 flex gap-2">
          <button type="button" onClick={onClose}
                  className="min-h-[44px] flex-1 rounded-lg border border-neutral-300 text-sm font-medium text-neutral-700">
            Cancel
          </button>
          <button type="button" disabled={create.isPending}
                  onClick={() => { if (!create.isPending) { setError(null); create.mutate() } }}
                  className="min-h-[44px] flex-[1.4] rounded-lg bg-primary-600 text-sm font-semibold text-white disabled:opacity-50">
            {create.isPending ? 'Saving…' : 'Save'}
          </button>
        </div>
      </div>
    </div>
  )
}

/**
 * Archive, restore, delete.
 *
 * ★ Round 5, box 7: "provide a way to delete or archive all the forms."
 * `is_active` had been on the template since the first migration with no
 * endpoint to set it, so nothing could ever be taken out of the list.
 *
 * What refers to the form is fetched *before* the question is asked, so the
 * confirmation can say what will happen rather than the person finding out from
 * a refusal. Delete is only offered when nothing points at it at all — the
 * server refuses anyway, and offering a button that always fails is how people
 * learn to distrust the others.
 */
function TemplateLifecycle({ template, onChanged }: {
  template: Template; onChanged: () => void
}) {
  const [asking, setAsking] = useState(false)
  const refs = useQuery({
    queryKey: ['form-template-refs', template.id],
    queryFn: () => api.get<References>(
      `/api/v1/forms/templates/${template.id}/references`),
    enabled: asking,
  })

  const act = useMutation({
    mutationFn: (what: 'archive' | 'restore' | 'delete') => (
      what === 'delete'
        ? api.del(`/api/v1/forms/templates/${template.id}`)
        : api.post(`/api/v1/forms/templates/${template.id}/${what}`, {})
    ),
    onSuccess: () => { setAsking(false); onChanged() },
  })

  const used = refs.data
    ? refs.data.submissions + refs.data.schedules + refs.data.equipment
      + refs.data.settings
    : null

  if (!asking) {
    return (
      <button type="button" onClick={() => setAsking(true)}
              className="flex min-h-[36px] items-center gap-1 rounded-lg border border-neutral-300 px-2.5 text-xs font-medium text-neutral-700">
        <Archive className="h-3.5 w-3.5" aria-hidden />
        {template.is_active ? 'Archive' : 'Restore'}
      </button>
    )
  }

  return (
    <div className="w-full rounded-lg border border-neutral-300 bg-neutral-50 p-2.5">
      {refs.isLoading && <p className="text-xs text-neutral-500">Checking what uses it…</p>}
      {refs.isError && <p className="text-xs text-danger-700">
        Could not check what uses this form. Nothing has been changed.
      </p>}
      {/* ★ Restoring does not switch the schedules back on, on purpose: a monthly
          form archived six months ago would raise six overdue rounds the moment
          it came back. Said here because an undocumented omission and a
          deliberate one look the same from outside. */}
      {!template.is_active && (
        <p className="mb-1.5 text-xs text-neutral-600">
          Putting it back makes it available to fill in again. Its schedule stays
          off — start it again from <b>Schedule</b> when you want the rounds to
          resume.
        </p>
      )}
      {refs.data && (
        <p className="text-xs text-neutral-700">
          {used === 0
            ? 'Nothing has been filled in on this form and nothing points at it.'
            : `${refs.data.submissions} filled in · ${refs.data.schedules} schedule(s) · ${refs.data.equipment} item(s) scan to it.`
              + (refs.data.settings ? ' This is the committee’s minutes form.' : '')}
        </p>
      )}
      <ErrorNote error={act.error} />
      <div className="mt-2 flex flex-wrap gap-2">
        {template.is_active ? (
          <button type="button" className={secondaryButton} disabled={act.isPending}
                  onClick={() => { if (!act.isPending) act.mutate('archive') }}>
            {act.isPending ? 'Working…' : 'Archive it'}
          </button>
        ) : (
          <button type="button" className={secondaryButton} disabled={act.isPending}
                  onClick={() => { if (!act.isPending) act.mutate('restore') }}>
            {act.isPending ? 'Working…' : 'Put it back'}
          </button>
        )}
        {used === 0 && (
          <button type="button" className={dangerButton} disabled={act.isPending}
                  onClick={() => { if (!act.isPending) act.mutate('delete') }}>
            Delete it for good
          </button>
        )}
        <button type="button" className={secondaryButton} onClick={() => setAsking(false)}>
          Cancel
        </button>
      </div>
    </div>
  )
}
