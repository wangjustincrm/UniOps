import { useEffect, useLayoutEffect, useRef, useState, type FocusEvent, type KeyboardEvent, type PointerEvent as ReactPointerEvent, type ReactNode, type ThHTMLAttributes } from 'react'
import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react'
import { HelpTip, type HelpId } from '../help'
import { cn } from '../lib/cn'
import { MAX_WIDTH, MIN_WIDTH, clampWidth } from '../lib/columnWidth'

// A column's header (the user, 2026-11-30, mockup v7; revised twice the same day): at rest, the header cell holds the
// column's name and what is on — its sort arrow and its marks, in teal. The name is never cut at rest: a column is at
// least as wide as its name (fit = the wider of its name and its content, never under 60 px); a column a person made
// narrower than its name wraps it to two lines, and only past that is it cut with "…" (its whole text as a tooltip).
// Pointed at or focused, the header itself expands — the same header, shaded — over the next headers (over the ones
// before it when there is no room on the right: the last column): the whole name, what is on, then its tools (one sort
// button: none → ascending → descending → none; the list's search and ▾ menu; its ?). No column, cell or other header
// changes width: the expansion covers its neighbours only while open, and the column's real edge stays marked and
// grabbable. It opens on pointing or on a keyboard focus, never stays after a click, closes a moment after the pointer
// leaves, and hides while the column is resized; a tap on the name opens it on a touch screen. The header's right edge
// is its divider and, where widths can change, the handle that resizes the column.

/** How long the expanded header stays after the pointer leaves it (so the pointer can reach its tools). */
export const CLOSE_DELAY = 300
/** While its menu or search is open, how often it looks whether it has closed. */
const BUSY_LOOK = 50

// The last input: a header expands on a keyboard focus, not on the focus a click leaves behind. Intentionally global
// (one pair of listeners for every header of every table) and in the capture phase (seen before any handler stops it).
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
  /** Grouping by this column: its level (0: not grouped; 1 the outermost), its direction, why it cannot be grouped now
   *  (null: it can), its icon (the list's), and the press: not grouped → ascending → descending → not grouped. Not
   *  grouped: a button in the expanded header; grouped: the mark beside the name is that button (user 2026-12-17). */
  group?: { level: number; desc?: boolean; refusal: string | null; icon: ReactNode; onToggle: () => void }
  /** The list's tools for this column (its search, its ▾ menu): in the expanded header. */
  tools?: ReactNode
  help?: HelpId
  /** The drag grip (moving the column): shown when the header expands. */
  grip?: ReactNode
  /** The width a person set (content px); absent: the column fits its name and its content. */
  width?: number
  /** Resizing: a width while dragging (null: none), and the one to keep (null: fit its content). Absent: no resizing. */
  resize?: { draft: (px: number | null) => void; commit: (px: number | null) => void }
  /** The header cell's own attributes (the table's: its place, frozen or not, dragging a column onto it). */
  cell?: ThHTMLAttributes<HTMLTableCellElement> & Record<`data-${string}`, string | boolean | undefined>
  /** The table's box is narrow (under 1024 px): a name with no set width may take two lines, never cut. */
  narrow?: boolean
  /** Its least width at rest (default MIN_WIDTH); 0 for the table's own columns (a row's checkbox, its ⋯), as narrow
   *  as what they hold. */
  least?: number
}

const sortName = (label: string, dir: SortDir) =>
  dir === 'asc' ? `Sort ${label} descending` : dir === 'desc' ? `Clear the sort on ${label}` : `Sort ${label} ascending`
export const groupName = (label: string, level: number, desc: boolean) =>
  level === 0 ? `Group by ${label}` : desc ? `Stop grouping by ${label}` : `Group by ${label} descending`

export function ColumnHeader({ id, name, label, marks, sort, group, tools, help, grip, width, resize, cell, narrow = false, least = MIN_WIDTH }: ColumnHeaderProps) {
  const cellRef = useRef<HTMLTableCellElement>(null)
  const nameRef = useRef<HTMLButtonElement>(null)
  const strip = useRef<HTMLSpanElement>(null)
  const nameBlock = useRef<HTMLSpanElement>(null)
  const handle = useRef<HTMLSpanElement>(null)
  const hasStrip = !!(sort || group || tools || help)
  const [open, setOpen] = useState(false)
  // Expanded: how it lies (measured as it opens) — its side, the cell's padding, the room the name takes so the tools
  // start past the real edge, and what the name gave the column at rest (held while it lies over the neighbours).
  const [geo, setGeo] = useState<Geo | null>(null)
  const [dragging, setDragging] = useState<number | null>(null)  // resizing: the table's height (the guide line's)
  const timer = useRef<number | undefined>(undefined)
  const pointerIn = useRef(false)
  const leaving = useRef(false)  // the pointer left it (cell and tools): it is closing
  const quietFocus = useRef(false)  // the next focus is ours (Esc put it back on the name): it opens nothing
  const touch = useRef(false)
  const [touchOpen, setTouchOpen] = useState(false)  // a tap opened it: a tap elsewhere closes it
  const th = () => cellRef.current
  const wrapMin = useRef({ for: '', px: 0 })  // a narrow table: the least width that keeps the name to two lines
  const endDrag = useRef<(() => void) | null>(null)  // a resize in progress: lets go of its window listeners

  // The column's content width as laid out (its cells' padding left out).
  const contentWidth = () => {
    const cell = th()
    if (!cell) return width ?? MIN_WIDTH
    const pad = paddingOf(cell)
    return cell.getBoundingClientRect().width - pad.l - pad.r
  }

  // The tools are reached with ← → from the name (one Tab stop per header), not with Tab: set when they change.
  useLayoutEffect(() => {
    strip.current?.querySelectorAll<HTMLElement>('button, a[href], input, [tabindex]').forEach((el) => { if (el.tabIndex !== -1) el.tabIndex = -1 })
  }, [tools, help, !!sort, sort?.dir, group?.level])  // eslint-disable-line react-hooks/exhaustive-deps

  // The edge says its width (a focusable separator has a value): the one set, or as laid out — measured when the width
  // changes and when the edge takes the focus, never on every render (a list renders its headers on each refetch).
  const sayWidth = () => handle.current?.setAttribute('aria-valuenow', String(Math.round(width ?? contentWidth())))
  useLayoutEffect(sayWidth, [width])  // eslint-disable-line react-hooks/exhaustive-deps

  const side = open && dragging === null && geo ? geo.side : undefined  // expanded, and how
  // The name's room: in a narrow table, a name with no set width wraps at about half its one-line width (two lines,
  // whole words, never cut); a name cut anyway has its whole text as a tooltip. Only when what decides it changes.
  useLayoutEffect(() => {
    const n = th()?.querySelector<HTMLElement>('[data-column-label]')
    if (!n) return
    const wrap = narrow && width === undefined
    if (wrap && wrapMin.current.for !== label) wrapMin.current = { for: label, px: Math.ceil(oneLine(n) / 2) + 8 }
    const least = wrap ? `${wrapMin.current.px}px` : ''
    th()?.querySelectorAll<HTMLElement>('[data-column-label], [data-column-ghost]').forEach((el) => { if (el.style.minWidth !== least) el.style.minWidth = least })
    if (n.scrollWidth > n.clientWidth + 1 || n.scrollHeight > n.clientHeight + 1) n.title = label
    else n.removeAttribute('title')
  }, [width, narrow, label, side])

  // A resize still in progress when the header goes (its list closed): let go of the window.
  useEffect(() => () => endDrag.current?.(), [])

  // Expanding: over the next headers, the tools past the column's real edge; over the ones before it when that would
  // pass the table's right side (measured as it opens: the tools are laid out, hidden, all the time).
  const show = () => {
    if (open) return  // already expanded (a focus moving inside it): measured as it lies at rest, not again
    const cell = th()
    const nb = nameBlock.current
    if (cell && nb) {
      const { l: padL, r: padR } = paddingOf(cell)
      const r = cell.getBoundingClientRect()
      // The name and its marks on one line, uncut (a copy, laid out hidden, for a moment).
      const natural = oneLine(nb)
      const lab = nb.querySelector<HTMLElement>('[data-column-label]')
      const extra = nb.getBoundingClientRect().width - (lab?.getBoundingClientRect().width ?? 0)
      const tools = strip.current?.getBoundingClientRect().width ?? 0
      const box = cell.closest('table')?.parentElement?.getBoundingClientRect()
      // A touch screen: the tools start further past the edge (its grab zone is wider while expanded).
      const gap = window.matchMedia?.('(pointer: coarse)')?.matches ? TOUCH_GAP : GAP
      const right = padL + Math.max(natural, r.width + gap - padL - SPACE) + SPACE + tools + END
      const left = END + tools + SPACE + Math.max(r.width - padR, natural + padL) + gap - SPACE + padR
      // Right if it fits, else left; neither: the table's visible width, the tools kept whole, the name cut.
      const side: Side = !box || box.width === 0 || r.left + right <= box.right - 2 ? 'right' : r.right - left >= box.left + 2 ? 'left' : 'cap'
      setGeo({
        side, padL, padR, w: r.width, gap,
        body: (cell.closest('table')?.getBoundingClientRect().height ?? r.height) - r.height,
        extra: extra > SPACE ? extra - SPACE : 0,
        cap: box ? { left: box.left + 1 - r.left, width: box.width - 2 } : { left: 0, width: r.width },
      })
    }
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
      // Its menu or search open: wait, looking often. Once it closes with the pointer outside, it closes at once (the
      // header the person goes to next is not covered); from the keyboard, one more moment for the focus to come back.
      if (busy()) { wasBusy = true; timer.current = window.setTimeout(tick, BUSY_LOOK); return }
      if (wasBusy && lastInput === 'keyboard') { wasBusy = false; timer.current = window.setTimeout(tick, CLOSE_DELAY); return }
      if (keyInside()) { timer.current = window.setTimeout(tick, CLOSE_DELAY); return }
      setOpen(false)
    }
    timer.current = window.setTimeout(tick, CLOSE_DELAY)
  }
  // Inside its own cell (not the part that covers its neighbours).
  const onCell = (e: ReactPointerEvent<HTMLElement>) => {
    const r = th()?.getBoundingClientRect()
    return !!r && e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom
  }
  useEffect(() => () => window.clearTimeout(timer.current), [])
  // Its menu or search closes (a choice made, or dismissed) with the pointer outside the header: it closes at once, out
  // of the way of the header the person goes to next. Seen on the DOM — the menu is a React child of the header (a
  // portal), so moving onto it never "leaves" the header for React. From the keyboard, the focus coming back decides.
  useEffect(() => {
    const tools = strip.current
    if (!open || !tools) return
    let was = busy()
    const watch = new MutationObserver(() => {
      const now = busy()
      if (was && !now && lastInput === 'pointer' && !th()?.matches(':hover')) { pointerIn.current = false; stop(); setOpen(false) }
      was = now
    })
    watch.observe(tools, { subtree: true, attributes: true, attributeFilter: ['aria-expanded', 'data-state'] })
    return () => watch.disconnect()
  }, [open])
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
    onPointerEnter: (e: ReactPointerEvent<HTMLTableCellElement>) => {
      if (e.pointerType === 'touch') return
      // Closing, and the pointer comes back onto the part that covers the next header: that header is what it points
      // at — this one closes now, out of its way. Only its own cell keeps it.
      if (leaving.current && open && !onCell(e)) { leaving.current = false; stop(); setOpen(false); return }
      leaving.current = false
      pointerIn.current = true
      stop()
      show()
    },
    onPointerLeave: (e: ReactPointerEvent<HTMLTableCellElement>) => { if (e.pointerType === 'touch') return; pointerIn.current = false; leaving.current = true; closeSoon() },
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
    const marksOn = nameBlock.current?.querySelectorAll<HTMLElement>('[data-column-sorted], [data-column-grouped]') ?? []
    const items = [nameRef.current, ...marksOn, ...(strip.current?.querySelectorAll<HTMLElement>('button, [tabindex="-1"]') ?? []), handle.current]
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
    setOpen(false)  // the guide line is what matters now; the expanded header's held size would hold the column too
    const x0 = e.clientX
    const w0 = contentWidth()
    setDragging(th()?.closest('table')?.getBoundingClientRect().height ?? 0)
    const move = (ev: PointerEvent) => resize.draft(clampWidth(w0 + ev.clientX - x0))
    const end = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      window.removeEventListener('pointercancel', cancel)
      endDrag.current = null
    }
    const up = (ev: PointerEvent) => {
      end()
      setDragging(null)
      resize.draft(null)
      resize.commit(clampWidth(w0 + ev.clientX - x0))
    }
    // The browser took the touch (a scroll, a gesture): nothing changes, nothing stays stuck.
    const cancel = () => { end(); setDragging(null); resize.draft(null) }
    endDrag.current = end
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    window.addEventListener('pointercancel', cancel)
  }
  const resizeKeys = (e: KeyboardEvent<HTMLSpanElement>) => {
    if (!resize) return
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault()
      const step = (e.shiftKey ? 50 : 10) * (e.key === 'ArrowRight' ? 1 : -1)
      setOpen(false)
      resize.commit(clampWidth((width ?? contentWidth()) + step))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      setOpen(false)
      resize.commit(null)  // fit its name and content
    } else if (e.key === 'Escape') {
      e.preventDefault()
      quietFocus.current = true
      nameRef.current?.focus()
      setOpen(false)
    }
  }

  const dir = sort?.dir ?? false
  // A press on a mark or on the strip's sort / group button. On a touch screen a tap on a collapsed header only expands
  // it (as a tap on the name does): never a sort or grouping by accident. The button pressed may go (a sorted column's
  // strip has no sort button; a cleared sort has no mark): a keyboard focus left on nothing comes back to the name.
  const press = (e: { stopPropagation: () => void }, act: () => void) => {
    e.stopPropagation()
    if (touch.current && !open) { show(); setTouchOpen(true); return }
    const hadFocus = !!th()?.contains(document.activeElement)
    act()
    if (hadFocus) requestAnimationFrame(() => {
      const a = document.activeElement
      if ((!a || a === document.body) && nameRef.current?.isConnected) nameRef.current.focus()
    })
  }
  const onTouch = (e: ReactPointerEvent<HTMLElement>) => { touch.current = e.pointerType === 'touch' }
  const onName = () => {
    if (touch.current) { if (open) { setOpen(false); setTouchOpen(false) } else { show(); setTouchOpen(true) } return }  // a tap expands it, never a sort by accident
    if (sort) sort.onCycle()
    else show()
  }
  // Not grouped: the strip's group button, refused with its reason (aria-disabled: ← → still reach it, and its reason).
  const groupBlocked = !!group && group.level === 0 && group.refusal !== null
  const groupTool = groupBlocked ? group!.refusal! : groupName(label, 0, false)
  const ex = side ? geo : null  // expanded (never while resizing)
  const set = width !== undefined
  const cut = !ex && set  // narrower than its name, perhaps: two lines, then …
  const rest = cut ? CUT : narrow && !set ? WRAP : 'whitespace-nowrap'  // the name at rest
  return (
    // Expanded: the cell above its neighbours (its content lies over them), a frozen one too — and above every other
    // header's resize edge (z-[4]; later in the page wins a tie), so its tools are never under a neighbour's edge.
    <th {...cell} className={cn(cell?.className, ex && 'z-[6]')} ref={cellRef} {...live} onKeyDown={onKeyDown}>
      {/* The column's least width (or the one a person set). */}
      <span aria-hidden data-column-width={width ?? undefined} className="block h-0" style={{ width: width ?? least }} />
      {/* Expanded: what the name gave the column at rest, held (hidden) while it lies over the neighbours, so the
          table lays every column out as before. */}
      {ex && (
        <span aria-hidden data-column-held className={cn('invisible flex items-center gap-1', set && 'w-0 min-w-full')}>
          <span data-column-ghost className={cn('min-w-0 uppercase', rest)}>{label}</span>
          {ex.extra > 0 && <span className="flex-none" style={{ width: ex.extra }} />}
        </span>
      )}
      {grip && <span className={cn('absolute left-0 top-1/2 -translate-y-1/2', ex ? 'z-[5] opacity-100' : 'z-[1] opacity-0 pointer-coarse:opacity-100')}>{grip}</span>}
      <span data-column-head={side}
        className={cn('flex items-center gap-1',
          ex ? cn('absolute inset-y-0 z-[3]', LOOK, side === 'cap' ? '' : 'w-max min-w-full', side === 'left' ? 'right-0 flex-row-reverse' : side === 'right' && 'left-0')
            : cn('relative z-[1]', set && 'w-0 min-w-full'))}
        style={!ex ? undefined : side === 'left' ? { paddingLeft: END, paddingRight: ex.padR }
          : side === 'cap' ? { left: ex.cap.left, width: ex.cap.width, paddingLeft: ex.padL, paddingRight: END }
          : { paddingLeft: ex.padL, paddingRight: END }}>
        {/* The name and what is on; expanded, it reaches past the column's real edge, so the tools start beyond it. */}
        <span ref={nameBlock} className={cn('flex min-w-0 items-center gap-1', side === 'cap' ? 'flex-1' : ex && 'flex-none')}
          style={!ex || side === 'cap' ? undefined : side === 'left'
            ? { minWidth: ex.w - ex.padR + ex.gap - SPACE, paddingLeft: ex.padL + ex.gap - SPACE }
            : { minWidth: ex.w + ex.gap - ex.padL - SPACE }}>
          {hasStrip ? (
            <button ref={nameRef} type="button" data-column-name={id} data-column-label
              onPointerDown={(e) => { touch.current = e.pointerType === 'touch' }}
              onClick={onName}
              className={cn('min-w-0 rounded text-left uppercase hover:text-neutral-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary-600',
                !ex ? rest : side === 'cap' ? 'truncate' : 'whitespace-nowrap')}>
              {name}
            </button>
          ) : (
            <span data-column-label className={cn('min-w-0', !ex ? rest : side === 'cap' ? 'truncate' : 'whitespace-nowrap')}>{name}</span>
          )}
          {/* What is on is its own button, as a searched column's mark is (user 2026-12-17): the sort's arrow cycles
              it (ascending → descending → off), the group's mark its group (ascending → descending → off). */}
          {sort && dir && (
            <button type="button" tabIndex={-1} draggable={false} data-column-sorted={id} aria-label={`Sorted ${dir === 'asc' ? 'ascending' : 'descending'}. ${sortName(label, dir)}`}
              title={sortName(label, dir)} onPointerDown={onTouch} onClick={(e) => press(e, sort.onCycle)}
              className={cn(MARK, 'text-primary-700')}>
              {dir === 'asc' ? <ArrowUp aria-hidden className="h-3 w-3" /> : <ArrowDown aria-hidden className="h-3 w-3" />}
              {sort.priority > 0 && <sup className="text-[10px]">{sort.priority}</sup>}
            </button>
          )}
          {group && group.level > 0 && (
            <button type="button" tabIndex={-1} data-column-grouped={group.level}
              aria-label={`Grouped, level ${group.level}, ${group.desc ? 'descending' : 'ascending'}. ${groupName(label, group.level, !!group.desc)}`}
              title={groupName(label, group.level, !!group.desc)} draggable={false} onPointerDown={onTouch} onClick={(e) => press(e, group.onToggle)}
              className={cn(MARK, 'gap-px text-primary-700 [&_svg]:h-3 [&_svg]:w-3')}>
              {group.icon}<sup className="text-[10px]">{group.level}</sup>
              {group.desc ? <ArrowDown aria-hidden className="ml-px !h-2.5 !w-2.5" /> : <ArrowUp aria-hidden className="ml-px !h-2.5 !w-2.5" />}
            </button>
          )}
          {marks && <span className="flex flex-none items-center">{marks}</span>}
        </span>
        {hasStrip && (
          // Laid out, hidden, while closed (measured as it opens).
          <span ref={strip} data-column-strip={id} role="toolbar" aria-label={`${label} column`}
            className={cn('flex flex-none items-center gap-0.5 normal-case tracking-normal text-neutral-800', ex ? 'visible' : 'invisible absolute')}>
            {sort && !dir && (
              <button type="button" data-column-sort={id} aria-label={sortName(label, false)} title={sortName(label, false)} onClick={(e) => press(e, sort.onCycle)}
                className={cn(TOOL, 'text-neutral-500')}>
                <ArrowUpDown aria-hidden className="h-3.5 w-3.5" />
              </button>
            )}
            {group && group.level === 0 && (
              <button type="button" data-column-group={id} aria-label={groupTool} title={groupTool} aria-disabled={groupBlocked || undefined}
                onClick={(e) => press(e, () => { if (!groupBlocked) group.onToggle() })}
                className={cn(TOOL, '[&_svg]:h-3.5 [&_svg]:w-3.5 text-neutral-500', groupBlocked && 'cursor-not-allowed opacity-40')}>
                {group.icon}
              </button>
            )}
            {help && <HelpTip id={help} className={cn(TOOL, 'm-0 text-neutral-500')} />}
            {tools}
          </span>
        )}
      </span>
      {/* Expanded: the column's own cells, faintly tinted, so the tools are seen to be its. */}
      {ex && <span aria-hidden data-column-tint className="pointer-events-none absolute left-0 top-full w-full bg-primary-500/[0.06]" style={{ height: ex.body }} />}
      {/* Expanded over the headers before it: the column's real start, faintly (its end is the edge below). */}
      {side === 'left' && <span aria-hidden data-column-start className="pointer-events-none absolute left-0 top-0 z-[4] h-full w-px bg-neutral-300" />}
      {resize ? (
        <span ref={handle} role="separator" aria-orientation="vertical" aria-label={`Width of ${label}`} tabIndex={-1}
          aria-valuemin={MIN_WIDTH} aria-valuemax={MAX_WIDTH} data-column-resize={id}
          title="Drag to resize · double-click to fit" onFocus={sayWidth} onPointerDown={startResize} onDoubleClick={() => { setOpen(false); resize.commit(null) }} onKeyDown={resizeKeys}
          // A touch screen: grabbed only while the header is expanded, then about 24 px wide — a swipe across the
          // headers scrolls the table, never resizes a column by accident.
          className={cn('group/rz absolute -right-1 top-0 z-[4] h-full w-2 cursor-col-resize touch-none outline-none',
            ex ? 'pointer-coarse:-right-3 pointer-coarse:w-6' : 'pointer-coarse:pointer-events-none')}>
          <span className={cn('absolute left-1/2 w-px -translate-x-1/2',
            dragging !== null ? 'top-0 bg-primary-600'
              : cn(ex ? 'top-0 h-full bg-neutral-300' : 'top-[20%] h-[60%] bg-neutral-200',
                'group-hover/rz:top-0 group-hover/rz:h-full group-hover/rz:bg-neutral-500 group-focus-visible/rz:top-0 group-focus-visible/rz:h-full group-focus-visible/rz:w-0.5 group-focus-visible/rz:bg-primary-600'))}
            style={dragging !== null ? { height: dragging } : undefined} />
        </span>
      ) : (
        <span aria-hidden className={cn('absolute right-0 z-[4] w-px', ex ? 'top-0 h-full bg-neutral-300' : 'top-[20%] h-[60%] bg-neutral-200')} />
      )}
    </th>
  )
}

/** Expanded, how the header stands out from the ones it covers (the user, 2026-11-30, variant V3, a tab): a teal
 *  tint with a teal line on top; its column's cells faintly tinted below it. */
const LOOK = 'bg-primary-50 rounded-t-md shadow-[inset_0_2px_0_0_var(--color-primary-500)]'

type Side = 'right' | 'left' | 'cap'
type Geo = {
  side: Side; padL: number; padR: number; w: number; gap: number
  body: number  // the column's cells' height (its tint)
  extra: number  // what is on beside the name (its marks), held
  cap: { left: number; width: number }  // neither side has room: the table's visible width
}

/** Expanded, the tools start this far past the column's real edge: the resize edge (±4 px on it) stays free to grab. */
const GAP = 10
/** The same on a touch screen, past the wider grab zone (±12 px). */
const TOUCH_GAP = 16
/** The gap between the name and the tools (the row's gap-1). */
const SPACE = 4
/** The expanded header's padding at its far end. */
const END = 6

/** A name narrower than it needs (a width a person set): two lines, then cut with …. The rows stay one line. */
const CUT = 'line-clamp-2 whitespace-normal break-words'
/** A name with no set width in a narrow table: whole words over two lines (its least width set as it lays out). */
const WRAP = 'whitespace-normal [text-wrap:balance]'

// A header cell's padding, read once per look (its class): every header of a table has the same, and reading the
// computed style of each one as it mounts is slow (a list renders many headers, in every open tab).
const paddings = new Map<string, { l: number; r: number }>()
// The same class can pad differently after a resize (the browser's zoom or root font size under rem padding, a
// breakpoint's padding): read again then. One listener for every header, like the last-input pair above.
if (typeof window !== 'undefined') window.addEventListener('resize', () => paddings.clear())
function paddingOf(cell: HTMLElement): { l: number; r: number } {
  const known = paddings.get(cell.className)
  if (known) return known
  const cs = getComputedStyle(cell)
  const pad = { l: parseFloat(cs.paddingLeft) || 0, r: parseFloat(cs.paddingRight) || 0 }
  paddings.set(cell.className, pad)
  return pad
}

/** An element's content on one line, uncut: a copy laid out hidden for a moment. */
function oneLine(el: HTMLElement): number {
  const copy = el.cloneNode(true) as HTMLElement
  copy.style.cssText = 'position:absolute;visibility:hidden;width:max-content;min-width:0;white-space:nowrap'
  copy.querySelectorAll<HTMLElement>('[data-column-label]').forEach((c) => { c.style.cssText = 'display:inline;white-space:nowrap;overflow:visible' })
  el.parentElement?.appendChild(copy)
  const w = copy.getBoundingClientRect().width
  copy.remove()
  return w
}

/** What is on, beside the name, as a button (a sorted or grouped column's mark): small, its own hover. */
const MARK = 'inline-flex h-6 min-w-6 flex-none items-center justify-center rounded-full px-1 hover:bg-neutral-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-600'

/** A header tool: a round 24 px button with its own hover, and a teal ring for the keyboard. */
const TOOL = 'inline-flex h-6 w-6 items-center justify-center rounded-full hover:bg-neutral-200 hover:text-neutral-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-600'
