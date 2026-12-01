/**
 * HSE-CS001 page 4, "Rescue Plan for Entry", word for word.
 *
 * ★ HSE: "Rescue plan per permit." The standard plan is the same on every
 * confined space permit and is printed with it; what is particular to this
 * space goes in the notes below it, saved on the permit.
 */
import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { ErrorNote, inputClass, LinkButton, secondaryButton, SectionTitle } from '@/components/ui'

const PLAN: { title: string; lines: string[] }[] = [
  { title: 'Purpose', lines: [
    'To ensure the safe and effective rescue of a worker from a confined space (e.g., silo) in the event of an emergency, without endangering rescuers.'] },
  { title: 'Communication Protocol (if verbal is not effective)', lines: [
    'Verbal and visual are preferred; Entrant and attendant must maintain communication at all times.'] },
  { title: '1. Rescue Type', lines: [
    'Non-entry rescue preferred using retrieval systems (winch, Tripod/Xtirpa).',
    'Entry rescue only if non-entry is not possible, performed by trained and equipped personnel.'] },
  { title: '2. Rescue Equipment (must be installed and ready to use prior to entry)', lines: [
    'Tripod or Xtirpa system with self-retracting lifeline (SRL) and winch.',
    'Full-body harness with dorsal D-ring (required for all entrants).',
    '4-gas detector.',
    'All communications to be completed verbally or by radio on pre-established channel.',
    'Ventilation method (Natural or forced air blower with ducting) confirmed adequate for the space and the work.',
    'Medical equipment to be relatively near.'] },
  { title: '3. Rescue Procedure (Non-entry)', lines: [
    'Maintain constant observation and communication.',
    'If entrant becomes unresponsive or requires help: a. Alert rescue team immediately. b. Notify emergency services via 911 if warranted. c. Attendant begins winch-assisted retrieval using lifeline. d. Continue atmospheric monitoring and ventilation.'] },
  { title: '4. Rescue Procedure (Entry Rescue, if required)', lines: [
    'Entry only by members with confined space training and experience.',
    'Atmospheric monitoring continues.',
    'Second rescuer remains on standby outside.',
    'Entrant is secured and removed using winch or manual lift.',
    'Begin first aid upon extraction.'] },
  { title: '5. Communication & Notification', lines: [
    'Attendant to maintain contact with rescue team and supervisor.',
    'Notify internal HSE contact and call external EMS as needed.'] },
  { title: '6. Post-Rescue Actions', lines: [
    'Secure the area with minimal changes to original.',
    'Incident reported to HSE and Joint Health & Safety Committee.',
    'Decontamination and equipment inspection.',
    'Post Incident Analysis and Review (PIAR) and documentation.'] },
]

export function RescuePlan({ permitId, notes, editable, onSaved }: {
  permitId: string; notes: string; editable: boolean; onSaved: () => void
}) {
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState(notes)
  const save = useMutation({
    mutationFn: () => api.put(`/api/v1/permits/${permitId}/details`, { rescue_plan_notes: draft }),
    onSuccess: onSaved,
  })
  return (
    <section className="mt-4 rounded-lg border border-neutral-200 p-3">
      <div className="flex items-center justify-between gap-2">
        <SectionTitle className="!mb-0">Confined space rescue plan</SectionTitle>
        <LinkButton onClick={() => setOpen(!open)} aria-expanded={open}>
          {open ? 'Hide the plan' : 'Show the plan'}
        </LinkButton>
      </div>
      {/* Always on the printout, whether or not it is open on screen. */}
      <div className={open ? 'mt-2' : 'mt-2 hidden print:block'}>
        {PLAN.map((part) => (
          <div key={part.title} className="mb-2">
            <p className="text-sm font-semibold text-neutral-800">{part.title}</p>
            <ul className="list-disc pl-5 text-sm text-neutral-700">
              {part.lines.map((l) => <li key={l}>{l}</li>)}
            </ul>
          </div>
        ))}
      </div>
      <div className="mt-2">
        <p className="text-xs font-medium text-neutral-700">For this space</p>
        {editable ? (
          <>
            <textarea className={`${inputClass} min-h-[60px] py-2`} value={draft}
                      aria-label="Rescue plan notes for this space"
                      placeholder="Anchor point, retrieval route, where the tripod stands…"
                      onChange={(e) => setDraft(e.target.value)} />
            <ErrorNote error={save.error} />
            {draft !== notes && (
              <div className="mt-1 flex justify-end" data-print="hide">
                <button type="button" className={secondaryButton} disabled={save.isPending}
                        onClick={() => { if (!save.isPending) save.mutate() }}>
                  Save the notes
                </button>
              </div>
            )}
          </>
        ) : (
          <p className="whitespace-pre-wrap text-sm text-neutral-800">{notes || '—'}</p>
        )}
      </div>
    </section>
  )
}
