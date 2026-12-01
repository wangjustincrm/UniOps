/**
 * Adding the people of a position to a course session.
 *
 * ★ UAT 19: "build the schedule a course session by position as documented
 * from the last round." HSE's round 18 answer: no scheduling by department;
 * the coordinator picks a position, and the people in that position who still
 * need the training are shown and added. Needing it is what the compliance
 * report means by it — never taken, or the latest certificate expired — and
 * the server decides it (crud/training.needs_by_position), so this list and
 * that report cannot disagree. Those are offered ticked; the rest of the
 * position is listed unticked, so somebody up to date can still be added.
 *
 * Used where a session is scheduled (it does not exist yet, so the course is
 * asked) and on the session's roster (its coordinator may hold no training
 * permission, so the session is asked).
 */
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { formatDate } from '@/lib/formatDate'
import { Field, inputClass, LoadFailedNote, secondaryButton } from '@/components/ui'

export interface PositionPerson {
  user_id: string; name: string | null; department_name: string | null
  need: 'missing' | 'expired' | 'current'; expires_on: string | null
  enrolled: boolean
}
interface PositionNeed {
  position_id: string; code: string; name: string; requires: boolean
  people: PositionPerson[]
}

const NEED_WORDS = {
  missing: 'Never taken',
  expired: 'Expired',
  current: 'Up to date',
} as const

export default function AddByPosition({ url, already = [], onAdd, busy = false, addLabel }: {
  /** Where the positions come from; null while there is nothing to ask about. */
  url: string | null
  /** Already chosen here, shown as on the list rather than offered again. */
  already?: string[]
  onAdd: (people: PositionPerson[]) => void
  busy?: boolean
  /** The button's words, with the count put in. */
  addLabel: (n: number) => string
}) {
  const [positionId, setPositionId] = useState('')
  // What has been unticked or ticked by hand, over the defaults.
  const [picked, setPicked] = useState<Record<string, boolean>>({})
  const positions = useQuery({
    queryKey: ['by-position', url],
    queryFn: () => api.get<PositionNeed[]>(url!),
    enabled: Boolean(url),
  })
  if (!url) return null
  const position = positions.data?.find((p) => p.position_id === positionId)
  const on = (p: PositionPerson) => !p.enrolled && !already.includes(p.user_id)
  const ticked = (p: PositionPerson) => on(p) && (picked[p.user_id] ?? p.need !== 'current')
  const chosen = position?.people.filter(ticked) ?? []
  const needing = (p: PositionNeed) => p.people.filter((x) => x.need !== 'current' && on(x)).length

  return (
    <div className="flex flex-col gap-2">
      <Field label="Add people by position"
             hint="Those in the position who have never taken this course, or whose certificate has expired, are ticked">
        <select className={inputClass} value={positionId} aria-label="Position"
                onChange={(e) => { setPositionId(e.target.value); setPicked({}) }}>
          <option value="">{positions.isPending ? 'Loading…' : 'Choose a position…'}</option>
          {positions.data?.map((p) => (
            <option key={p.position_id} value={p.position_id}>
              {p.name} — {needing(p)} of {p.people.length} need it{p.requires ? ' (requires this course)' : ''}
            </option>
          ))}
        </select>
      </Field>
      {positions.isError && <LoadFailedNote what="The positions" />}
      {positions.data?.length === 0 && (
        <p className="text-xs text-neutral-500">No position has anybody in it. People are put in positions under Settings → Positions.</p>
      )}
      {position && (
        <>
          <ul className="grid grid-cols-1 gap-x-3 gap-y-1 sm:grid-cols-2">
            {position.people.map((p) => (
              <li key={p.user_id}>
                <label className={`flex items-start gap-2 rounded-lg px-2 py-1.5 text-sm ${
                  on(p) ? 'text-neutral-800 hover:bg-neutral-50' : 'text-neutral-400'}`}>
                  <input type="checkbox" className="mt-0.5" disabled={!on(p)} checked={ticked(p) || !on(p)}
                         onChange={(e) => setPicked({ ...picked, [p.user_id]: e.target.checked })} />
                  <span className="min-w-0 flex-1">
                    {p.name ?? 'Unknown person'}
                    <span className="block text-xs text-neutral-500">
                      {!on(p) ? 'Already on the list' : NEED_WORDS[p.need]}
                      {p.expires_on && on(p) && ` · ${p.need === 'expired' ? 'expired' : 'until'} ${formatDate(p.expires_on)}`}
                      {p.department_name && ` · ${p.department_name}`}
                    </span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
          <div className="flex justify-end">
            <button type="button" className={secondaryButton} disabled={chosen.length === 0 || busy}
                    onClick={() => { if (chosen.length && !busy) { onAdd(chosen); setPicked({}) } }}>
              {addLabel(chosen.length)}
            </button>
          </div>
        </>
      )}
    </div>
  )
}
