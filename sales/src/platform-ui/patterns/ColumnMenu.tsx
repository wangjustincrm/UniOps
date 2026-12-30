import { useRef } from 'react'
import { ArrowDown, ArrowUp, ChevronDown, CircleHelp, EyeOff, ListTree, Lock, LockOpen, MoveHorizontal, RotateCcw, Search } from 'lucide-react'
import { DropdownMenu, type MenuItem } from '../primitives/DropdownMenu'
import { TourMark } from '../help'
import type { FieldMeta } from '../resource/listMeta'

export interface ColumnMenuProps {
  field: FieldMeta
  onSearch: () => void
  onSort: (desc: boolean) => void
  /** Absent when grouping is not offered; `canGroup` false when the 3 levels are used. */
  onGroup?: (desc: boolean) => void
  canGroup?: boolean
  onHide: () => void
  /** Locked columns (they stay in place while the table scrolls sideways): whether this one is locked, whether
   *  one more may be (the cap), the cap, and the toggle. Absent: no locking from this menu. */
  lock?: { locked: boolean; full: boolean; max: number; onToggle: () => void }
  /** Its width: Fit width (back to fitting its content, when one was set) and Reset all widths (when any was set). */
  width?: { set: boolean; any: boolean; onFit: () => void; onResetAll: () => void }
  /** The column has a ? beside it (in its header's strip): "What this column means" opens it. */
  hasHelp?: boolean
}

/** The chevron on a column header: search on it, sort by it, hide it. What a
 *  field cannot do (the server's /meta says so) is left out of the menu. */
export function ColumnMenu({ field, onSearch, onSort, onGroup, canGroup = true, onHide, lock, width, hasHelp }: ColumnMenuProps) {
  const trigger = useRef<HTMLButtonElement>(null)
  // The ? sits in the same strip as this menu: opened once the menu has closed (its focus handed back).
  const openHelp = () => window.setTimeout(() => trigger.current?.closest('[data-column-strip]')?.querySelector<HTMLElement>('[data-help]')?.click())
  const items: MenuItem[] = [
    ...(field.filterable ? [{ label: 'Search', icon: <Search className="h-3.5 w-3.5" />, onSelect: onSearch, opensDialog: true }] : []),
    ...(field.sortable ? [
      { label: 'Sort ascending', icon: <ArrowUp className="h-3.5 w-3.5" />, onSelect: () => onSort(false), separated: field.filterable },
      { label: 'Sort descending', icon: <ArrowDown className="h-3.5 w-3.5" />, onSelect: () => onSort(true) },
    ] : []),
    ...(field.groupable && onGroup ? [
      { label: 'Group ascending', icon: <ListTree className="h-3.5 w-3.5" />, onSelect: () => onGroup(false), separated: true, disabled: !canGroup },
      { label: 'Group descending', icon: <ListTree className="h-3.5 w-3.5" />, onSelect: () => onGroup(true), disabled: !canGroup },
    ] : []),
    ...(lock ? [lock.locked
      ? { label: 'Unlock column', icon: <LockOpen className="h-3.5 w-3.5" />, onSelect: lock.onToggle, separated: true }
      : { label: 'Lock column', icon: <Lock className="h-3.5 w-3.5" />, onSelect: lock.onToggle, separated: true,
          disabled: lock.full, disabledReason: `At most ${lock.max} locked columns: unlock one first` }] : []),
    ...(width ? [
      { label: 'Fit width', icon: <MoveHorizontal className="h-3.5 w-3.5" />, onSelect: width.onFit, separated: true, disabled: !width.set,
        disabledReason: 'It fits its content already (drag its right edge to set a width)' },
      ...(width.any ? [{ label: 'Reset all widths', icon: <RotateCcw className="h-3.5 w-3.5" />, onSelect: width.onResetAll }] : []),
    ] : []),
    ...(hasHelp ? [{ label: 'What this column means', icon: <CircleHelp className="h-3.5 w-3.5" />, onSelect: openHelp, separated: true }] : []),
    { label: 'Hide column', icon: <EyeOff className="h-3.5 w-3.5" />, onSelect: onHide, separated: true },
  ]
  return (
    <TourMark help="list.sortGroup" slot="list.sortGroup" className="inline-flex">
    <DropdownMenu
      label={`${field.label} column`}
      items={items}
      trigger={
        <button ref={trigger} type="button" aria-label={`${field.label} column menu`} className="inline-flex h-6 w-6 items-center justify-center rounded-full text-neutral-500 hover:bg-neutral-200 hover:text-neutral-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-600">
          <ChevronDown className="h-3 w-3" />
        </button>
      }
    />
    </TourMark>
  )
}
