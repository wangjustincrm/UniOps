import { ChevronRight } from 'lucide-react'
import { useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from 'react'
import { cn } from '../lib/cn'
import {
  groupIds, move, rectangle, sameCell, visibleRows,
  type MatrixCell, type MatrixColumn, type MatrixRow, type MoveKey, type Position, type VisibleRow,
} from './matrixModel'
import { useMediaQuery } from './useResponsive'

export { rollUp, type MatrixCell, type MatrixColumn, type MatrixRow } from './matrixModel'

export interface MatrixCellContext {
  row: MatrixRow
  column: MatrixColumn
  depth: number
  /** A group row (its cells roll its children up). */
  group: boolean
  focused: boolean
  selected: boolean
  /** The narrow layout (cards): say it short. */
  compact: boolean
}

export interface MatrixGridProps {
  /** The grid's accessible name. */
  ariaLabel: string
  rows: MatrixRow[]
  columns: MatrixColumn[]
  /** The row headers' column header (e.g. "Entity"). */
  rowHeader: string
  renderCell: (ctx: MatrixCellContext) => ReactNode
  /** Everything a cell says, in words: its accessible name (the cell's look is not read). */
  cellLabel: (row: MatrixRow, column: MatrixColumn) => string
  /** A tint per cell (changed, differs, refused…): classes. Colour is never the only signal — say it in `cellLabel`. */
  cellClassName?: (row: MatrixRow, column: MatrixColumn) => string | undefined
  /** Space on a cell (e.g. tick or untick). */
  onToggle?: (cell: MatrixCell) => void
  /** Enter on a cell (e.g. open its detail). */
  onOpen?: (cell: MatrixCell) => void
  /** The selected cells (Shift + click or arrows: a rectangle; Ctrl / ⌘ + click: one more). Absent: no selection. */
  selection?: MatrixCell[]
  onSelectionChange?: (cells: MatrixCell[]) => void
  /** The expanded group rows. Absent: every group starts expanded and the grid keeps its own state. */
  expanded?: ReadonlySet<string>
  onExpandedChange?: (next: Set<string>) => void
  /** 'auto' (default): cards below 900 px. */
  layout?: 'table' | 'cards' | 'auto'
  className?: string
}

const NAV = new Set(['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End', 'PageUp', 'PageDown'])

/** A tree of rows × fixed columns of cells, as an ARIA grid (≈ a permission matrix, a feature × plan table): one tab
 *  stop; arrows, Home / End and PageUp / PageDown move; ← / → on a group row's header collapse and expand it; Space and
 *  Enter are the caller's (`onToggle`, `onOpen`); Shift + arrows or Shift + click select a rectangle. It knows nothing
 *  of what a cell means: the caller draws each cell (`renderCell`) and names it (`cellLabel`). Narrow, it is a list of
 *  cards, one per row, its cells one under the other. */
export function MatrixGrid(props: MatrixGridProps) {
  const { rows, layout = 'auto', expanded: given, onExpandedChange } = props
  const narrow = useMediaQuery('(max-width: 899px)')
  const [own, setOwn] = useState<Set<string>>(() => new Set(groupIds(rows)))
  const expanded = given ?? own
  const setExpanded = (next: Set<string>) => { if (!given) setOwn(next); onExpandedChange?.(next) }
  const toggleGroup = (id: string, open?: boolean) => {
    const next = new Set(expanded)
    if (open ?? !next.has(id)) next.add(id)
    else next.delete(id)
    setExpanded(next)
  }
  const cards = layout === 'cards' || (layout === 'auto' && narrow)
  return cards
    ? <Cards {...props} expanded={expanded} toggleGroup={toggleGroup} />
    : <Grid {...props} expanded={expanded} toggleGroup={toggleGroup} />
}

type Inner = MatrixGridProps & { expanded: ReadonlySet<string>; toggleGroup: (id: string, open?: boolean) => void }

function Grid({ ariaLabel, rows, columns, rowHeader, renderCell, cellLabel, cellClassName, onToggle, onOpen, selection,
  onSelectionChange, expanded, toggleGroup, className }: Inner) {
  const visible = visibleRows(rows, expanded)
  const [focus, setFocus] = useState<{ row: string; col: string | null }>({ row: visible[0]?.row.id ?? '', col: null })
  const anchor = useRef<Position | null>(null)
  const cells = useRef(new Map<string, HTMLElement>())
  const keyOf = (row: string, col: string | null) => `${row}\u0000${col ?? ''}`
  const posOf = (row: string, col: string | null): Position => {
    const r = Math.max(0, visible.findIndex((v) => v.row.id === row))
    return { r, c: col === null ? 0 : columns.findIndex((c) => c.id === col) + 1 }
  }
  const at = posOf(focus.row, focus.col)
  const idOf = (p: Position) => ({ row: visible[p.r].row.id, col: p.c === 0 ? null : columns[p.c - 1].id })
  const goTo = (p: Position) => {
    const next = idOf(p)
    setFocus(next)
    cells.current.get(keyOf(next.row, next.col))?.focus()
  }
  const selected = (row: string, col: string) => !!selection?.some((s) => sameCell(s, { row, col }))

  const onKeyDown = (e: KeyboardEvent<HTMLTableElement>) => {
    if (!visible.length || e.target !== cells.current.get(keyOf(focus.row, focus.col))) return
    const v = visible[at.r]
    const group = !!v.row.children?.length
    if (at.c === 0 && group && (e.key === 'ArrowRight' || e.key === 'ArrowLeft')) {
      const open = expanded.has(v.row.id)
      if (e.key === 'ArrowRight' && !open) { e.preventDefault(); toggleGroup(v.row.id, true); return }
      if (e.key === 'ArrowLeft' && open) { e.preventDefault(); toggleGroup(v.row.id, false); return }
    }
    if (at.c === 0 && e.key === 'ArrowLeft' && v.parent) {
      e.preventDefault()
      goTo(posOf(v.parent, null))
      return
    }
    if (NAV.has(e.key)) {
      e.preventDefault()
      const next = move(at, e.key as MoveKey, visible, columns.length)
      if (e.shiftKey && onSelectionChange && e.key.startsWith('Arrow')) {
        anchor.current ??= at
        onSelectionChange(rectangle(anchor.current, next, visible, columns))
      } else if (!e.shiftKey) {
        anchor.current = null
      }
      goTo(next)
      return
    }
    const cell = focus.col === null ? null : { row: focus.row, col: focus.col }
    if (e.key === ' ' && cell && !v.row.line) { e.preventDefault(); onToggle?.(cell) }
    else if (e.key === ' ' && at.c === 0 && group) { e.preventDefault(); toggleGroup(v.row.id) }
    else if (e.key === 'Enter' && cell && !v.row.line) { e.preventDefault(); onOpen?.(cell) }
    else if (e.key === 'Escape' && selection?.length) { e.preventDefault(); anchor.current = null; onSelectionChange?.([]) }
  }

  const onCellMouseDown = (e: MouseEvent, row: string, col: string | null) => {
    const p = posOf(row, col)
    setFocus({ row, col })
    if (!onSelectionChange || col === null) return
    if (e.shiftKey) {
      e.preventDefault()  // no text selection
      onSelectionChange(rectangle(anchor.current ?? p, p, visible, columns))
    } else if (e.ctrlKey || e.metaKey) {
      const cell = { row, col }
      onSelectionChange(selected(row, col) ? (selection ?? []).filter((s) => !sameCell(s, cell)) : [...(selection ?? []), cell])
      anchor.current = p
    } else {
      anchor.current = p
      if (selection?.length) onSelectionChange([])
    }
  }

  const ref = (row: string, col: string | null) => (el: HTMLElement | null) => {
    if (el) cells.current.set(keyOf(row, col), el)
    else cells.current.delete(keyOf(row, col))
  }
  const tab = (row: string, col: string | null) => (focus.row === row && focus.col === col)
    || (!visible.some((v) => v.row.id === focus.row) && visible[0]?.row.id === row && col === null) ? 0 : -1

  return (
    <div className={cn('overflow-x-auto', className)}>
      <table role="grid" aria-label={ariaLabel} aria-multiselectable={onSelectionChange ? true : undefined}
        className="w-full border-collapse text-sm" onKeyDown={onKeyDown}>
        <thead>
          <tr role="row" className="border-b border-neutral-200 text-left text-neutral-600">
            {/* the label column keeps a readable width when a side panel narrows the grid; the grid scrolls instead (UX round 3 L5) */}
            <th role="columnheader" scope="col" className="min-w-[12rem] py-2 pr-3 font-medium">{rowHeader}</th>
            {columns.map((c) => <th key={c.id} role="columnheader" scope="col" className="px-2 py-2 font-medium">{c.header ?? c.label}</th>)}
          </tr>
        </thead>
        <tbody>
          {visible.map((v) => (
            <Row key={v.row.id} v={v} columns={columns} expanded={expanded} toggleGroup={toggleGroup} renderCell={renderCell}
              cellLabel={cellLabel} cellClassName={cellClassName} focus={focus} selected={selected} tab={tab} refOf={ref}
              onMouseDown={onCellMouseDown} onFocus={(row, col) => setFocus({ row, col })} />
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Row({ v, columns, expanded, toggleGroup, renderCell, cellLabel, cellClassName, focus, selected, tab, refOf, onMouseDown, onFocus }: {
  v: VisibleRow; columns: MatrixColumn[]; expanded: ReadonlySet<string>; toggleGroup: (id: string) => void
  renderCell: MatrixGridProps['renderCell']; cellLabel: MatrixGridProps['cellLabel']; cellClassName: MatrixGridProps['cellClassName']
  focus: { row: string; col: string | null }; selected: (row: string, col: string) => boolean
  tab: (row: string, col: string | null) => number; refOf: (row: string, col: string | null) => (el: HTMLElement | null) => void
  onMouseDown: (e: MouseEvent, row: string, col: string | null) => void
  /** A cell took the focus (Tab back into the grid, a click, a test): it becomes the one tab stop. */
  onFocus: (row: string, col: string | null) => void
}) {
  const { row, depth } = v
  const group = !!row.children?.length
  const open = expanded.has(row.id)
  const ring = 'focus:outline-none focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary-600'
  return (
    <tr role="row" aria-level={depth + 1} aria-expanded={group ? open : undefined}
      className={cn('border-b border-neutral-100 align-top', group && 'bg-neutral-50')}>
      <th role="rowheader" scope="row" tabIndex={tab(row.id, null)} ref={refOf(row.id, null)}
        colSpan={row.line ? columns.length + 1 : undefined}
        onMouseDown={(e) => onMouseDown(e, row.id, null)} onFocus={(e) => { if (e.target === e.currentTarget) onFocus(row.id, null) }}
        className={cn('py-2 pr-3 text-left font-medium', !row.line && 'min-w-[12rem]', ring, row.line && 'font-normal text-neutral-500')}
        style={{ paddingLeft: `${depth * 1.25}rem` }}>
        <span className="inline-flex items-start gap-1">
          {group && (
            <button type="button" tabIndex={-1} aria-hidden onClick={() => toggleGroup(row.id)}
              className="mt-0.5 rounded text-neutral-500 hover:text-neutral-900">
              <ChevronRight className={cn('h-4 w-4 transition-transform', open && 'rotate-90')} />
            </button>
          )}
          <span className="flex flex-col">
            <span>{row.content ?? row.label}</span>
            {row.note && <span className="text-xs font-normal text-neutral-500">{row.note}</span>}
          </span>
        </span>
      </th>
      {!row.line && columns.map((c) => {
        const sel = selected(row.id, c.id)
        return (
          <td key={c.id} role="gridcell" tabIndex={tab(row.id, c.id)} ref={refOf(row.id, c.id)} aria-label={cellLabel(row, c)}
            aria-selected={sel || undefined} onMouseDown={(e) => onMouseDown(e, row.id, c.id)}
            onFocus={(e) => { if (e.target === e.currentTarget) onFocus(row.id, c.id) }}
            className={cn('px-2 py-1.5', ring, sel && 'bg-primary-50 ring-1 ring-inset ring-primary-300', cellClassName?.(row, c))}>
            {renderCell({ row, column: c, depth, group, focused: focus.row === row.id && focus.col === c.id, selected: sel, compact: false })}
          </td>
        )
      })}
    </tr>
  )
}

/** The narrow layout: a card per row, its cells one under the other (labelled by their column), groups as sections that
 *  open and close. The tab order is the page's own. */
function Cards({ ariaLabel, rows, columns, renderCell, cellLabel, cellClassName, expanded, toggleGroup, className }: Inner) {
  const card = (row: MatrixRow, depth: number): ReactNode => {
    const group = !!row.children?.length
    const open = expanded.has(row.id)
    return (
      <li key={row.id} className={cn('rounded-lg border border-neutral-200 bg-white p-3', group && 'bg-neutral-50')}>
        <span className="flex items-start gap-1">
          {group && (
            <button type="button" aria-expanded={open} aria-label={`${row.label}: ${open ? 'collapse' : 'expand'}`}
              onClick={() => toggleGroup(row.id)} className="mt-0.5 rounded text-neutral-500 hover:text-neutral-900">
              <ChevronRight className={cn('h-4 w-4 transition-transform', open && 'rotate-90')} />
            </button>
          )}
          <span className="flex flex-col text-sm font-medium">
            <span>{row.content ?? row.label}</span>
            {row.note && <span className="text-xs font-normal text-neutral-500">{row.note}</span>}
          </span>
        </span>
        {!row.line && (
          <dl className="mt-2 grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-1 text-sm">
            {columns.map((c) => (
              <div key={c.id} className="contents">
                <dt className="text-neutral-600">{c.label}</dt>
                <dd aria-label={cellLabel(row, c)} className={cn('min-w-0', cellClassName?.(row, c))}>
                  {renderCell({ row, column: c, depth, group, focused: false, selected: false, compact: true })}
                </dd>
              </div>
            ))}
          </dl>
        )}
        {group && open && <ul className="mt-2 flex flex-col gap-2">{row.children!.map((r) => card(r, depth + 1))}</ul>}
      </li>
    )
  }
  return <ul aria-label={ariaLabel} className={cn('flex flex-col gap-2', className)}>{rows.map((r) => card(r, 0))}</ul>
}
