import * as RP from '@radix-ui/react-popover'
import { cloneElement, useEffect, useId, useMemo, useRef, useState, type FocusEvent, type PointerEvent, type ReactElement } from 'react'
import { HelpContent } from './HelpContent'

const HOVER_DELAY = 300

/** The hover delay's one timer: `start` runs `then` after HOVER_DELAY (replacing any waiting one), `stop` drops it;
 *  dropped on unmount too. Its ref is read in these callbacks only, never while rendering. */
function useHoverTimer() {
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  useEffect(() => () => clearTimeout(timer.current), [])
  return useMemo(() => ({
    start: (then: () => void) => { clearTimeout(timer.current); timer.current = setTimeout(then, HOVER_DELAY) },
    stop: () => clearTimeout(timer.current),
  }), [])
}

type Handlers = {
  onClick?: unknown; type?: string
  onPointerEnter?: (e: PointerEvent<HTMLElement>) => void; onPointerLeave?: (e: PointerEvent<HTMLElement>) => void
  onFocus?: (e: FocusEvent<HTMLElement>) => void; onBlur?: (e: FocusEvent<HTMLElement>) => void
}

/** Why a control can't be used, readable on every device: shown on hover (a mouse), on focus (the
 *  keyboard) and on a tap or click, and read as the control's description. A natively disabled
 *  button fires no events (no tap, no focus, no hover), so the control stays enabled but
 *  `aria-disabled`: it keeps its focus and its place (full width in a phone's ActionBar too). The
 *  focus stays on the control while the reason shows (it is text, nothing to do in it); Esc or
 *  leaving hides it. The child is one control that forwards its ref; while a reason is shown its own
 *  onClick is dropped and it can't submit a form, so nothing runs whatever it is. No reason: the
 *  control as it is. Used by ActionButton, IconButton (so RowActions) and the shell's menu. */
export function DisabledReason({ reason, children, title = 'Not available now', hint = false }: {
  reason?: string | null; children: ReactElement
  /** The popover's heading. */
  title?: string
  /** A hint on something that is not a control (an icon in a matrix: a lock, a link): shown the same way (hover,
   *  focus, tap), but not marked disabled. */
  hint?: boolean
}) {
  const descId = useId()
  // 'hover' and 'focus' close when the pointer or focus leaves; 'tap' stays till Esc or a tap elsewhere.
  const [open, setOpen] = useState<null | 'hover' | 'focus' | 'tap'>(null)
  const hover = useHoverTimer()
  if (!reason) return children
  const own = (children as ReactElement<Handlers>).props
  const close = (from: 'hover' | 'focus') => setOpen((o) => (o === from ? null : o))
  function onPointerEnter(e: PointerEvent<HTMLElement>) {
    own.onPointerEnter?.(e)
    if (e.pointerType === 'touch') return  // a touch is a tap: the click opens it
    hover.start(() => setOpen((o) => o ?? 'hover'))
  }
  function onPointerLeave(e: PointerEvent<HTMLElement>) { own.onPointerLeave?.(e); hover.stop(); close('hover') }
  return (
    <>
      <RP.Root open={open !== null} onOpenChange={(o) => { if (!o) setOpen(null) }}>
        <RP.Anchor asChild>
          {cloneElement(children as ReactElement<Handlers & Record<string, unknown>>, {
            onClick: () => setOpen('tap'),
            type: 'button',
            ...(hint ? {} : { 'aria-disabled': 'true' }),
            'aria-describedby': descId,
            [hint ? 'data-hint' : 'data-disabled-reason']: '',
            onPointerEnter,
            onPointerLeave,
            onFocus: (e: FocusEvent<HTMLElement>) => { own.onFocus?.(e); setOpen((o) => o ?? 'focus') },
            onBlur: (e: FocusEvent<HTMLElement>) => { own.onBlur?.(e); setOpen(null) },
          })}
        </RP.Anchor>
        <HelpContent entry={{ title, body: reason }} keepFocus />
      </RP.Root>
      <span id={descId} className="sr-only">{hint ? `${title}: ` : 'Unavailable: '}{reason}</span>
    </>
  )
}
