import { X } from 'lucide-react'
import { useEffect, useRef, type ReactNode } from 'react'
import { cn } from '../lib/cn'
import { IconButton } from './IconButton'
import { useMediaQuery } from './useResponsive'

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
 *  back on close; Escape inside it closes it. Narrow (below 1024 px) it covers the page as a full-height sheet. */
export function SidePanel({ children, open, title, onClose, panel, returnFocus, className }: SidePanelProps) {
  const wide = useMediaQuery('(min-width: 1024px)')
  const heading = useRef<HTMLHeadingElement>(null)
  const before = useRef<Element | null>(null)
  useEffect(() => {
    if (!open) return
    before.current = document.activeElement
    heading.current?.focus()
  }, [open])
  const close = () => {
    onClose()
    if (returnFocus) returnFocus()
    else if (before.current instanceof HTMLElement && before.current.isConnected) before.current.focus()
  }
  return (
    <div className={cn('flex min-w-0 items-start gap-4', className)}>
      <div className="min-w-0 flex-1">{children}</div>
      {open && (
        <aside aria-label={title}
          onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); close() } }}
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
