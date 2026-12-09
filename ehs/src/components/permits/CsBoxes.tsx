/**
 * HSE-CS001 pages 1 and 2: the boxes of the confined space entry permit.
 *
 * ★ HSE: "Mirror the paper layout." The same boxes in the same order, ticked
 * here instead of in pen. Changed while the permit is being prepared; once
 * live it reads as the paper does.
 *
 * ★ Round 21, TC-15: "make the Training verification checklist 2 columns
 * wide. draw a box around rescue method, attendant requirements, …" — the
 * checklist is two columns from tablet width up (one on a phone), and each
 * Yes/N/A and communication group sits in its own box.
 */
import { useState, type ReactNode } from 'react'
import { useMutation } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { Field, ErrorNote, inputClass, Pill, primaryButton, SectionTitle } from '@/components/ui'
import {
  list, onPermit, rec, str, YES_NA, type Item, type PaperLists, type PaperPermit,
  type RosterLine,
} from './paper'

type Details = Record<string, unknown>
// `building_number` is a round 20 LOTO box, gone in round 21; kept here so an
// old permit's value is never sent back.
const SERVER_KEYS = new Set(['form', 'closing', 'ticked_by', 'building_number'])

/** Which names the system checks for each line of the training checklist.
 *  ★ Round 21: LOTO is asked of workers (and, as before, of the CS
 *  supervisor and the attendant) — not of rescuers, the first aid attendant or
 *  the department supervisor. */
const TRAINING_EVIDENCE: Record<string, { roles: string[]; cert: string; note?: string }> = {
  entrants_cs: { roles: ['worker'], cert: 'confined_space' },
  // ★ Round 22, HSE (c21-gascourse): "gas detection is a component in the
  // confined space training and is not a seperate course."
  entrants_gas: {
    roles: ['worker'], cert: 'confined_space',
    note: 'Gas detection is part of the Confined Space training, not a separate course.',
  },
  attendant: { roles: ['attendant'], cert: 'confined_space' },
  rescue_team: { roles: ['rescue_lead', 'rescuer'], cert: 'confined_space' },
  all_loto: { roles: ['worker', 'cs_supervisor', 'attendant'], cert: 'loto' },
}

/** The bordered box HSE asked for around each group of page 2. */
const BOX = 'rounded-lg border border-neutral-300 p-2.5'


export function CsBoxes({ permit, lists, roster, editable, onSaved }: {
  permit: PaperPermit; lists: PaperLists['cs']; roster: RosterLine[]
  editable: boolean; onSaved: () => void
}) {
  const [draft, setDraft] = useState<Details>(permit.details)
  const [dirty, setDirty] = useState(false)
  const set = (key: string, value: unknown) => {
    setDraft((d) => ({ ...d, [key]: value })); setDirty(true)
  }
  const save = useMutation({
    // Only the paper's boxes go back; the form name, the closing answers and
    // who ticked what are the server's to keep.
    mutationFn: () => api.put(`/api/v1/permits/${permit.id}/details`, Object.fromEntries(
      Object.entries(draft).filter(([k]) => !SERVER_KEYS.has(k)))),
    onSuccess: () => { setDirty(false); onSaved() },
  })

  const checks = (key: string, items: Item[], other?: string) => (
    <CheckGroup items={items} value={list(draft[key])} disabled={!editable}
                onChange={(v) => set(key, v)}>
      {other && list(draft[key]).includes('other') && (
        <input className={inputClass} disabled={!editable} value={str(draft[other])}
               aria-label="Describe other" placeholder="Describe"
               onChange={(e) => set(other, e.target.value)} />
      )}
    </CheckGroup>
  )

  return (
    <div className="mt-4 flex flex-col gap-4">
      <section>
        <SectionTitle className="mb-1.5">The space</SectionTitle>
        <div className="grid gap-2 sm:grid-cols-2">
          <Field label="Space name">
            <input className={inputClass} disabled={!editable} value={str(draft.space_name)}
                   onChange={(e) => set('space_name', e.target.value)} placeholder="Silo 3" />
          </Field>
          <Field label="Ventilation method">
            <Radio name={`vent-${permit.id}`} items={lists.ventilation} disabled={!editable}
                   value={str(draft.ventilation)} onChange={(v) => set('ventilation', v)} />
          </Field>
        </div>
        <div className="mt-2 flex flex-col gap-1.5 text-sm">
          <label className="flex flex-wrap items-center gap-2">
            <input type="checkbox" disabled={!editable} checked={Boolean(draft.periodic_detection)}
                   onChange={(e) => set('periodic_detection', e.target.checked)} />
            Additional gas detection to be completed periodically at
            <input className={`${inputClass} !w-20`} inputMode="numeric" disabled={!editable}
                   aria-label="Interval in minutes"
                   value={draft.detection_interval_min == null ? '' : String(draft.detection_interval_min)}
                   onChange={(e) => set('detection_interval_min',
                                        e.target.value === '' ? null : Number(e.target.value))} />
            min intervals
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" disabled={!editable} checked={Boolean(draft.entrant_wears_detector)}
                   onChange={(e) => set('entrant_wears_detector', e.target.checked)} />
            Entrant shall wear detector for entire duration inside the space.
          </label>
        </div>
        <div className="mt-2 grid gap-2 sm:grid-cols-2">
          <Field label="Number of days till next calibration"
                 hint="Of the gas detector used for the pre-entry test">
            <input className={inputClass} inputMode="numeric" disabled={!editable}
                   value={draft.calibration_days == null ? '' : String(draft.calibration_days)}
                   onChange={(e) => set('calibration_days',
                                        e.target.value === '' ? null : Number(e.target.value))} />
          </Field>
          <Field label="Oxygen monitor number">
            <input className={inputClass} disabled={!editable} value={str(draft.oxygen_monitor_no)}
                   onChange={(e) => set('oxygen_monitor_no', e.target.value)} placeholder="4" />
          </Field>
        </div>
      </section>

      <section>
        <SectionTitle className="mb-1.5">Training verification checklist</SectionTitle>
        <p className="mb-1 text-xs text-neutral-500">
          Must be confirmed before entry authorization. Beside each line, what the
          training records say about the people named on this permit.
        </p>
        <ul className="grid gap-1.5 sm:grid-cols-2">
          {lists.training_checks.map((c) => {
            const training = rec(draft.training)
            const evidence = TRAINING_EVIDENCE[c.key]
            const people = onPermit(roster).filter((r) => r.capacity !== 'gas_tester'
              && (!evidence || evidence.roles.length === 0 || evidence.roles.includes(r.capacity)))
            return (
              <li key={c.key} className="min-w-0 rounded-lg border border-neutral-200 px-2.5 py-1.5">
                <label className="flex items-start gap-2 text-sm">
                  <input type="checkbox" className="mt-1" disabled={!editable}
                         checked={Boolean(training[c.key])}
                         onChange={(e) => set('training', { ...training, [c.key]: e.target.checked })} />
                  <span>{c.label}</span>
                </label>
                {evidence?.note && <p className="pl-6 text-xs text-neutral-500">{evidence.note}</p>}
                {evidence && (
                  <div className="mt-1 flex flex-wrap gap-1 pl-6">
                    {people.length === 0 && <span className="text-xs text-neutral-400">Nobody named yet</span>}
                    {uniqueByPerson(people).map((r) => {
                      if (r.contractor_training) {
                        return (
                          <Pill key={r.id} tone="info">
                            {r.person_name}: contractor, training seen
                          </Pill>
                        )
                      }
                      const cert = r.certs.find((x) => x.key === evidence.cert)
                      return (
                        <Pill key={r.id} tone={cert?.valid ? 'ok' : 'bad'}>
                          {r.person_name}: {cert?.valid ? 'certificate valid' : 'no valid certificate'}
                        </Pill>
                      )
                    })}
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      </section>

      <div className="grid gap-4 sm:grid-cols-2">
        <section>
          <SectionTitle className="mb-1.5">Items required to reduce or eliminate risk</SectionTitle>
          {checks('risk_items', lists.risk_items, 'risk_other')}
        </section>
        <section>
          <SectionTitle className="mb-1.5">Identified hazards</SectionTitle>
          {checks('hazards', lists.hazards)}
          <Field label="Other known hazards specific to the space">
            <textarea className={`${inputClass} min-h-[52px] py-2`} disabled={!editable}
                      value={str(draft.hazards_other)}
                      onChange={(e) => set('hazards_other', e.target.value)} />
          </Field>
        </section>
      </div>

      <section>
        <SectionTitle className="mb-1.5">Personal protective equipment</SectionTitle>
        {checks('ppe', lists.ppe)}
        <Field label="Other PPE required">
          <input className={inputClass} disabled={!editable} value={str(draft.ppe_other)}
                 onChange={(e) => set('ppe_other', e.target.value)} />
        </Field>
      </section>

      <div className="grid gap-3 sm:grid-cols-2">
        <YesNaGroup title="Rescue method" items={lists.rescue_method} editable={editable}
                    value={rec(draft.rescue_method)} name={`rm-${permit.id}`}
                    onChange={(v) => set('rescue_method', v)} />
        <YesNaGroup title="Attendant requirement" items={lists.attendant_requirement}
                    editable={editable} value={rec(draft.attendant_requirement)}
                    name={`ar-${permit.id}`} onChange={(v) => set('attendant_requirement', v)} />
      </div>

      <div className="grid gap-3 lg:grid-cols-3">
        <section className={BOX}>
          <SectionTitle className="mb-1.5">Entrant communication</SectionTitle>
          {checks('entrant_comm', lists.entrant_comm, 'entrant_comm_other')}
        </section>
        <section className={BOX}>
          <SectionTitle className="mb-1.5">Entry watch to entrants observed</SectionTitle>
          {checks('entry_watch', lists.entry_watch, 'entry_watch_other')}
        </section>
        <section className={BOX}>
          <SectionTitle className="mb-1.5">Backup communication method</SectionTitle>
          {checks('backup_comm', lists.backup_comm, 'backup_comm_other')}
        </section>
      </div>

      {editable && dirty && (
        <div className="flex items-center justify-end gap-2" data-print="hide">
          <ErrorNote error={save.error} />
          <button type="button" className={primaryButton} disabled={save.isPending}
                  onClick={() => { if (!save.isPending) save.mutate() }}>
            {save.isPending ? 'Saving…' : 'Save the permit boxes'}
          </button>
        </div>
      )}
    </div>
  )
}

function uniqueByPerson(lines: RosterLine[]): RosterLine[] {
  const seen = new Set<string>()
  return lines.filter((r) => {
    const k = r.user_id ?? r.person_name
    if (seen.has(k)) return false
    seen.add(k)
    return true
  })
}

export function CheckGroup({ items, value, disabled, onChange, children }: {
  items: Item[]; value: string[]; disabled: boolean
  onChange: (next: string[]) => void; children?: ReactNode
}) {
  return (
    <div className="flex flex-col gap-1">
      <div className="grid gap-x-3 gap-y-1 sm:grid-cols-2">
        {items.map((i) => (
          <label key={i.key} className="flex items-start gap-2 text-sm text-neutral-800">
            <input type="checkbox" className="mt-1" disabled={disabled}
                   checked={value.includes(i.key)}
                   onChange={(e) => onChange(e.target.checked
                     ? [...value, i.key] : value.filter((v) => v !== i.key))} />
            <span>{i.label}</span>
          </label>
        ))}
      </div>
      {children}
    </div>
  )
}

export function Radio({ name, items, value, disabled, onChange }: {
  name: string; items: Item[]; value: string; disabled: boolean
  onChange: (v: string) => void
}) {
  return (
    <div className="flex flex-wrap gap-3 text-sm">
      {items.map((i) => (
        <label key={i.key} className="flex items-center gap-1.5">
          <input type="radio" name={name} disabled={disabled} checked={value === i.key}
                 onChange={() => onChange(i.key)} />
          {i.label}
        </label>
      ))}
    </div>
  )
}

function YesNaGroup({ title, items, value, editable, name, onChange }: {
  title: string; items: Item[]; value: Record<string, string | boolean>
  editable: boolean; name: string; onChange: (v: Record<string, string | boolean>) => void
}) {
  return (
    <section className={BOX}>
      <SectionTitle className="mb-1.5">{title} (Yes / N/A)</SectionTitle>
      <ul className="flex flex-col gap-1.5">
        {items.map((i) => (
          <li key={i.key} className="text-sm">
            <span className="block text-neutral-800">{i.label}</span>
            <Radio name={`${name}-${i.key}`} items={YES_NA} disabled={!editable}
                   value={str(value[i.key])} onChange={(v) => onChange({ ...value, [i.key]: v })} />
          </li>
        ))}
      </ul>
    </section>
  )
}
