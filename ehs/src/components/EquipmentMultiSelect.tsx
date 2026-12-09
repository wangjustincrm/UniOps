/**
 * Several pieces of equipment from the equipment register, in the order picked.
 *
 * ★ Round 23, HSE: "on the loto permit, add a way to add multiple pieces of
 * equipment." The machines chosen are listed, each with a remove button, and
 * the same type-to-search picker as everywhere else (EquipmentSelect) adds the
 * next one.
 */
import { X } from 'lucide-react'
import EquipmentSelect, { useEquipmentName } from '@/components/EquipmentSelect'

export interface EquipmentPick { id: string; label: string }

function Chosen({ id, known, onRemove }: {
  id: string; known?: string; onRemove: () => void
}) {
  const looked = useEquipmentName(known ? null : id)
  const label = known ?? looked ?? '…'
  return (
    <li className="flex min-h-[36px] items-center justify-between gap-2 rounded-lg border border-neutral-200 bg-white px-3 py-1.5 text-sm text-neutral-800">
      <span className="min-w-0 break-words">{label}</span>
      <button type="button" aria-label={`Remove ${label}`} onClick={onRemove}
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-neutral-400 hover:bg-neutral-100 hover:text-neutral-700">
        <X className="h-4 w-4" aria-hidden />
      </button>
    </li>
  )
}

export default function EquipmentMultiSelect({
  value, onChange, locationId, known, id, label = 'Equipment', hint,
}: {
  value: string[]
  onChange: (ids: string[]) => void
  /** The area the record is filed against. Narrows the choices to it. */
  locationId?: string | null
  /** Labels the record already has, so a machine retired since keeps its name. */
  known?: EquipmentPick[]
  id?: string
  label?: string
  hint?: string
}) {
  const labels = new Map((known ?? []).map((k) => [k.id, k.label]))
  // Laid out as the ui Field, but not inside a <label>: a click anywhere in a
  // label presses its first control, which here is a Remove button.
  return (
    <div className="flex flex-col gap-1" role="group" aria-label={label}>
      <span className="text-xs font-medium text-neutral-700">{label}</span>
      {value.length > 0 && (
        <ul className="mb-1.5 flex flex-col gap-1">
          {value.map((eid) => (
            <Chosen key={eid} id={eid} known={labels.get(eid)}
                    onRemove={() => onChange(value.filter((x) => x !== eid))} />
          ))}
        </ul>
      )}
      <EquipmentSelect id={id} value={null} locationId={locationId}
                       ariaLabel={value.length ? 'Add another piece of equipment' : 'Equipment'}
                       onChange={(eid) => {
                         if (eid && !value.includes(eid)) onChange([...value, eid])
                       }} />
      {hint && <span className="text-xs text-neutral-500">{hint}</span>}
    </div>
  )
}

/** "EQ-12 — Capper, EQ-14 — Filler +2 more", for a line in a list or heading. */
export function equipmentSummary(items: EquipmentPick[] | undefined, shown = 2): string {
  const list = items ?? []
  if (!list.length) return ''
  const head = list.slice(0, shown).map((i) => i.label).join(', ')
  return list.length > shown ? `${head} +${list.length - shown} more` : head
}
