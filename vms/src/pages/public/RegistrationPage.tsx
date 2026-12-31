/** The public visitor registration form — opened from the invitation link or
 *  its QR code, with NO login. Rendered outside the VMS layout (App.tsx), so
 *  it never redirects to the Portal; it calls only the public API. */
import { useCallback, useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { AlertCircle, CheckCircle2, Pencil, Trash2, UserPlus } from 'lucide-react'
import { Button, Card, FormField, Input, Radio, Select, Spinner, addDaysISO } from '@uniops/shell'
import { formatDate } from '@/lib/utils'
import { VISITOR_TYPE_OPTIONS, visitorTypeLabel } from '@/lib/visitOptions'
import { PublicApiError, publicApi, type PublicEntry, type PublicEntryInput, type PublicForm } from '@/lib/publicApi'
import type { VisitorType } from '@/services/api'

const PRIVACY_LINE =
  'The details you enter are used only to register and manage this visit to our site.'

function daysOf(form: PublicForm): string[] {
  const out: string[] = []
  for (let d = form.start_date; d && d <= form.end_date && out.length < 62; d = addDaysISO(d, 1)) out.push(d)
  return out
}

function emptyEntry(form: PublicForm): PublicEntryInput {
  return {
    first_name: '', last_name: '', company_name: '', job_title: null, phone: null, email: null,
    visitor_type: 'other', visit_date: form.start_date, health_answers: form.health_questions_required ? {} : null,
  }
}

/** A row back into the editor. Health answers are never sent back, so a
 *  GMP-grade row is answered again when it is changed. */
function toInput(e: PublicEntry, form: PublicForm): PublicEntryInput {
  return {
    first_name: e.first_name, last_name: e.last_name, company_name: e.company_name, job_title: e.job_title,
    phone: e.phone, email: e.email, visitor_type: e.visitor_type, visit_date: e.visit_date,
    health_answers: form.health_questions_required ? {} : null,
  }
}

export default function RegistrationPage() {
  const { token = '' } = useParams<{ token: string }>()
  const [form, setForm] = useState<PublicForm | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    publicApi.form(token)
      .then((f) => { if (live) setForm(f) })
      .catch((e: unknown) => { if (live) setLoadError(e instanceof Error ? e.message : 'Could not load the form.') })
    return () => { live = false }
  }, [token])

  return (
    <div className="min-h-screen bg-canvas">
      <div className="mx-auto max-w-2xl px-4 py-6 sm:py-10">
        {loadError ? (
          <Card inset className="p-5">
            <p className="flex items-start gap-2 text-sm text-danger-fg">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />{loadError}
            </p>
          </Card>
        ) : !form ? (
          <div className="flex justify-center py-20"><Spinner /></div>
        ) : (
          <FormBody token={token} form={form} onChange={setForm} />
        )}
        {/* Plain text from VMS Admin → Privacy Notice (React escapes it); the
            default line until the form has loaded or when it cannot load. */}
        <p className="mt-6 whitespace-pre-line text-center text-xs text-fg-muted">{form?.privacy_notice || PRIVACY_LINE}</p>
      </div>
    </div>
  )
}

function FormBody({ token, form, onChange }: { token: string; form: PublicForm; onChange: (f: PublicForm) => void }) {
  const [editing, setEditing] = useState<{ id: string | null; data: PublicEntryInput } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const days = daysOf(form)
  const full = form.is_full

  const run = useCallback(async (work: () => Promise<PublicForm>, done: string) => {
    setBusy(true); setError(null); setNotice(null)
    try {
      onChange(await work())
      setEditing(null)
      setNotice(done)
    } catch (e) {
      setError(e instanceof PublicApiError || e instanceof Error ? e.message : 'Something went wrong.')
    } finally {
      setBusy(false)
    }
  }, [onChange])

  const save = () => {
    if (!editing) return
    const data = {
      ...editing.data,
      first_name: editing.data.first_name.trim(),
      last_name: editing.data.last_name.trim(),
      company_name: editing.data.company_name.trim(),
      job_title: editing.data.job_title?.trim() || null,
      phone: editing.data.phone?.trim() || null,
      email: editing.data.email?.trim() || null,
      // The notice this page showed; the row records its version.
      privacy_notice_version: form.privacy_notice_version,
    }
    const id = editing.id
    void run(() => (id ? publicApi.update(token, id, data) : publicApi.add(token, data)),
      id ? 'Visitor updated.' : 'Visitor added.')
  }
  const remove = (e: PublicEntry) => {
    if (!window.confirm(`Remove ${e.first_name} ${e.last_name} from the list?`)) return
    void run(() => publicApi.remove(token, e.id), 'Visitor removed.')
  }

  return (
    <>
      <Card inset className="p-5">
        <p className="text-xs font-medium uppercase tracking-wide text-fg-muted">Visitor registration</p>
        <h1 className="mt-1 break-words text-xl font-semibold text-fg">{form.company_or_event}</h1>
        <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="text-fg-muted">Date{days.length > 1 ? 's' : ''}</dt>
          <dd className="text-fg">
            {form.start_date === form.end_date ? formatDate(form.start_date)
              : `${formatDate(form.start_date)} – ${formatDate(form.end_date)}`}
          </dd>
          <dt className="text-fg-muted">Host</dt><dd className="text-fg">{form.host_name || '—'}</dd>
          <dt className="text-fg-muted">Area</dt><dd className="text-fg">{form.zone_label}</dd>
        </dl>
        <p className="mt-3 text-sm text-fg-secondary">
          {form.is_open
            ? 'Please add one row for each person who will come. You can change or remove the rows you added until your host confirms them; confirmed visitors are marked and can no longer be changed here.'
            : 'This registration is closed. Please contact your host if something needs to change.'}
        </p>
      </Card>

      {notice && (
        <p role="status" className="mt-4 flex items-center gap-2 rounded-md border border-success-line bg-success-soft px-3 py-2 text-sm text-success-fg">
          <CheckCircle2 className="h-4 w-4" />{notice}
        </p>
      )}
      {error && (
        <p role="alert" className="mt-4 flex items-start gap-2 rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-sm text-danger-fg">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />{error}
        </p>
      )}

      <Card inset className="mt-4 p-5">
        <h2 className="text-sm font-semibold text-fg">Visitors you added ({form.entries.length})</h2>
        <p className="mt-1 text-xs text-fg-muted">Only the visitors added from this device are shown here. Others who use the same link cannot see them.</p>
        {form.entries.length === 0 && <p className="mt-2 text-sm text-fg-muted">No visitors yet.</p>}
        <ul className="mt-2 divide-y divide-line-subtle">
          {form.entries.map((e) => (
            <li key={e.id} className="flex flex-wrap items-start justify-between gap-2 py-3">
              <div className="min-w-0 text-sm">
                <p className="font-medium text-fg">{e.first_name} {e.last_name}</p>
                <p className="text-fg-secondary">
                  {[e.company_name, e.job_title, visitorTypeLabel(e.visitor_type)].filter(Boolean).join(' · ')}
                </p>
                <p className="text-xs text-fg-muted">{formatDate(e.visit_date)}{e.is_late ? ' · added late' : ''}</p>
              </div>
              {e.status === 'confirmed' ? (
                <p className="flex items-center gap-1 text-xs font-medium text-success-fg">
                  <CheckCircle2 aria-hidden className="h-3.5 w-3.5" />Confirmed by your host
                </p>
              ) : form.is_open && (
                <div className="flex gap-2">
                  <Button variant="secondary" size="sm" type="button" disabled={busy}
                    onClick={() => { setEditing({ id: e.id, data: toInput(e, form) }); setNotice(null) }}>
                    <Pencil aria-hidden className="h-3.5 w-3.5" />Edit
                  </Button>
                  <Button variant="secondary" size="sm" type="button" disabled={busy} onClick={() => remove(e)}>
                    <Trash2 aria-hidden className="h-3.5 w-3.5" />Remove
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
        {form.is_open && !editing && (
          <Button className="mt-3 w-full sm:w-auto" type="button" disabled={busy || full}
            onClick={() => { setEditing({ id: null, data: emptyEntry(form) }); setNotice(null) }}>
            <UserPlus aria-hidden className="h-4 w-4" />Add a visitor
          </Button>
        )}
        {full && <p className="mt-2 text-xs text-fg-muted">This invitation is full. Please contact your host.</p>}
      </Card>

      {form.is_open && editing && (
        <EntryEditor
          form={form} days={days} value={editing.data} isNew={!editing.id} busy={busy}
          onChange={(data) => setEditing({ ...editing, data })}
          onSave={save} onCancel={() => setEditing(null)}
        />
      )}
    </>
  )
}

function EntryEditor({ form, days, value, isNew, busy, onChange, onSave, onCancel }: {
  form: PublicForm; days: string[]; value: PublicEntryInput; isNew: boolean; busy: boolean
  onChange: (v: PublicEntryInput) => void; onSave: () => void; onCancel: () => void
}) {
  const set = <K extends keyof PublicEntryInput>(k: K, v: PublicEntryInput[K]) => onChange({ ...value, [k]: v })
  const answers = value.health_answers ?? {}
  const allAnswered = !form.health_questions_required
    || form.health_questions.every((q) => answers[q.id] === 'yes' || answers[q.id] === 'no')
  const ready = value.first_name.trim() && value.last_name.trim() && value.visit_date && allAnswered

  return (
    <Card inset className="mt-4 space-y-4 p-5">
      <h2 className="text-sm font-semibold text-fg">{isNew ? 'Add a visitor' : 'Change visitor'}</h2>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <FormField label="First name *">
          <Input value={value.first_name} maxLength={100} autoComplete="given-name"
            onChange={(e) => set('first_name', e.target.value)} />
        </FormField>
        <FormField label="Last name *">
          <Input value={value.last_name} maxLength={100} autoComplete="family-name"
            onChange={(e) => set('last_name', e.target.value)} />
        </FormField>
        <FormField label="Company">
          <Input value={value.company_name} maxLength={200} autoComplete="organization"
            onChange={(e) => set('company_name', e.target.value)} />
        </FormField>
        <FormField label="Job title">
          <Input value={value.job_title ?? ''} maxLength={200} autoComplete="organization-title"
            onChange={(e) => set('job_title', e.target.value)} />
        </FormField>
        <FormField label="Phone">
          <Input type="tel" value={value.phone ?? ''} maxLength={20} autoComplete="tel"
            onChange={(e) => set('phone', e.target.value)} />
        </FormField>
        <FormField label="Email (optional)">
          <Input type="email" value={value.email ?? ''} maxLength={200} autoComplete="email"
            onChange={(e) => set('email', e.target.value)} />
        </FormField>
        <FormField label="Visitor type">
          <Select value={value.visitor_type} className="w-full"
            onChange={(e) => set('visitor_type', e.target.value as VisitorType)}>
            {VISITOR_TYPE_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </Select>
        </FormField>
        <FormField label="Day of the visit *">
          <Select value={value.visit_date} className="w-full" onChange={(e) => set('visit_date', e.target.value)}>
            {days.map((d) => <option key={d} value={d}>{formatDate(d)}</option>)}
          </Select>
        </FormField>
      </div>

      {form.health_questions_required && (
        <fieldset className="space-y-3">
          <legend className="text-sm font-semibold text-fg">Health declaration *</legend>
          <p className="text-xs text-fg-muted">This area needs an answer to each question for this visitor.</p>
          {form.health_questions.map((q) => (
            <div key={q.id} className="rounded-md border border-line p-3">
              <p className="text-sm text-fg">{q.text}</p>
              <div className="mt-2 flex gap-6">
                {(['no', 'yes'] as const).map((a) => (
                  <Radio key={a} name={`hq-${q.id}`} label={a === 'yes' ? 'Yes' : 'No'} checked={answers[q.id] === a}
                    onChange={() => set('health_answers', { ...answers, [q.id]: a })} />
                ))}
              </div>
            </div>
          ))}
        </fieldset>
      )}

      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <Button variant="secondary" type="button" onClick={onCancel} disabled={busy}>Cancel</Button>
        <Button type="button" onClick={onSave} disabled={!ready || busy} loading={busy}>
          {isNew ? 'Add visitor' : 'Save changes'}
        </Button>
      </div>
    </Card>
  )
}
