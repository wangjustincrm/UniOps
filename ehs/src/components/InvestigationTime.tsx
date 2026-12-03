/**
 * How long the investigation took, under the incident's timeline.
 *
 * ★ UAT 20 (c20-cost): "measure the time from when a worker clicks on the
 * 'start the investigation button' to when they sign and click on the 'save
 * and sign' button as a starting point for cost estimates.. then place that
 * total time as an editable field for the HSE role to confirm it on the
 * incident form? put investigation time up under the timeline on incident
 * forms and a confirmation button for the HSE role to confirm the time is
 * accurate."
 *
 * The measured time is the clock between the two buttons — nights, weekends
 * and breaks included — so it is a starting point: HSE edits it and confirms
 * it. The incident's investigation cost uses HSE's hours, else the measured
 * ones (services/incident_cost.py). Everybody who can open the incident reads
 * it; only HSE edits or confirms.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { formatDateTime } from '@/lib/formatDate'
import {
  ErrorNote, inputSized, LoadFailedNote, Pill, primaryButton, secondaryButton, SectionTitle,
} from '@/components/ui'

interface InvestigationTimeData {
  investigated: boolean
  started_at: string | null; started_by_name: string | null; signed_at: string | null
  measured_hours: string | null; entered_hours: string | null; hours: string | null
  source: 'entered' | 'measured' | 'rules' | 'none'
  confirmed_at: string | null; confirmed_by_name: string | null
}

/** 26.5 → "26.5 hours (1 day 2 h 30 min)": the days are what tells HSE the
 *  clock ran overnight. */
export function hoursWords(value: string | null): string {
  if (value === null) return '—'
  const h = Number(value)
  const total = Math.round(h * 60)
  const days = Math.floor(total / 1440)
  const hrs = Math.floor((total % 1440) / 60)
  const mins = total % 60
  const parts = [days ? `${days} day${days === 1 ? '' : 's'}` : '', hrs ? `${hrs} h` : '',
                 mins ? `${mins} min` : ''].filter(Boolean)
  const n = Number.isInteger(h) ? String(h) : h.toFixed(2).replace(/0$/, '')
  return `${n} hour${h === 1 ? '' : 's'}${parts.length > 1 || days ? ` (${parts.join(' ')})` : ''}`
}

function Line({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-3 border-b border-neutral-100 py-2 last:border-0">
      <dt className="w-40 shrink-0 text-xs text-neutral-500">{label}</dt>
      <dd className="min-w-0 flex-1 text-sm text-neutral-800">{children}</dd>
    </div>
  )
}

export default function InvestigationTime({ incidentId, isHse }: { incidentId: string; isHse: boolean }) {
  const queryClient = useQueryClient()
  const key = ['incident', incidentId, 'investigation-time']
  const q = useQuery({
    queryKey: key,
    queryFn: () => api.get<InvestigationTimeData>(`/api/v1/incidents/${incidentId}/investigation-time`),
  })
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const save = useMutation({
    mutationFn: (body: { hours: string | null; confirm: boolean }) =>
      api.put<InvestigationTimeData>(`/api/v1/incidents/${incidentId}/investigation-time`, body),
    onSuccess: (data) => {
      queryClient.setQueryData(key, data)
      setEditing(false)
      void queryClient.invalidateQueries({ queryKey: ['lost-time', incidentId] })
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    },
  })

  if (q.isError) return <div className="mb-4"><LoadFailedNote what="The investigation time" /></div>
  if (!q.data) return null
  const t = q.data
  const longClock = t.measured_hours !== null && Number(t.measured_hours) > 12
  const used = t.source === 'entered' ? 'entered by HSE' : t.source === 'measured' ? 'as measured' : ''

  return (
    <section aria-label="Investigation time" className="mb-4">
      <SectionTitle className="mb-2.5">Investigation time</SectionTitle>
      <dl className="rounded-lg border border-neutral-200 bg-white p-3.5">
        <Line label="Started">
          {t.started_at ? `${formatDateTime(t.started_at)}${t.started_by_name ? ` · ${t.started_by_name}` : ''}`
            : <span className="text-neutral-500">Not recorded</span>}
        </Line>
        <Line label="Signed">
          {t.signed_at ? formatDateTime(t.signed_at) : <span className="text-neutral-500">Not signed yet</span>}
        </Line>
        <Line label="Measured time">
          {t.measured_hours !== null ? hoursWords(t.measured_hours) : (
            <span className="text-neutral-500">
              {t.signed_at && !t.started_at ? 'The start was not recorded' : 'Not measured yet'}
            </span>
          )}
          {longClock && (
            <span className="block text-xs text-warning-700">
              The clock ran between the two buttons, nights and breaks included. Correct it before confirming.
            </span>
          )}
        </Line>
        <Line label="Investigation time">
          {editing ? (
            <form className="flex flex-wrap items-center gap-2"
                  onSubmit={(e) => {
                    e.preventDefault()
                    if (!save.isPending) save.mutate({ hours: draft.trim() === '' ? null : draft.trim(), confirm: false })
                  }}>
              <input type="number" min={0} step="0.25" aria-label="Investigation time, hours"
                     className={inputSized('w-28')} value={draft} onChange={(e) => setDraft(e.target.value)} />
              <span className="text-xs text-neutral-500">hours</span>
              <button type="submit" className={primaryButton} disabled={save.isPending}>
                {save.isPending ? 'Saving…' : 'Save'}
              </button>
              <button type="button" className={secondaryButton} disabled={save.isPending}
                      onClick={() => setEditing(false)}>Cancel</button>
              <span className="basis-full text-xs text-neutral-500">
                Leave it empty to use the measured time.
              </span>
            </form>
          ) : (
            <>
              <b className="tabular-nums">{hoursWords(t.hours)}</b>
              {used && <span className="text-xs text-neutral-500"> · {used}</span>}
              {t.source === 'rules' && (
                <span className="block text-xs text-neutral-500">
                  Not timed: the cost uses the hours under Settings → Rules until HSE enters them.
                </span>
              )}
              {t.source === 'none' && (
                <span className="block text-xs text-neutral-500">
                  Not investigated yet, so no investigation cost.
                </span>
              )}
            </>
          )}
        </Line>
        <Line label="Confirmed">
          {t.confirmed_at ? (
            <Pill tone="ok">{formatDateTime(t.confirmed_at)}{t.confirmed_by_name ? ` · ${t.confirmed_by_name}` : ''}</Pill>
          ) : <Pill tone="warn">Not confirmed by HSE</Pill>}
        </Line>
      </dl>
      {isHse && !editing && (
        <div className="mt-2 flex flex-wrap gap-2">
          <button type="button" className={secondaryButton}
                  onClick={() => { save.reset(); setDraft(t.hours ?? ''); setEditing(true) }}>
            Edit
          </button>
          {/* Confirms the hours shown; refused by the server while there are none. */}
          <button type="button" className={primaryButton}
                  disabled={save.isPending || t.hours === null || t.confirmed_at !== null}
                  onClick={() => { if (!save.isPending) save.mutate({ hours: t.entered_hours, confirm: true }) }}>
            {t.confirmed_at ? 'Confirmed' : save.isPending ? 'Confirming…' : 'Confirm the time'}
          </button>
        </div>
      )}
      <ErrorNote error={save.error} />
    </section>
  )
}
