/**
 * The hours a lost-time injury cost, and what that makes the incident cost.
 *
 * ★ UAT 19 (SF-15): "the lost-time hours and incident cost was answered on the
 * last round. whats preventing implementation?" Three figures on a lost-time
 * injury, seen only by HSE (round 10): hours a shift, hours missed on the
 * first day, full shifts missed. Hours lost is the hours missed on the first
 * day plus a shift's hours for each full shift missed; the server works it out
 * and keeps it, and works out the Estimated Incident Cost with HSE's rates
 * under Settings → Rules (services/incident_cost.py).
 */
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { Card, ErrorNote, Field, inputClass, primaryButton, SectionTitle, LoadFailedNote } from '@/components/ui'
import TabLink from '@/components/TabLink'

interface LostTime {
  hours_per_shift: string | null; first_day_hours_missed: string | null; shifts_missed: string | null
  hours_lost: string | null; estimated_cost: string | null; rates_missing: string[]
}
const FIELDS = [
  ['hours_per_shift', 'Hours a shift'],
  ['first_day_hours_missed', 'Hours missed on the first day'],
  ['shifts_missed', 'Full shifts missed'],
] as const
type Key = typeof FIELDS[number][0]

export default function LostTimeHours({ incidentId, closed = false }: {
  incidentId: string
  /** ★ UAT 22: read only on a closed incident until it is reopened. */
  closed?: boolean
}) {
  const queryClient = useQueryClient()
  const q = useQuery({
    queryKey: ['lost-time', incidentId],
    queryFn: () => api.get<LostTime>(`/api/v1/incidents/${incidentId}/lost-time`),
  })
  const [draft, setDraft] = useState<Record<Key, string>>({
    hours_per_shift: '', first_day_hours_missed: '', shifts_missed: '' })
  useEffect(() => {
    if (q.data) {
      setDraft({
        hours_per_shift: q.data.hours_per_shift ?? '',
        first_day_hours_missed: q.data.first_day_hours_missed ?? '',
        shifts_missed: q.data.shifts_missed ?? '',
      })
    }
  }, [q.data])
  const save = useMutation({
    mutationFn: () => api.put(`/api/v1/incidents/${incidentId}/lost-time`, Object.fromEntries(
      FIELDS.map(([k]) => [k, draft[k] === '' ? null : draft[k]]))),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['lost-time', incidentId] })
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    },
  })
  const money = (v: string | null) => v === null ? '—'
    : `$${Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

  return (
    <section className="mt-6">
      <SectionTitle>Lost time</SectionTitle>
      {q.isError ? <LoadFailedNote what="The hours lost" /> : (
        <Card>
          <div className="grid gap-3 sm:grid-cols-3">
            {FIELDS.map(([key, label]) => (
              <Field key={key} label={label}>
                <input type="number" min={0} step="0.25" className={inputClass} value={draft[key]}
                       disabled={closed}
                       onChange={(e) => setDraft({ ...draft, [key]: e.target.value })} />
              </Field>
            ))}
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2">
            <p className="min-w-0 flex-1 text-sm text-neutral-700">
              Hours lost: <b className="tabular-nums">{q.data?.hours_lost ?? '—'}</b>
              {' · '}Estimated Incident Cost: <b className="tabular-nums">{money(q.data?.estimated_cost ?? null)}</b>
            </p>
            {!closed && (
              <button type="button" className={primaryButton} disabled={save.isPending}
                      onClick={() => { if (!save.isPending) save.mutate() }}>
                {save.isPending ? 'Saving…' : 'Save the hours'}
              </button>
            )}
          </div>
          {(q.data?.rates_missing.length ?? 0) > 0 && (
            <p className="mt-2 text-xs text-warning-700">
              The cost needs HSE&rsquo;s rates under{' '}
              <TabLink to="/settings/rules" className="underline">Settings → Rules</TabLink>.
            </p>
          )}
          <ErrorNote error={save.error} />
          <p className="mt-2 text-xs text-neutral-500">
            Seen only by HSE. Hours lost are the hours missed on the first day plus a shift&rsquo;s
            hours for each full shift missed.
          </p>
        </Card>
      )}
    </section>
  )
}
