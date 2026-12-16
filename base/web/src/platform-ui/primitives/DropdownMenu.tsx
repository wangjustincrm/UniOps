import * as RM from '@radix-ui/react-dropdown-menu'
import { Lock } from 'lucide-react'
import { useRef, type ReactNode } from 'react'
import { cn } from '../lib/cn'

export interface MenuItem {
  label: string
  icon?: ReactNode
  /** A promise is fine: whoever renders the menu may run it as an action (RecordSheet does). */
  onSelect: () => void | Promise<unknown>
  disabled?: boolean
  /** Why it is disabled: a second line under its label, with a lock. The item stays focusable (the arrow keys reach it,
   *  a screen reader reads the reason) but selecting it does nothing and keeps the menu open. */
  disabledReason?: string
  /** A second line under its label (what it does). */
  hint?: string
  /** Red: it destroys or cancels something. */
  tone?: 'destructive'
  /** A line above this item. */
  separated?: boolean
  /** The item opens a dialog or sheet: the menu does not take the focus back
   *  when it closes (it belongs to the dialog now). */
  opensDialog?: boolean
}

export interface DropdownMenuProps {
  trigger: ReactNode
  items: MenuItem[]
  /** The menu's accessible name (e.g. "Code column"). */
  label: string
  align?: 'start' | 'center' | 'end'
  /** Opened from outside (a right-click menu); else by its trigger. */
  open?: boolean
  onOpenChange?: (open: boolean) => void
  /** Plain text at the foot of the menu: read, never chosen (not a menu item). */
  footer?: ReactNode
}

/** A menu of actions on a trigger (Radix): keyboard, focus and outside click handled. */
export function DropdownMenu({ trigger, items, label, align = 'start', open, onOpenChange, footer }: DropdownMenuProps) {
  const handOff = useRef(false)
  const opener = useRef<HTMLButtonElement>(null)
  return (
    // Not modal: a column menu needs no focus trap or scroll lock.
    <RM.Root modal={false} open={open} onOpenChange={onOpenChange}>
      <RM.Trigger asChild ref={opener}>{trigger}</RM.Trigger>
      <RM.Portal>
        <RM.Content
          aria-label={label}
          align={align}
          sideOffset={4}
          onCloseAutoFocus={(e) => {
            if (handOff.current) e.preventDefault()
            handOff.current = false
          }}
          className="z-50 min-w-[11rem] rounded-lg border border-neutral-200 bg-white p-1 text-sm normal-case tracking-normal text-neutral-700 shadow-lg focus:outline-none"
        >
          {items.map((it) => {
            // A reason given: aria-disabled, not disabled (Radix skips a disabled item, so its reason couldn't be reached).
            const locked = !!(it.disabled && it.disabledReason)
            return <div key={it.label}>
              {it.separated && <RM.Separator className="my-1 h-px bg-neutral-100" />}
              <RM.Item
                disabled={it.disabled && !locked}
                aria-disabled={locked || undefined}
                onSelect={(e) => {
                  if (locked) { e.preventDefault(); return }
                  handOff.current = !!it.opensDialog
                  // The dialog takes the focus from what had it as it opens, and gives it back there as it closes: the
                  // menu's trigger ("⋯"), not this item, which is gone with its menu.
                  if (it.opensDialog) opener.current?.focus()
                  it.onSelect()
                }}
                className={cn('flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 outline-none',
                  'data-[highlighted]:bg-neutral-100 data-[disabled]:cursor-default data-[disabled]:opacity-40',
                  locked && 'cursor-not-allowed')}
              >
                {locked ? <Lock aria-hidden className="h-3.5 w-3.5 shrink-0 self-start mt-0.5 text-neutral-500" /> : it.icon}
                {locked || it.hint ? (
                  <span className="flex flex-col">
                    <span className={cn(locked ? 'text-neutral-500' : it.tone === 'destructive' && 'text-danger-700')}>{it.label}</span>
                    <span className="text-xs text-neutral-600">{locked ? it.disabledReason : it.hint}</span>
                  </span>
                ) : <span className={cn(it.tone === 'destructive' && 'text-danger-700')}>{it.label}</span>}
              </RM.Item>
            </div>
          })}
          {footer && <>
            <RM.Separator className="my-1 h-px bg-neutral-100" />
            <p className="max-w-[16rem] px-2 py-1.5 text-xs text-neutral-600">{footer}</p>
          </>}
        </RM.Content>
      </RM.Portal>
    </RM.Root>
  )
}
