import { useState, type DragEvent, type KeyboardEvent, type ReactNode } from 'react'
import { cn } from '../lib/cn'
import { Chip } from './Chip'
import { CHIP_DRAG, carriesChip, useDropHover } from './chipBarDrag'

export interface ChipKind {
  icon: ReactNode
  /** Classes for its chips' colours (a light tone). */
  tone: string
  /** Where its chips stand in the flow (lower first). */
  order: number
  /** Its name for the icon's accessible name ("Sort": "Sort: Received, descending"). */
  label: string
  /** Shown between two of its chips ("›": the nesting of groups). */
  joiner?: string
}

export interface ChipItem {
  id: string
  kind: string
  text: ReactNode
  /** Its text in words, when `text` is not one string (the icon's name says it). */
  name?: string
  title?: string
  /** Shown, never removed. */
  locked?: boolean
  onClick?: () => void
  onRemove?: () => void
  removeLabel?: string
  /** What wraps the chip (e.g. its editor's popover, anchored at it). */
  wrap?: (chip: ReactNode) => ReactNode
}

export interface ChipBarProps {
  kinds: Record<string, ChipKind>
  items: ChipItem[]
  /** One kind's chips may be dragged to another place among them, or onto "Drop here to remove". */
  reorder?: { kind: string; onMove: (id: string, toIndex: number) => void; onRemove: (id: string) => void }
  /** While something else is dragged (a column header), the whole bar is a drop target; `refused`: it says why not. */
  drop?: { active: boolean; refused: boolean; hint: string; onDrop: () => void }
  trailing?: ReactNode
  'aria-label': string
}

/** What shapes a list, in one wrapping flow: each chip with its kind's mark and tone, ordered by kind. Nothing to show
 *  (and no drop on): nothing rendered. Knows nothing of what the chips mean. */
export function ChipBar({ kinds, items, reorder, drop, trailing, ...rest }: ChipBarProps) {
  const hover = useDropHover()
  const [moving, setMoving] = useState<string | null>(null)
  const active = !!drop?.active
  if (items.length === 0 && !active) return null
  const sorted = [...items].sort((a, b) => (kinds[a.kind]?.order ?? 0) - (kinds[b.kind]?.order ?? 0))
  const ofKind = (kind: string) => sorted.filter((i) => i.kind === kind)
  const takes = (types: readonly string[]) => (reorder && carriesChip(types)) || (active && !drop!.refused)

  const chip = (item: ChipItem) => {
    const kind = kinds[item.kind]
    const removable = !item.locked && !!item.onRemove
    const said = `${kind?.label ?? item.kind}: ${item.name ?? (typeof item.text === 'string' ? item.text : '')}`
    const node = (
      <Chip className="chip-bar-chip" tone={kind?.tone} onClick={item.onClick}
        icon={kind ? <span role="img" aria-label={said} className="inline-flex flex-none">{kind.icon}</span> : undefined}
        onRemove={removable ? item.onRemove : undefined} removeLabel={item.removeLabel}>
        <span title={item.title}>{item.text}</span>
      </Chip>
    )
    return item.wrap ? item.wrap(node) : node
  }
  // Delete / Backspace on a chip's own button (never in its editor, never on a locked one).
  const onKey = (item: ChipItem) => (e: KeyboardEvent) => {
    if (e.key !== 'Delete' && e.key !== 'Backspace') return
    const t = e.target as HTMLElement
    if (t.tagName !== 'BUTTON' || !t.parentElement?.classList.contains('chip-bar-chip')) return
    if (item.locked || !item.onRemove) return
    e.preventDefault()
    item.onRemove()
  }
  const draggable = (item: ChipItem) => reorder && item.kind === reorder.kind && !item.locked

  const flow = sorted.map((item, i) => {
    const kind = kinds[item.kind]
    const joined = kind?.joiner && i > 0 && sorted[i - 1].kind === item.kind
    const index = ofKind(item.kind).indexOf(item)
    return (
      <span key={`${item.kind}:${item.id}`} className="inline-flex items-center gap-1.5">
        {joined && <span aria-hidden className="text-neutral-400">{kind!.joiner}</span>}
        <span
          className={cn('inline-flex', moving === item.id && item.kind === reorder?.kind && 'opacity-40', draggable(item) && 'cursor-grab active:cursor-grabbing')}
          onKeyDown={onKey(item)}
          {...(draggable(item) ? {
            draggable: true,
            'data-group-chip': item.id,
            onDragStart: (e: DragEvent) => { e.dataTransfer.setData(CHIP_DRAG, item.id); e.dataTransfer.effectAllowed = 'move'; setMoving(item.id) },
            onDragEnd: () => { setMoving(null); hover.reset() },  // no drop (Esc, a slip): nothing changes
            onDragOver: (e: DragEvent) => { if (carriesChip(e.dataTransfer.types)) e.preventDefault() },
            onDrop: (e: DragEvent) => {
              const id = e.dataTransfer.getData(CHIP_DRAG)
              if (!id) return  // something else: the bar takes it
              e.preventDefault(); e.stopPropagation(); hover.reset()
              if (id !== item.id) reorder!.onMove(id, index)
            },
          } : {})}
        >
          {chip(item)}
        </span>
      </span>
    )
  })

  const bar = (
    <div
      role="group"
      aria-label={rest['aria-label']}
      data-group-drop={active ? (drop!.refused ? 'refused' : 'open') : undefined}
      className={cn('relative flex flex-wrap items-center gap-1.5 rounded border border-transparent px-1.5 py-1 text-xs',
        items.length === 0 && 'absolute inset-x-0 bottom-0 z-20 bg-white shadow-md',
        active && 'border-dashed',
        active && !drop!.refused && (hover.over ? 'border-primary-600 bg-primary-50' : 'border-primary-300'),
        active && drop!.refused && 'border-neutral-300 bg-neutral-50')}
      {...(reorder || drop ? hover.bind : {})}
      onDragOver={(e: DragEvent) => {
        if (takes(e.dataTransfer.types)) { e.preventDefault(); e.dataTransfer.dropEffect = 'move' } else e.dataTransfer.dropEffect = 'none'
      }}
      onDrop={(e: DragEvent) => {
        e.preventDefault(); hover.reset()
        const id = e.dataTransfer.getData(CHIP_DRAG)
        if (id && reorder) reorder.onMove(id, ofKind(reorder.kind).length)  // on the bar itself: the last of its kind
        else if (active && !drop!.refused) drop!.onDrop()
      }}
    >
      {flow}
      {moving && reorder && (
        <span data-group-remove className="rounded border border-dashed border-danger-200 px-2 py-0.5 text-xs text-danger-700"
          onDragOver={(e) => { if (carriesChip(e.dataTransfer.types)) { e.preventDefault(); e.dataTransfer.dropEffect = 'move' } }}
          onDrop={(e) => {
            const id = e.dataTransfer.getData(CHIP_DRAG)
            if (!id) return
            e.preventDefault(); e.stopPropagation(); hover.reset(); setMoving(null)
            reorder.onRemove(id)
          }}>
          Drop here to remove
        </span>
      )}
      {active && <span role="status" className={cn('text-xs', drop!.refused ? 'text-neutral-500' : 'text-primary-700')}>{drop!.hint}</span>}
      {trailing && <span className="ml-auto text-neutral-500">{trailing}</span>}
    </div>
  )
  // Nothing to show but a drop on: the bar is laid over what is above it (a zero-height anchor), so nothing moves.
  return items.length === 0 ? <div className="relative -mb-3 h-0 text-xs">{bar}</div> : bar
}
