/**
 * A permit raised on one of HSE's paper forms, laid out as the paper is.
 *
 * Confined space (HSE-CS001): the space and its atmosphere settings, the
 * training verification checklist, risk items, hazards, PPE, rescue and
 * communication (pages 1–2); the sign-off roster and the entrants log (page
 * 3); the closing answers once closed; the rescue plan (page 4). The gas
 * readings are drawn by the permit page's own atmosphere panel, which asks for
 * the paper's Place and initials on these permits.
 *
 * Group LOTO (ENG-F600.01 + ENG-F601.01): see LotoSheet.
 */
import { LoadFailedNote, SectionTitle } from '@/components/ui'
import { formatDateTime } from '@/lib/formatDate'
import { CsBoxes } from './CsBoxes'
import { CsEntryLog } from './CsEntryLog'
import { LotoSheet } from './LotoSheet'
import { PaperRoster } from './PaperRoster'
import { RescuePlan } from './RescuePlan'
import {
  FORM_CS, FORM_LOTO, formOf, rec, str, usePaper, usePaperLists, usePaperRefresh,
  type PaperPermit,
} from './paper'

export function PaperForm({ permit, editable, mayRecord }: {
  permit: PaperPermit
  /** Being prepared, by whoever may change it. */
  editable: boolean
  /** Whoever raised it or issues permits — who may record entries, points. */
  mayRecord: boolean
}) {
  const form = formOf(permit)
  const lists = usePaperLists()
  const paper = usePaper(permit.id)
  const refresh = usePaperRefresh(permit.id)
  if (!lists.data || !paper.data) {
    return (lists.isError || paper.isError)
      ? <LoadFailedNote what="The paper permit" />
      : <p className="mt-4 text-sm text-neutral-500">Loading the permit form…</p>
  }

  if (form === FORM_LOTO) {
    return <LotoSheet permit={permit} paper={paper.data} lists={lists.data.loto}
                      editable={editable} mayRecord={mayRecord} onSaved={refresh} />
  }
  if (form !== FORM_CS) return null

  const cs = lists.data.cs
  // ★ Round 21: the rescue team may change while the permit runs.
  const running = ['scheduled', 'issued', 'suspended'].includes(permit.status)
  const closing = rec(permit.details.closing)
  return (
    <div>
      <p className="mt-3 rounded-lg bg-neutral-50 px-3 py-2 text-xs text-neutral-600">
        Permit expires at end of work described or end time recorded, whichever comes first.
        No worker to enter space until permit completed and signed. Confined space supervisor
        shall remain onsite while the permit is active and staff are within the space.
        (O. Reg. 632/05, s. 5(3)(c), CSA Z1006-16, Clauses 9.4.1–9.4.2)
      </p>
      <CsBoxes key={`${permit.id}-${permit.status}`} permit={permit} lists={cs}
               roster={paper.data.roster} editable={editable} onSaved={refresh} />
      {/* ★ Round 21: in HSE's order, the pre-entry gas tester among them. */}
      <PaperRoster permitId={permit.id} form="cs" roles={cs.roles} roster={paper.data.roster}
                   editable={editable} mayReplace={mayRecord && running && !editable}
                   onSaved={refresh} title="Confined space signoff" />
      <CsEntryLog permitId={permit.id} live={permit.status === 'issued'}
                  entries={paper.data.entries} roster={paper.data.roster}
                  mayRecord={mayRecord} onSaved={refresh} />
      {Object.keys(closing).length > 0 && (
        <section className="mt-4">
          <SectionTitle className="mb-1.5">Confined space closing</SectionTitle>
          <ul className="flex flex-col gap-1 text-sm">
            {cs.closing_checks.map((c) => (
              <li key={c.key} className="flex justify-between gap-3 border-b border-neutral-100 pb-1">
                <span className="min-w-0 text-neutral-700">{c.label}</span>
                <span className="shrink-0 font-semibold uppercase text-neutral-900">
                  {str(closing[c.key]) === 'na' ? 'N/A' : str(closing[c.key]) || '—'}
                </span>
              </li>
            ))}
          </ul>
          {str(closing.gas_alarm_note) && (
            <p className="mt-1 text-sm text-neutral-700">Gas alarm: {str(closing.gas_alarm_note)}</p>
          )}
          <p className="mt-1 text-sm text-neutral-700">
            Time work completed: {formatDateTime(str(closing.work_completed_at) || null)}
          </p>
        </section>
      )}
      <RescuePlan permitId={permit.id} notes={str(permit.details.rescue_plan_notes)}
                  editable={editable} onSaved={refresh} />
    </div>
  )
}
