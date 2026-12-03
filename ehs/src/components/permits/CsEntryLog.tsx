/**
 * HSE-CS001 page 3, the entrants log.
 *
 * ★ "Time in and out refers to the time the worker entered and exited the
 * confined space." The paper repeats Time in / Time out per entrant; here each
 * entry is its own row, so who is inside now is always the first thing shown.
 * Only the workers named on the permit can go in, and only while it is live;
 * getting out is recorded whatever the permit's state.
 *
 * ★ Round 21: a contractor named as a worker has no account, so an entrant is
 * picked by their line on the roster. Rescuers are not logged as entrants.
 */
import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { LogIn, LogOut } from 'lucide-react'
import { api } from '@/lib/api'
import { formatDateTime } from '@/lib/formatDate'
import { ErrorNote, inputClass, secondaryButton, SectionTitle } from '@/components/ui'
import { onPermit, type Entry, type RosterLine } from './paper'

export function CsEntryLog({ permitId, live, entries, roster, mayRecord, onSaved }: {
  permitId: string; live: boolean; entries: Entry[]; roster: RosterLine[]
  mayRecord: boolean; onSaved: () => void
}) {
  const [who, setWho] = useState('')
  const [lock, setLock] = useState<'' | 'yes' | 'no'>('')
  const workers = onPermit(roster).filter((r) => r.capacity === 'worker')
  const inside = entries.filter((e) => !e.time_out)
  const isInside = (w: RosterLine) => inside.some((e) => (w.user_id
    ? e.user_id === w.user_id : !e.user_id && e.person_name === w.person_name))

  const enter = useMutation({
    mutationFn: () => api.post(`/api/v1/permits/${permitId}/entries`,
                               { signature_id: who, lock_applied: lock === 'yes' }),
    onSuccess: () => { setWho(''); setLock(''); onSaved() },
  })
  const leave = useMutation({
    mutationFn: (id: string) => api.post(`/api/v1/permits/${permitId}/entries/${id}/out`, {}),
    onSuccess: onSaved,
  })

  // Grouped by entrant, as the paper's columns are.
  const byPerson = new Map<string, Entry[]>()
  for (const e of entries) {
    const k = e.user_id ?? e.person_name
    byPerson.set(k, [...(byPerson.get(k) ?? []), e])
  }

  return (
    <section className="mt-4">
      <SectionTitle className="mb-1.5">Workers entering the space</SectionTitle>
      <p className={`mb-2 rounded-lg px-3 py-2 text-sm font-semibold ${
        inside.length ? 'bg-warning-50 text-warning-800' : 'bg-neutral-50 text-neutral-600'}`}>
        {inside.length
          ? `Inside now (${inside.length}): ${inside.map((e) => e.person_name).join(', ')}`
          : 'Nobody is inside the space.'}
      </p>
      {byPerson.size > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[480px] text-left text-sm">
            <thead className="text-xs text-neutral-500">
              <tr>
                <th className="py-1 pr-2 font-medium">Name of entrant</th>
                <th className="py-1 pr-2 font-medium">Lock applied</th>
                <th className="py-1 pr-2 font-medium">Time in</th>
                <th className="py-1 pr-2 font-medium">Time out</th>
              </tr>
            </thead>
            <tbody>
              {[...byPerson.values()].flatMap((rows) => rows.map((e, i) => (
                <tr key={e.id} className="border-t border-neutral-100">
                  <td className="py-1.5 pr-2">{i === 0 ? e.person_name : ''}</td>
                  <td className="py-1.5 pr-2">{e.lock_applied ? 'Y' : 'N'}</td>
                  <td className="py-1.5 pr-2 tabular-nums">{formatDateTime(e.time_in)}</td>
                  <td className="py-1.5 pr-2 tabular-nums">
                    {e.time_out ? formatDateTime(e.time_out) : mayRecord ? (
                      <button type="button" className={secondaryButton}
                              disabled={leave.isPending}
                              onClick={() => { if (!leave.isPending) leave.mutate(e.id) }}>
                        <LogOut className="h-4 w-4" aria-hidden />
                        Record time out
                      </button>
                    ) : <span className="font-semibold text-warning-700">Inside</span>}
                  </td>
                </tr>
              )))}
            </tbody>
          </table>
        </div>
      )}
      <ErrorNote error={leave.error} />

      {mayRecord && live && (
        <div className="mt-2 flex flex-wrap items-end gap-2 rounded-lg border border-neutral-200 p-2.5"
             data-print="hide">
          <label className="flex min-w-[200px] flex-1 flex-col gap-1 text-xs font-medium text-neutral-700">
            Entrant
            <select className={inputClass} value={who} onChange={(e) => setWho(e.target.value)}>
              <option value="">Select a worker named on the permit…</option>
              {workers.filter((w) => !isInside(w)).map((w) => (
                <option key={w.id} value={w.id}>
                  {w.person_name}{w.external_company ? ` (${w.external_company})` : ''}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium text-neutral-700">
            Lock applied
            <select className={inputClass} value={lock}
                    onChange={(e) => setLock(e.target.value as '' | 'yes' | 'no')}>
              <option value="">Select…</option>
              <option value="yes">Y</option>
              <option value="no">N</option>
            </select>
          </label>
          <button type="button" className={secondaryButton}
                  disabled={!who || !lock || enter.isPending}
                  onClick={() => { if (!enter.isPending) enter.mutate() }}>
            <LogIn className="h-4 w-4" aria-hidden />
            Record time in
          </button>
          <div className="w-full"><ErrorNote error={enter.error} /></div>
        </div>
      )}
      {!live && inside.length === 0 && entries.length === 0 && (
        <p className="text-xs text-neutral-500">
          No worker enters until the permit is completed, signed and made live.
        </p>
      )}
    </section>
  )
}
