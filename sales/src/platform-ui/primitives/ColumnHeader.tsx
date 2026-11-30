import { useEffect, useLayoutEffect, useRef, useState, type FocusEvent, type KeyboardEvent, type PointerEvent as ReactPointerEvent, type ReactNode, type ThHTMLAttributes } from 'react'
import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react'
import { HelpTip, type HelpId } from '../help'
import { cn } from '../lib/cn'
import { MAX_WIDTH, MIN_WIDTH, clampWidth } from '../lib/columnWidth'

// A column's header (the user, 2026-11-30, mockup v7; placement revised the same day): the header cell holds only the
// column's name (cut with "…", never wrapped; a cut name shows its whole text as a tooltip) and what is on — its sort
// arrow and its marks, in teal — and nothing ever covers them. Its tools float in a small strip at the column's end:
// from just past its right edge, over the start of the next column's header (inside its own right end when there is
// no room on the right: the last column). No column changes width. One sort button (none → ascending → descending →
// none), the list's tools (search, the ▾ menu), its ?. The strip opens
// on pointing or on a keyboard focus, never stays after a click, and closes a moment after the pointer leaves; a tap
// on the name opens it on a touch screen. The header's right edge is its divider and, where widths can change, the
// handle that resizes the column.

/** How long the strip stays after the pointer leaves the header and the strip (so the pointer can reach it). */
export const CLOSE_DELAY = 300

// The last input: a strip opens on a keyboard focus, not on the focus a click leaves behind.
let lastInput: 'keyboard' | 'pointer' = 'pointer'
if (typeof document !== 'undefined') {
  document.addEventListener('keydown', (e) => { if (!e.metaKey && !e.ctrlKey) lastInput = 'keyboard' }, true)
  document.addEventListener('pointerdown', () => { lastInput = 'pointer' }, true)
}

export type SortDir = false | 'asc' | 'desc'

export interface ColumnHeaderProps {
  id: string
  /** The header as the column renders it. */
  name: ReactNode
  /** Its text, for the controls' names ("Sort Status ascending"). */
  label: string
  /** What is on besides the sort (e.g. its search): always shown after the name. */
  marks?: ReactNode
  sort?: { dir: SortDir; priority: number; onCycle: () => void }
  /** The list's tools for this column (its search, its ▾ menu): in the strip. */
  tools?: ReactNode
  help?: HelpId
  /** The drag grip (moving the column): shown with the strip. */
  grip?: ReactNode
  /** The width a person set (content px); absent: the column fits its content. */
  width?: number
  /** Resizing: a width while dragging (null: none), and the one to keep (null: fit its content). Absent: no resizing. */
  resize?: { draft: (px: number | null) => void; commit: (px: number | null) => void }
  /** The header cell's own attributes (the table's: its place, frozen or not, dragging a column onto it). */
  cell?: ThHTMLAttributes<HTMLTableCellElement> & Record<`data-${string}`, string | boolean | undefined>
}

const sortName = (label: string, dir: SortDir) =>
  dir === 'asc' ? `Sort ${label} descending` : dir === 'desc' ? `Clear the sort on ${label}` : `Sort ${label} ascending`

export function ColumnHeader({ id, name, label, marks, sort, tools, help, grip, width, resize, cell }: ColumnHeaderProps) {
  const cellRef = useRef<HTMLTableCellElement>(null)
  const nameRef = useRef<HTMLButtonElement>(null)
  const strip = useRef<HTMLSpanElement>(null)
  const handle = useRef<HTMLSpanElement>(null)
  const hasStrip = !!(sort || tools || help)
  const [open, setOpen] = useState(false)
  const [flip, setFlip] = useState(false)
  const [dragging, setDragging] = useState<number | null>(null)  // resizing: the table's height (the guide line's)
  const timer = useRef<number | undefined>(undefined)
  const pointerIn = useRef(false)
  const quietFocus = useRef(false)  // the next focus is ours (Esc put it back on the name): it opens nothing
  const touch = useRef(false)
  const [touchOpen, setTouchOpen] = useState(false)  // a tap opened it: a tap elsewhere closes it
  const th = () => cellRef.current

  // The column's content width as laid out (its cells' padding left out).
  const contentWidth = () => {
    const cell = th()
    if (!cell) return width ?? MIN_WIDTH
    const cs = getComputedStyle(cell)
    return cell.getBoundingClientRect().width - (parseFloat(cs.paddingLeft) || 0) - (parseFloat(cs.paddingRight) || 0)
  }

  // The strip's tools are reached with ← → from the name (one Tab stop per header), not with Tab. The edge says its
  // width (a focusable separator has a value): the one set, or as laid out. A cut name has its whole text as a tooltip.
  useLayoutEffect(() => {
    strip.current?.querySelectorAll<HTMLElement>('button, a[href], input, [tabindex]').forEach((el) => { el.tabIndex = -1 })
    handle.current?.setAttribute('aria-valuenow', String(Math.round(width ?? contentWidth())))
    const n = th()?.querySelector<HTMLElement>('[data-column-label]')
    if (n) { if (n.scrollWidth > n.clientWidth + 1) n.title = label; else n.removeAttribute('title') }
  })

  // Past the column's right edge, over the next header; inside its own right end when that would pass the table's
  // right side (measured as it opens: the strip is laid out, hidden, all the time).
  const show = () => {
    const cell = th()
    const w = strip.current?.getBoundingClientRect().width ?? 0
    const box = cell?.closest('table')?.parentElement?.getBoundingClientRect()
    if (cell && box && w > 0) setFlip(cell.getBoundingClientRect().right + GAP + w > box.right - 2)
    setOpen(true)
  }

  // Its menu or search is open (a popover of the strip): the strip stays.
  const busy = () => !!strip.current?.querySelector('[aria-expanded="true"], [data-state="open"]')
  const keyInside = () => lastInput === 'keyboard' && !!th()?.contains(document.activeElement)
  const stop = () => window.clearTimeout(timer.current)
  const closeSoon = () => {
    stop()
    let wasBusy = false
    const tick = () => {
      if (pointerIn.current) return
      // Its menu or search open: wait; once it closes, one more moment for it to hand the focus back here.
      if (busy()) { wasBusy = true; timer.current = window.setTimeout(tick, CLOSE_DELAY); return }
      if (wasBusy) { wasBusy = false; timer.current = window.setTimeout(tick, CLOSE_DELAY); return }
      if (keyInside()) { timer.current = window.setTimeout(tick, CLOSE_DELAY); return }
      setOpen(false)
    }
    timer.current = window.setTimeout(tick, CLOSE_DELAY)
  }
  useEffect(() => () => window.clearTimeout(timer.current), [])
  useEffect(() => {
    if (!touchOpen) return
    const away = (e: PointerEvent) => {
      if (th()?.contains(e.target as Node) || busy()) return
      setTouchOpen(false)
      setOpen(false)
    }
    document.addEventListener('pointerdown', away)
    return () => document.removeEventListener('pointerdown', away)
  }, [touchOpen])
  // The table's delegated events, not one listener per header (a list has many, kept in every open tab).
  const live = hasStrip ? {
    onPointerEnter: (e: ReactPointerEvent<HTMLTableCellElement>) => { if (e.pointerType === 'touch') return; pointerIn.current = true; stop(); show() },
    onPointerLeave: (e: ReactPointerEvent<HTMLTableCellElement>) => { if (e.pointerType === 'touch') return; pointerIn.current = false; closeSoon() },
    onFocus: () => {
      if (quietFocus.current) { quietFocus.current = false; return }
      if (lastInput === 'keyboard') { stop(); show() }
    },
    onBlur: (e: FocusEvent<HTMLTableCellElement>) => { if (!th()?.contains(e.relatedTarget as Node | null)) closeSoon() },
  } : {}

  // ← → move along the name, the strip's tools and the resize edge; Esc closes the strip, the focus back on the name.
  const onKeyDown = (e: KeyboardEvent<HTMLElement>) => {
    const t = e.target as HTMLElement
    if (t === handle.current) return  // the edge's own keys (below)
    if (e.key === 'Escape' && open) {
      e.preventDefault()
      setOpen(false)
      if (document.activeElement !== nameRef.current) { quietFocus.current = true; nameRef.current?.focus() }
      return
    }
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return
    const items = [nameRef.current, ...(strip.current?.querySelectorAll<HTMLElement>('button, [tabindex="-1"]') ?? []), handle.current]
      .filter((el): el is HTMLElement => !!el && !(el as HTMLButtonElement).disabled)
    const at = items.indexOf(t)
    if (at < 0) return
    e.preventDefault()
    if (!open) show()
    items[Math.max(0, Math.min(items.length - 1, at + (e.key === 'ArrowRight' ? 1 : -1)))]?.focus()
  }

  const startResize = (e: ReactPointerEvent<HTMLSpanElement>) => {
    if (!resize || e.button !== 0) return
    e.preventDefault()
    e.stopPropagation()
    const x0 = e.clientX
    const w0 = contentWidth()
    setDragging(th()?.closest('table')?.getBoundingClientRect().height ?? 0)
    const move = (ev: PointerEvent) => resize.draft(clampWidth(w0 + ev.clientX - x0))
    const up = (ev: PointerEvent) => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      setDragging(null)
      resize.draft(null)
      resize.commit(clampWidth(w0 + ev.clientX - x0))
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }
  const resizeKeys = (e: KeyboardEvent<HTMLSpanElement>) => {
    if (!resize) return
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault()
      const step = (e.shiftKey ? 50 : 10) * (e.key === 'ArrowRight' ? 1 : -1)
      resize.commit(clampWidth((width ?? contentWidth()) + step))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      resize.commit(null)  // fit its content
    } else if (e.key === 'Escape') {
      e.preventDefault()
      quietFocus.current = true
      nameRef.current?.focus()
      setOpen(false)
    }
  }

  const dir = sort?.dir ?? false
  const onName = () => {
    if (touch.current) { if (open) { setOpen(false); setTouchOpen(false) } else { show(); setTouchOpen(true) } return }  // a tap opens the strip, never a sort by accident
    if (sort) sort.onCycle()
    else show()
  }
  return (
    // Open: the cell above its neighbours (the strip passes over them), a frozen one too.
    <th {...cell} className={cn(cell?.className, open && 'z-[4]')} ref={cellRef} {...live} onKeyDown={onKeyDown}>
      {/* The column's least width (or the one a person set): the name never widens it, it is cut instead. */}
      <span aria-hidden data-column-width={width ?? undefined} className="block h-0" style={{ width: width ?? MIN_WIDTH }} />
      {open && <span aria-hidden className="pointer-events-none absolute inset-0 bg-neutral-100" />}
      {grip && <span className={cn('absolute left-0 top-1/2 z-[1] -translate-y-1/2', open ? 'opacity-100' : 'opacity-0 pointer-coarse:opacity-100')}>{grip}</span>}
      <span className="relative z-[1] flex w-0 min-w-full items-center gap-1">
        {hasStrip ? (
          <button ref={nameRef} type="button" data-column-name={id} data-column-label
            onPointerDown={(e) => { touch.current = e.pointerType === 'touch' }}
            onClick={onName}
            className="min-w-0 truncate rounded text-left uppercase hover:text-neutral-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary-600">
            {name}
          </button>
        ) : (
          <span data-column-label className="min-w-0 truncate">{name}</span>
        )}
        {dir && <span className="flex-none text-primary-700" role="img" aria-label={dir === 'asc' ? 'sorted ascending' : 'sorted descending'}>
          {dir === 'asc' ? <ArrowUp aria-hidden className="h-3 w-3" /> : <ArrowDown aria-hidden className="h-3 w-3" />}
        </span>}
        {(sort?.priority ?? 0) > 0 && <sup className="flex-none text-[10px] text-primary-700">{sort!.priority}</sup>}
        {marks && <span className="flex flex-none items-center">{marks}</span>}
      </span>
      {hasStrip && (
          // Hidden while the column is being resized (the guide line is what matters then).
          <span ref={strip} data-column-strip={id} role="toolbar" aria-label={`${label} column`}
            className={cn('absolute top-1/2 z-[3] flex -translate-y-1/2 items-center gap-0.5 rounded-lg border border-neutral-200 bg-white p-0.5 normal-case tracking-normal text-neutral-800 shadow-lg',
              flip ? 'right-1.5' : 'left-[calc(100%+6px)]', open && dragging === null ? 'visible' : 'invisible')}>
            {sort && (
              <button type="button" data-column-sort={id} aria-label={sortName(label, dir)} title={sortName(label, dir)} onClick={sort.onCycle}
                className={cn(TOOL, dir ? 'text-primary-700' : 'text-neutral-500')}>
                {dir === 'asc' ? <ArrowUp aria-hidden className="h-3.5 w-3.5" /> : dir === 'desc' ? <ArrowDown aria-hidden className="h-3.5 w-3.5" />
                  : <ArrowUpDown aria-hidden className="h-3.5 w-3.5" />}
              </button>
            )}
            {help && <HelpTip id={help} className={cn(TOOL, 'm-0 text-neutral-500')} />}
            {tools}
          </span>
      )}
      {resize ? (
        <span ref={handle} role="separator" aria-orientation="vertical" aria-label={`Width of ${label}`} tabIndex={-1}
          aria-valuemin={MIN_WIDTH} aria-valuemax={MAX_WIDTH} data-column-resize={id}
          title="Drag to resize · double-click to fit" onPointerDown={startResize} onDoubleClick={() => resize.commit(null)} onKeyDown={resizeKeys}
          className="group/rz absolute -right-1 top-0 z-[2] h-full w-2 cursor-col-resize touch-none outline-none">
          <span className={cn('absolute left-1/2 w-px -translate-x-1/2',
            dragging !== null ? 'top-0 bg-primary-600'
              : 'top-[20%] h-[60%] bg-neutral-200 group-hover/rz:top-0 group-hover/rz:h-full group-hover/rz:bg-neutral-500 group-focus-visible/rz:top-0 group-focus-visible/rz:h-full group-focus-visible/rz:w-0.5 group-focus-visible/rz:bg-primary-600')}
            style={dragging !== null ? { height: dragging } : undefined} />
        </span>
      ) : (
        <span aria-hidden className="absolute right-0 top-[20%] h-[60%] w-px bg-neutral-200" />
      )}
    </th>
  )
}

/** The strip starts this far past the column's edge: the resize edge (±4 px on the boundary) stays free to grab. */
const GAP = 6

/** A strip tool: a round 24 px button with its own hover, and a teal ring for the keyboard. */
const TOOL = 'inline-flex h-6 w-6 items-center justify-center rounded-full hover:bg-neutral-200 hover:text-neutral-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-600'
