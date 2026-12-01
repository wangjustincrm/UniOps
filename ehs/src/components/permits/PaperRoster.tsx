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
 */
import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Trash2 } from 'lucide-react'
import { api } from '@/lib/api'
import { formatDateTime } from '@/lib/formatDate'
import { SignaturePad } from '@/components/SignaturePad'
import {
  ErrorNote, Field, inputClass, LinkButton, Pill, secondaryButton, SectionTitle,
} from '@/components/ui'
import { CertifiedPersonSelect, type StaffPick } from './CertifiedPersonSelect'
import type { Role, RosterLine } from './paper'

export function PaperRoster({ permitId, form, roles, roster, editable, onSaved, title }: {
  permitId: string
  form: 'cs' | 'loto'
  roles: Role[]
  roster: RosterLine[]
  editable: boolean
  onSaved: () => void
  title: string
}) {
  const [capacity, setCapacity] = useState('')
  const [person, setPerson] = useState<StaffPick | null>(null)
  const [signature, setSignature] = useState<string | null>(null)
  const label = (c: string) => roles.find((r) => r.key === c)?.label ?? c

  const sign = useMutation({
    mutationFn: () => api.post(`/api/v1/permits/${permitId}/signatures`, {
      capacity, user_id: person?.userId, person_name: person?.name, signature,
    }),
    onSuccess: () => { setPerson(null); setSignature(null); onSaved() },
  })
  const remove = useMutation({
    mutationFn: (id: string) => api.del(`/api/v1/permits/${permitId}/signatures/${id}`),
    onSuccess: onSaved,
  })

  // In the paper's order; a role with room for more shows its open lines.
  const rows: { role: Role; line: RosterLine | null; n: number }[] = []
  for (const role of roles) {
    const held = roster.filter((r) => r.capacity === role.key)
    held.forEach((line, i) => rows.push({ role, line, n: i + 1 }))
    const least = role.min ?? 1
    for (let i = held.length; i < least; i++) rows.push({ role, line: null, n: i + 1 })
  }
  const open = roles.filter((r) => r.max == null
    || roster.filter((x) => x.capacity === r.key).length < r.max)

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
              {editable && <th className="py-1" aria-label="Remove" />}
            </tr>
          </thead>
          <tbody>
            {rows.map(({ role, line, n }) => (
              <tr key={line?.id ?? `${role.key}-${n}`} className="border-t border-neutral-100 align-top">
                <td className="py-1.5 pr-2 text-neutral-700">
                  {role.label}{(role.max ?? 2) > 1 ? ` ${n}` : ''}
                </td>
                <td className="py-1.5 pr-2 text-neutral-900">
                  {line?.person_name ?? <span className="text-neutral-400">Not named</span>}
                  {line?.recorded_by_name && (
                    <span className="block text-[11px] text-neutral-400">
                      {formatDateTime(line.signed_at)} · entered by {line.recorded_by_name}
                    </span>
                  )}
                </td>
                <td className="py-1.5 pr-2">
                  {line?.signature
                    ? <img src={line.signature} alt={`Signature of ${line.person_name}`}
                           className="h-10 max-w-[160px] object-contain" />
                    : <span className="text-neutral-400">—</span>}
                </td>
                <td className="py-1.5 pr-2">
                  <div className="flex flex-wrap gap-1">
                    {line?.certs.map((c) => (
                      <Pill key={c.key} tone={c.valid ? 'ok' : 'bad'}>
                        {c.label}{c.valid ? '' : ': not valid'}
                      </Pill>
                    ))}
                  </div>
                </td>
                {editable && (
                  <td className="py-1.5">
                    {line && (
                      <LinkButton tone="danger" aria-label={`Remove ${line.person_name}`}
                                  disabled={remove.isPending}
                                  onClick={() => { if (!remove.isPending) remove.mutate(line.id) }}>
                        <Trash2 className="h-3.5 w-3.5" aria-hidden />
                      </LinkButton>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ErrorNote error={remove.error} />

      {editable && open.length > 0 && (
        <div className="mt-2 rounded-lg border border-neutral-200 p-2.5" data-print="hide">
          <div className="grid gap-2 sm:grid-cols-2">
            <Field label="Role">
              <select className={inputClass} value={capacity}
                      onChange={(e) => { setCapacity(e.target.value); setPerson(null) }}>
                <option value="">Select…</option>
                {open.map((r) => <option key={r.key} value={r.key}>{r.label}</option>)}
              </select>
            </Field>
            {capacity && (
              <Field label="Name"
                     hint={`Only people with valid: ${(roles.find((r) => r.key === capacity)?.certs ?? []).join(', ')}`}>
                <CertifiedPersonSelect form={form} capacity={capacity} value={person}
                                       onChange={setPerson} label={label(capacity)} />
              </Field>
            )}
          </div>
          {person && (
            <div className="mt-2">
              <SignaturePad value={signature} onChange={setSignature}
                            label={`${person.name} signs here`} />
            </div>
          )}
          <ErrorNote error={sign.error} />
          <div className="mt-2 flex justify-end">
            <button type="button" className={secondaryButton}
                    disabled={!capacity || !person || !signature || sign.isPending}
                    onClick={() => { if (!sign.isPending) sign.mutate() }}>
              Add to the permit
            </button>
          </div>
        </div>
      )}
    </section>
  )
}
