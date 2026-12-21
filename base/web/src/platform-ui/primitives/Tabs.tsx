import * as RTabs from '@radix-ui/react-tabs'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { cn } from '../lib/cn'
import { useTourStop } from '../help'

export interface TabItem {
  value: string
  label: ReactNode
  content: ReactNode
  disabled?: boolean
  /** A count beside the label (e.g. how many documents). */
  count?: number
  /** A dot beside the label: something in the tab needs attention. */
  attention?: 'warning' | 'danger'
}

const DOT = { warning: 'bg-warning-500', danger: 'bg-danger-600' } as const

/** In-page tabs (sections of one record). Module-level navigation stays with
 *  the shell's tab host. Only the selected tab's content is rendered (lazy);
 *  ←/→, Home and End move between tabs (Radix). Tabs that do not fit (a phone,
 *  a narrow sheet) scroll sideways, without a scrollbar: a fade at the edge that
 *  has more, and the selected tab is kept in view. */
export function Tabs({
  items, value, defaultValue, onValueChange, className, listClassName, ariaLabel, beforeLeave, listTour,
}: {
  items: TabItem[]
  value?: string
  defaultValue?: string
  onValueChange?: (v: string) => void
  className?: string
  /** E.g. sticky under a sheet's header. */
  listClassName?: string
  /** The tab list as a tour stop (a record's sections): its help id and slot. */
  listTour?: { help: string; slot: string }
  ariaLabel?: string
  /** Before the shown tab is left (e.g. unsaved input in it): call `leave` to go on, or don't to
   *  stay (it may ask first). Once per click: Radix changes the tab on mouse-down and again on the
   *  focus that follows. */
  beforeLeave?: (leave: () => void, to: string) => void
}) {
  const stop = useTourStop({ help: listTour?.help ?? '', slot: listTour?.slot ?? '' })
  const asked = useRef<string | null>(null)
  const list = useRef<HTMLDivElement | null>(null)
  const tourAttach = listTour ? stop.attach : null
  // The list is both the tour stop (its cleanup returned) and the scroller measured for the fades.
  const attach = useCallback((el: HTMLDivElement | null) => { list.current = el; return tourAttach?.(el) }, [tourAttach])
  const more = useScrollEdges(list)
  const shown = value ?? defaultValue
  useEffect(() => {
    const on = list.current?.querySelector<HTMLElement>('[data-state="active"]')
    if (on && typeof on.scrollIntoView === 'function') on.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [shown])
  const change = (v: string) => {
    if (beforeLeave && v !== value) {
      if (asked.current === v) return
      asked.current = v
      setTimeout(() => { asked.current = null })
      beforeLeave(() => onValueChange?.(v), v)
      return
    }
    onValueChange?.(v)
  }
  return (
    <RTabs.Root
      value={value}
      defaultValue={defaultValue ?? items[0]?.value}
      onValueChange={change}
      className={className}
    >
      {/* The line under the tabs is the bar's (full width, past its padding); the list inside scrolls. */}
      <div className={cn('mb-4 border-b border-neutral-200', listClassName)}>
      <div className="relative">
      <RTabs.List aria-label={ariaLabel} data-help={listTour?.help}
        ref={attach}
        className="flex gap-1 overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        {items.map((t) => (
          <RTabs.Trigger
            key={t.value}
            value={t.value}
            disabled={t.disabled}
            className={cn(
              'inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap border-b-2 border-transparent px-3 py-2 text-sm text-neutral-500 hover:text-neutral-800',
              'data-[state=active]:border-primary-600 data-[state=active]:font-medium data-[state=active]:text-primary-700',
              'focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-600 disabled:opacity-50',
            )}
          >
            {t.label}
            {t.count !== undefined && (
              <span className="rounded-full bg-neutral-100 px-1.5 text-xs font-medium tabular-nums text-neutral-600">{t.count}</span>
            )}
            {t.attention && (
              <span className={cn('h-1.5 w-1.5 rounded-full', DOT[t.attention])} aria-label="needs attention" role="img" />
            )}
          </RTabs.Trigger>
        ))}
      </RTabs.List>
      {more.start && <div aria-hidden data-fade="start" className="pointer-events-none absolute inset-y-0 left-0 w-8 bg-gradient-to-r from-white to-transparent" />}
      {more.end && <div aria-hidden data-fade="end" className="pointer-events-none absolute inset-y-0 right-0 w-8 bg-gradient-to-l from-white to-transparent" />}
      </div>
      </div>
      {items.map((t) => (
        <RTabs.Content key={t.value} value={t.value} className="focus:outline-none">
          {t.content}
        </RTabs.Content>
      ))}
    </RTabs.Root>
  )
}

/** Whether a sideways scroller has more before and after what shows (a fade marks each). */
function useScrollEdges(ref: { current: HTMLElement | null }) {
  const [edges, setEdges] = useState({ start: false, end: false })
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const check = () => {
      const start = el.scrollLeft > 4
      const end = el.scrollWidth - el.clientWidth - el.scrollLeft > 4
      setEdges((e) => (e.start === start && e.end === end ? e : { start, end }))
    }
    check()
    el.addEventListener('scroll', check, { passive: true })
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(check)
    ro?.observe(el)
    return () => { el.removeEventListener('scroll', check); ro?.disconnect() }
  }, [ref])
  return edges
}
