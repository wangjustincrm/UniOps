/**
 * HSE-CS001 page 3: "To be completed once the work has been completed and the
 * permit can be closed." Confined Space Closing (Yes / No / N/A), the
 * Confined Space Supervisor signoff and the time work completed.
 *
 * The server refuses the close while anybody is inside, while a restoring step
 * is answered No, or when the signer is not a CS supervisor named on the permit.
 * ★ Round 22, HSE: "we leave some spaces open for weeks at a time, on closing
 * questions 2, 3, a no response is acceptable" — those carry `no_ok`.
 *
 * ★ Round 21, TC-15: "the closing questions do not render on a mobile device
 * properly. the first 2 questions are cut off." The dialog was a flex item
 * aligned to the bottom of a scrolling overlay; taller than a phone screen,
 * it overflowed upwards, past where scrolling can reach. Now the overlay
 * scrolls and a full-height inner box does the aligning, so the top of the
 * dialog is always reachable.
 */
import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { ClipboardCheck, X } from 'lucide-react'
import { api } from '@/lib/api'
import { SignaturePad } from '@/components/SignaturePad'
import {
  ErrorNote, Field, inputClass, primaryButton, secondaryButton,
} from '@/components/ui'
import { Radio } from './CsBoxes'
import { YES_NO_NA, type Item, type RosterLine } from './paper'

function localNow(): string {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export function CsCloseDialog({ permitId, permitNo, checks, roster, inside, onClose, onDone }: {
  permitId: string; permitNo: string; checks: (Item & { no_ok?: boolean })[]; roster: RosterLine[]
  inside: string[]; onClose: () => void; onDone: () => void
}) {
  const supervisors = roster.filter((r) => r.capacity === 'cs_supervisor' && !r.replaced_at)
  const [answers, setAnswers] = useState<Record<string, string>>({})
  const [alarmNote, setAlarmNote] = useState('')
  const [completed, setCompleted] = useState(localNow)
  const [note, setNote] = useState('')
  const [supId, setSupId] = useState(supervisors.length === 1 ? supervisors[0].id : '')
  const [signature, setSignature] = useState<string | null>(null)
  const sup = supervisors.find((s) => s.id === supId)

  const close = useMutation({
    mutationFn: () => api.post(`/api/v1/permits/${permitId}/close`, {
      closeout_note: note,
      signature: {
        capacity: 'cs_supervisor', user_id: sup?.user_id, person_name: sup?.person_name, signature,
      },
      closing: {
        ...answers, gas_alarm_note: alarmNote || null,
        work_completed_at: completed ? new Date(completed).toISOString() : null,
      },
    }),
    onSuccess: () => { onDone(); onClose() },
  })
  const answered = checks.every((c) => answers[c.key])

  return (
    <div className="fixed inset-0 z-40 overflow-y-auto bg-black/40">
      <div className="flex min-h-full items-end justify-center p-2 sm:items-center sm:p-4">
      <div role="dialog" aria-modal="true" aria-label="Close the confined space permit"
           className="w-full max-w-2xl rounded-xl bg-white p-3 shadow-xl sm:p-4">
        <div className="mb-3 flex items-start justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-neutral-900">Confined space closing · {permitNo}</h2>
            <p className="text-xs text-neutral-500">
              To be completed once the work has been completed and the permit can be closed.
            </p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close"
                  className="rounded p-1 text-neutral-400 hover:bg-neutral-50">
            <X className="h-4 w-4" />
          </button>
        </div>
        {inside.length > 0 && (
          <p className="mb-2 rounded-lg bg-danger-50 px-3 py-2 text-sm font-semibold text-danger-700">
            Still inside: {inside.join(', ')}. Record their time out first.
          </p>
        )}
        <ol className="flex flex-col gap-2">
          {checks.map((c, i) => (
            <li key={c.key} className="rounded-lg border border-neutral-200 px-2.5 py-2 text-sm">
              <span className="block break-words text-neutral-800">{i + 1}. {c.label}</span>
              <div className="mt-1">
                <Radio name={`close-${c.key}`} items={YES_NO_NA} disabled={false}
                       value={answers[c.key] ?? ''}
                       onChange={(v) => setAnswers((a) => ({ ...a, [c.key]: v }))} />
              </div>
              {c.no_ok && answers[c.key] === 'no' && (
                <p className="mt-1 text-xs text-neutral-500">
                  A No is accepted here: the space may stay open.
                </p>
              )}
            </li>
          ))}
        </ol>
        {answers.gas_alarm === 'yes' && (
          <div className="mt-2">
            <Field label="What happened when the 4 gas alarm activated">
              <textarea className={`${inputClass} min-h-[52px] py-2`} value={alarmNote}
                        onChange={(e) => setAlarmNote(e.target.value)} />
            </Field>
          </div>
        )}
        <div className="mt-3 grid gap-2 sm:grid-cols-2">
          <Field label="Time work completed">
            <input type="datetime-local" className={inputClass} value={completed}
                   onChange={(e) => setCompleted(e.target.value)} />
          </Field>
          <Field label="Confined Space Supervisor signoff">
            <select className={inputClass} value={supId} onChange={(e) => setSupId(e.target.value)}>
              <option value="">Select…</option>
              {supervisors.map((s) => <option key={s.id} value={s.id}>{s.person_name}</option>)}
            </select>
          </Field>
        </div>
        <div className="mt-2">
          <Field label="What state the space was left in">
            <textarea className={`${inputClass} min-h-[52px] py-2`} value={note}
                      onChange={(e) => setNote(e.target.value)}
                      placeholder="Space empty, hatches closed, locks removed, area handed back." />
          </Field>
        </div>
        {sup && (
          <div className="mt-2">
            <SignaturePad value={signature} onChange={setSignature}
                          label={`${sup.person_name} signs here`} />
          </div>
        )}
        <ErrorNote error={close.error} />
        <div className="mt-3 flex justify-end gap-2">
          <button type="button" className={secondaryButton} onClick={onClose}>Cancel</button>
          <button type="button" className={primaryButton}
                  disabled={!answered || !completed || !note.trim() || !sup || !signature
                    || inside.length > 0 || close.isPending}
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
