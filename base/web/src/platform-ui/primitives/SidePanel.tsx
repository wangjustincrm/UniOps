import { X } from 'lucide-react'
import { useContext, useEffect, useLayoutEffect, useRef, type ReactNode } from 'react'
import { cn } from '../lib/cn'
import { IconButton } from './IconButton'
import { INNER_ESCAPE, INNER_LAYER, SheetWidenContext } from './sheetLayer'
import { useElementWidth, useMediaQuery } from './useResponsive'

// Docked beside the page only when both fit: the panel (26rem) and the page at a usable width (a matrix: 35rem).
const PANEL_PX = 416
const MIN_PAGE_PX = 560
const GAP_PX = 16

export interface SidePanelProps {
  /** The page beside the panel: it stays usable while the panel is open (the panel is not a modal). */
  children: ReactNode
  open: boolean
  title: string
  onClose: () => void
  /** What the panel holds. */
  panel: ReactNode
  /** Where the focus goes back to on close (default: what had it when the panel opened, if it is still there). */
  returnFocus?: () => void
  className?: string
}

/** A panel docked on the right beside the page, which stays interactive (≈ a cell's detail beside a matrix): not a
 *  modal, so the page can still be read and moved through. It takes the focus when it opens (its title) and gives it
 *  back on close; Escape inside it closes it. In a record sheet it widens the sheet to full width while open (the
 *  person's own width comes back on close). Where the page and the panel still don't fit side by side (below 1024 px,
 *  or a narrow box), it covers the page as a full-height sheet: the page is never squeezed. */
export function SidePanel({ children, open, title, onClose, panel, returnFocus, className }: SidePanelProps) {
  const wideWindow = useMediaQuery('(min-width: 1024px)')
  const box = useRef<HTMLDivElement>(null)
  const width = useElementWidth(box)
  const wide = wideWindow && (width === null || width >= PANEL_PX + GAP_PX + MIN_PAGE_PX)
  const widen = useContext(SheetWidenContext)
  useEffect(() => (open && widen ? widen() : undefined), [open, widen])
  const heading = useRef<HTMLHeadingElement>(null)
  const before = useRef<Element | null>(null)
  useEffect(() => {
    if (!open) return
    before.current = document.activeElement
    heading.current?.focus()
  }, [open])
  // What opened it (the cell) stays in view once the panel has its place (the sheet widened, or docked beside it).
  useEffect(() => {
    if (!open) return
    const id = requestAnimationFrame(() => {
      const el = before.current
      if (el instanceof HTMLElement && el.isConnected && typeof el.scrollIntoView === 'function') el.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    })
    return () => cancelAnimationFrame(id)
  }, [open, wide])
  const close = () => {
    onClose()
    if (returnFocus) returnFocus()
    else if (before.current instanceof HTMLElement && before.current.isConnected) before.current.focus()
  }
  // Escape from a sheet around it (Sheet sends it to its innermost layer): this panel closes, the sheet stays.
  const aside = useRef<HTMLElement>(null)
  const closeRef = useRef(close)
  useLayoutEffect(() => { closeRef.current = close })  // the latest close, kept after each render (never written during it)
  useEffect(() => {
    const el = aside.current
    if (!open || !el) return
    const on = () => closeRef.current()
    el.addEventListener(INNER_ESCAPE, on)
    return () => el.removeEventListener(INNER_ESCAPE, on)
  }, [open])
  return (
    <div ref={box} data-panel-docked={open ? String(wide) : undefined} className={cn('flex min-w-0 items-start gap-4', className)}>
      <div className="min-w-0 flex-1">{children}</div>
      {open && (
        <aside aria-label={title} ref={aside} {...{ [INNER_LAYER]: '' }}
          // In a sheet, the sheet's Escape has already handed it here (defaultPrevented); alone, Escape inside closes it.
          onKeyDown={(e) => { if (e.key === 'Escape' && !e.nativeEvent.defaultPrevented) { e.preventDefault(); close() } }}
          className={cn('flex flex-col gap-3 border-neutral-200 bg-white p-4',
            wide ? 'sticky top-2 max-h-[calc(100vh-1rem)] w-[26rem] shrink-0 overflow-y-auto rounded-lg border shadow-sm'
              : 'fixed inset-0 z-40 overflow-y-auto')}>
          <div className="flex items-start justify-between gap-2">
            <h2 ref={heading} tabIndex={-1} className="text-base font-semibold text-neutral-900 focus:outline-none">{title}</h2>
            <IconButton label="Close the panel" icon={<X className="h-4 w-4" />} onClick={close} />
          </div>
          {panel}
        </aside>
      )}
    </div>
  )
}
