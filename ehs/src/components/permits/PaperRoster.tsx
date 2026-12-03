/**
 * The names on a paper permit, each with a signature.
 *
 * Confined space (HSE-CS001 page 3, "Confined Space Signoff"): ROLES | NAME |
 * SIGNATURE — Rescue Team Lead, Rescuers, First Aid Attendant, CS Supervisor,
 * Department Supervisor, Workers — plus the pre-entry gas tester from page 1.
 * Group LOTO (ENG-F600.01): approved by, prepared by, completed by, verified by.
 *
 * ★ HSE: "Several people sign on one shared tablet; the CS supervisor types
 * names. One person may hold several roles." Each person is picked from the
 * certified staff only, and signs on the pad on the same screen.
 *
 * ★ Round 21: in HSE's sign-off order; contractors named as workers or
 * rescuers, their training confirmed by the CS supervisor; and a rescuer
 * replaced while the permit is live — the one who left stays on the record.
 */
import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Repeat, Trash2 } from 'lucide-react'
import { api } from '@/lib/api'
import { formatDateTime } from '@/lib/formatDate'
import { SignaturePad } from '@/components/SignaturePad'
import {
  ErrorNote, Field, inputClass, LinkButton, Pill, secondaryButton, SectionTitle,
} from '@/components/ui'
import { CertifiedPersonSelect, type StaffPick } from './CertifiedPersonSelect'
import { Radio } from './CsBoxes'
import type { Role, RosterLine } from './paper'

/** What is sent for a new name: a staff member, or a contractor (round 21). */
type PersonBody = Record<string, string | boolean | null | undefined>

const KINDS = [{ key: 'staff', label: 'Staff' }, { key: 'contractor', label: 'Contractor' }]

export function PaperRoster({ permitId, form, roles, roster, editable, mayReplace = false,
  onSaved, title }: {
  permitId: string
  form: 'cs' | 'loto'
  roles: Role[]
  roster: RosterLine[]
  editable: boolean
  /** ★ Round 21: the permit runs and this person may record — a rescuer may
   *  be replaced by another who takes their place. */
  mayReplace?: boolean
  onSaved: () => void
  title: string
}) {
  const [capacity, setCapacity] = useState('')
  // Bumped after each save, so the entry form starts empty again.
  const [round, setRound] = useState(0)
  const [replacing, setReplacing] = useState<RosterLine | null>(null)
  const active = roster.filter((r) => !r.replaced_at)

  const sign = useMutation({
    mutationFn: (body: PersonBody) => api.post(`/api/v1/permits/${permitId}/signatures`,
                                               { capacity, ...body }),
    onSuccess: () => { setRound((n) => n + 1); onSaved() },
  })
  const replace = useMutation({
    mutationFn: (body: PersonBody) =>
      api.post(`/api/v1/permits/${permitId}/signatures/${replacing?.id}/replace`, body),
    onSuccess: () => { setReplacing(null); onSaved() },
  })
  const remove = useMutation({
    mutationFn: (id: string) => api.del(`/api/v1/permits/${permitId}/signatures/${id}`),
    onSuccess: onSaved,
  })

  // In the sign-off order; a role with room for more shows its open lines.
  // Somebody who left (a replaced rescuer) is listed after the role's own.
  const rows: { role: Role; line: RosterLine | null; n: number }[] = []
  for (const role of roles) {
    const held = active.filter((r) => r.capacity === role.key)
    held.forEach((line, i) => rows.push({ role, line, n: i + 1 }))
    const least = role.min ?? 1
    for (let i = held.length; i < least; i++) rows.push({ role, line: null, n: i + 1 })
    roster.filter((r) => r.capacity === role.key && r.replaced_at)
      .forEach((line) => rows.push({ role, line, n: 0 }))
  }
  const open = roles.filter((r) => r.max == null
    || active.filter((x) => x.capacity === r.key).length < r.max)
  const role = roles.find((r) => r.key === capacity)
  const replacingRole = replacing ? roles.find((r) => r.key === replacing.capacity) : undefined

  return (
    <section className="mt-4">
      <SectionTitle className="mb-1.5">{title}</SectionTitle>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[520px] text-left text-sm">
          <thead className="text-xs text-neutral-500">
            <tr>
              <th className="py-1 pr-2 font-medium">Role</th>
              <th className="py-1 pr-2 font-medium">Name</th>
              <th className="py-1 pr-2 font-medium">Signature</th>
              <th className="py-1 pr-2 font-medium">Certificates</th>
              {(editable || mayReplace) && <th className="py-1" aria-label="Change" />}
            </tr>
          </thead>
          <tbody>
            {rows.map(({ role: r, line, n }) => {
              const left = Boolean(line?.replaced_at)
              const cameFor = line?.replaces_id
                ? roster.find((x) => x.id === line.replaces_id) : undefined
              const tookPlace = line && left ? roster.find((x) => x.replaces_id === line.id) : undefined
              return (
                <tr key={line?.id ?? `${r.key}-${n}`}
                    className={`border-t border-neutral-100 align-top ${left ? 'text-neutral-400' : ''}`}>
                  <td className="py-1.5 pr-2 text-neutral-700">
                    {r.label}{!left && (r.max ?? 2) > 1 ? ` ${n}` : ''}
                    {left && <span className="block text-[11px] font-semibold">Left the permit</span>}
                  </td>
                  <td className="py-1.5 pr-2 text-neutral-900">
                    <span className={left ? 'text-neutral-400 line-through' : ''}>
                      {line?.person_name ?? <span className="text-neutral-400">Not named</span>}
                    </span>
                    {line?.external_company && (
                      <span className="block text-[11px] text-neutral-500">
                        Contractor · {line.external_company}
                      </span>
                    )}
                    {line?.recorded_by_name && (
                      <span className="block text-[11px] text-neutral-400">
                        {formatDateTime(line.signed_at)} · entered by {line.recorded_by_name}
                      </span>
                    )}
                    {cameFor && (
                      <span className="block text-[11px] text-neutral-500">
                        Took the place of {cameFor.person_name}
                      </span>
                    )}
                    {left && line?.replaced_at && (
                      <span className="block text-[11px] text-neutral-500">
                        Left {formatDateTime(line.replaced_at)}
                        {tookPlace ? ` · replaced by ${tookPlace.person_name}` : ''}
                      </span>
                    )}
                  </td>
                  <td className="py-1.5 pr-2">
                    {line?.signature
                      ? <img src={line.signature} alt={`Signature of ${line.person_name}`}
                             className={`h-10 max-w-[160px] object-contain ${left ? 'opacity-40' : ''}`} />
                      : <span className="text-neutral-400">—</span>}
                  </td>
                  <td className="py-1.5 pr-2">
                    <div className="flex flex-wrap gap-1">
                      {line?.certs.map((c) => (
                        <Pill key={c.key} tone={c.valid ? 'ok' : 'bad'}>
                          {c.label}{c.valid ? '' : ': not valid'}
                        </Pill>
                      ))}
                      {line?.contractor_training && (
                        <Pill tone="info">
                          Training seen by {line.contractor_training.seen_by ?? 'the CS supervisor'}
                        </Pill>
                      )}
                    </div>
                    {line?.contractor_training && (
                      <span className="mt-0.5 block text-[11px] text-neutral-500">
                        {line.contractor_training.certs.join(', ')}: {line.contractor_training.note}
                      </span>
                    )}
                  </td>
                  {(editable || mayReplace) && (
                    <td className="py-1.5">
                      {line && !left && editable && (
                        <LinkButton tone="danger" aria-label={`Remove ${line.person_name}`}
                                    disabled={remove.isPending}
                                    onClick={() => { if (!remove.isPending) remove.mutate(line.id) }}>
                          <Trash2 className="h-3.5 w-3.5" aria-hidden />
                        </LinkButton>
                      )}
                      {line && !left && !editable && mayReplace && r.replaceable && (
                        <LinkButton onClick={() => { replace.reset(); setReplacing(line) }}
                                    aria-label={`Replace ${line.person_name}`}>
                          <Repeat className="h-3.5 w-3.5" aria-hidden />
                          Replace
                        </LinkButton>
                      )}
                    </td>
                  )}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <ErrorNote error={remove.error} />

      {replacing && replacingRole && (
        <div className="mt-2 rounded-lg border border-neutral-300 p-2.5" data-print="hide">
          <p className="mb-2 text-sm text-neutral-800">
            {replacing.person_name} leaves the permit. Who takes their place
            as {replacingRole.label}?
          </p>
          <PersonForm key={replacing.id} form={form} role={replacingRole}
                      submitLabel="Replace on the permit" pending={replace.isPending}
                      error={replace.error} onSubmit={(b) => replace.mutate(b)}
                      onCancel={() => setReplacing(null)} />
        </div>
      )}

      {editable && open.length > 0 && (
        <div className="mt-2 rounded-lg border border-neutral-200 p-2.5" data-print="hide">
          <div className="grid gap-2 sm:grid-cols-2">
            <Field label="Role">
              <select className={inputClass} value={capacity}
                      onChange={(e) => { setCapacity(e.target.value); sign.reset() }}>
                <option value="">Select…</option>
                {open.map((r) => <option key={r.key} value={r.key}>{r.label}</option>)}
              </select>
            </Field>
          </div>
          {role && (
            <div className="mt-2">
              <PersonForm key={`${role.key}-${round}`} form={form} role={role}
                          submitLabel="Add to the permit" pending={sign.isPending}
                          error={sign.error} onSubmit={(b) => sign.mutate(b)} />
            </div>
          )}
        </div>
      )}
    </section>
  )
}

/**
 * One person for one role: picked from the certified staff, or — for a role
 * HSE opened to contractors — typed in with their company, the Confined Space
 * Supervisor confirming they have seen the contractor's training.
 */
function PersonForm({ form, role, submitLabel, pending, error, onSubmit, onCancel }: {
  form: 'cs' | 'loto'; role: Role; submitLabel: string; pending: boolean; error: unknown
  onSubmit: (body: PersonBody) => void; onCancel?: () => void
}) {
  const [kind, setKind] = useState('staff')
  const [person, setPerson] = useState<StaffPick | null>(null)
  const [name, setName] = useState('')
  const [company, setCompany] = useState('')
  const [seen, setSeen] = useState(false)
  const [note, setNote] = useState('')
  const [signature, setSignature] = useState<string | null>(null)
  const contractor = kind === 'contractor'
  const who = contractor ? name.trim() : person?.name ?? ''
  const ready = Boolean(who && signature
    && (!contractor || (company.trim() && seen && note.trim())))
  const certs = role.certs.join(', ')

  const submit = () => {
    if (pending || !ready) return
    onSubmit(contractor
      ? { person_name: name.trim(), external_company: company.trim(), signature,
          contractor_training_seen: seen, contractor_training_note: note.trim() }
      : { user_id: person?.userId, person_name: person?.name, signature })
  }

  return (
    <div>
      {role.contractor && (
        <div className="mb-2">
          <Radio name={`kind-${role.key}`} items={KINDS} value={kind} disabled={false}
                 onChange={(v) => { setKind(v); setPerson(null); setSignature(null) }} />
        </div>
      )}
      {contractor ? (
        <div className="grid gap-2 sm:grid-cols-2">
          <Field label="Contractor's name">
            <input className={inputClass} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="Company">
            <input className={inputClass} value={company}
                   onChange={(e) => setCompany(e.target.value)} />
          </Field>
          <div className="sm:col-span-2">
            <label className="flex items-start gap-2 text-sm text-neutral-800">
              <input type="checkbox" className="mt-1" checked={seen}
                     onChange={(e) => setSeen(e.target.checked)} />
              <span>
                I am the Confined Space Supervisor on this permit and I have seen this
                contractor's valid training: {certs}.
              </span>
            </label>
          </div>
          <div className="sm:col-span-2">
            <Field label="What you saw" hint="Course, provider, date or card number">
              <input className={inputClass} value={note} maxLength={500}
                     onChange={(e) => setNote(e.target.value)} />
            </Field>
          </div>
        </div>
      ) : (
        <Field label="Name" hint={certs ? `Only people with valid: ${certs}` : 'Any employee'}>
          <CertifiedPersonSelect form={form} capacity={role.key} value={person}
                                 onChange={setPerson} label={role.label} />
        </Field>
      )}
      {who && (
        <div className="mt-2">
          <SignaturePad value={signature} onChange={setSignature} label={`${who} signs here`} />
        </div>
      )}
      <ErrorNote error={error} />
      <div className="mt-2 flex justify-end gap-2">
        {onCancel && (
          <button type="button" className={secondaryButton} onClick={onCancel}>Cancel</button>
        )}
        <button type="button" className={secondaryButton} disabled={!ready || pending}
                onClick={submit}>
          {submitLabel}
        </button>
      </div>
    </div>
  )
}
