import type { ReactNode } from 'react'
import { ArrowDown, ArrowUp } from 'lucide-react'
import { ChipBar, type ChipItem } from '../primitives/ChipBar'
import type { FieldMeta } from '../resource/listMeta'
import { flipGroup, flipSort, moveGroup, removeFilterAt, removeGroup, removeSort, type Filter as SpecFilter, type QuerySpec } from '../resource/querySpec'
import { filterText } from './listView'
import { TourMark } from '../help'
import { QUERY_KINDS } from './queryKinds'

export interface QueryChipsProps {
  spec: QuerySpec
  onSpecChange: (spec: QuerySpec) => void
  fields: Map<string, FieldMeta>
  /** Filters the page sets itself (e.g. the Review list's status): shown, not removable. */
  locked?: string[]
  /** A label for a field /meta does not describe (falls back to the field name). */
  labelOf?: (field: string) => string
  /** While a column header is dragged (`dragging`), the whole bar is a drop target; `refuse` says why a column cannot
   *  be grouped now (null: it can); `onGroup` groups by it. Group chips move to another level, or onto "Drop here to
   *  remove". */
  groupDrop?: { dragging: string | null; refuse: (field: string) => string | null; onGroup: (field: string) => void }
  /** A Search chip's click: edit that field's search where the chip is (`at` names the chip). */
  onEdit?: (field: string, at: string) => void
  /** What wraps a Search chip (the field's popover, anchored at it). */
  editor?: (field: string, at: string, chip: ReactNode) => ReactNode
  /** The result count after the chips; undefined while loading (nothing shown, never a stale number). */
  count?: { total: number; noun?: [one: string, many: string] }
  /** What the quick search looks in, in words ("Name, Email or City"); none: "Any field". */
  searchIn?: string
}

const direction = (label: string, desc: boolean | undefined) => (
  <span className="inline-flex items-center gap-1">
    {label} {desc ? <ArrowDown aria-label="descending" className="h-3 w-3" /> : <ArrowUp aria-label="ascending" className="h-3 w-3" />}
  </span>
)

/** A filter in words; a long list of values shortened ("Status is Draft, Cancelled, +3"), the whole of it in the title. */
function filterWords(f: SpecFilter, field: FieldMeta): { text: string; title?: string } {
  const values = Array.isArray(f.value) ? (f.value as string[]) : null
  if (f.label || !values || values.length <= 2) return { text: f.label ?? filterText(f, field) }
  const whole = filterText(f, field)
  const head = filterText({ ...f, value: values.slice(0, 2) }, field)
  return { text: `${head}, +${values.length - 2}`, title: whole }
}

/** What shapes the list right now, in one flow: its searches, its grouping (in nesting order), its sort (in priority
 *  order), then how many rows it gives. Nothing active → nothing rendered. */
export function QueryChips({ spec, onSpecChange, fields, locked = [], labelOf, groupDrop, onEdit, editor, count, searchIn }: QueryChipsProps) {
  const label = (f: string) => fields.get(f)?.label ?? labelOf?.(f) ?? f
  const meta = (name: string): FieldMeta => fields.get(name) ?? { name, label: label(name), type: 'text', enum_values: [], filterable: true, sortable: false, groupable: false, operators: [] }
  const items: ChipItem[] = []
  const search = spec.search?.trim()
  if (search) {
    items.push({ id: 'quick', kind: 'filter', text: `${searchIn ?? 'Any field'} contains "${search}"`, removeLabel: 'Clear the quick search',
      onRemove: () => onSpecChange({ ...spec, page: 1, search: undefined }) })
  }
  ;(spec.filters ?? []).forEach((f, i) => {
    const words = filterWords(f, meta(f.field))
    const at = `chip:${i}`
    const isLocked = locked.includes(f.field)
    items.push({ id: at, kind: 'filter', text: words.text, title: words.title, locked: isLocked,
      onClick: !isLocked && onEdit ? () => onEdit(f.field, at) : undefined,
      onRemove: isLocked ? undefined : () => onSpecChange(removeFilterAt(spec, i)), removeLabel: `Remove ${words.text}`,
      wrap: !isLocked && editor ? (chip) => <span className="inline-flex">{editor(f.field, at, chip)}</span> : undefined })
  })
  for (const g of spec.group ?? []) {
    items.push({ id: g.field, kind: 'group', text: direction(label(g.field), g.desc), name: `${label(g.field)}, ${g.desc ? 'descending' : 'ascending'}`,
      onClick: () => onSpecChange(flipGroup(spec, g.field)), onRemove: () => onSpecChange(removeGroup(spec, g.field)),
      removeLabel: `Remove grouping by ${label(g.field)}` })
  }
  for (const s of spec.sort ?? []) {
    items.push({ id: s.field, kind: 'sort', text: direction(label(s.field), s.desc), name: `${label(s.field)}, ${s.desc ? 'descending' : 'ascending'}`,
      onClick: () => onSpecChange(flipSort(spec, s.field)), onRemove: () => onSpecChange(removeSort(spec, s.field)),
      removeLabel: `Remove sort by ${label(s.field)}` })
  }
  const dragging = groupDrop?.dragging ?? null
  const refusal = dragging ? groupDrop!.refuse(dragging) : null
  const [one, many] = count?.noun ?? ['result', 'results']
  const bar = (
    <ChipBar kinds={QUERY_KINDS} items={items} aria-label="Active search, grouping and sort"
      reorder={groupDrop ? { kind: 'group', onMove: (id, to) => onSpecChange(moveGroup(spec, id, to)),
        onRemove: (id) => onSpecChange(removeGroup(spec, id)) } : undefined}
      drop={groupDrop ? { active: !!dragging, refused: !!refusal, hint: refusal ?? `Drop here to group by ${label(dragging ?? '')}`,
        onDrop: () => { if (dragging) groupDrop.onGroup(dragging) } } : undefined}
      trailing={count && items.length > 0 ? `${count.total} ${count.total === 1 ? one : many}` : undefined} />
  )
  // The help's anchor is the bar's box (no chips: only the drop target, laid over the toolbar — no anchor).
  return items.length > 0 ? <TourMark as="div" help="list.chips" slot="list.chips">{bar}</TourMark> : bar
}
