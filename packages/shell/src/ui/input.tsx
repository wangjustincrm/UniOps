import React from 'react'
import { cn } from '../lib/cn'

/** Shared look of every text-like control (input, select, textarea). */
export const controlBase =
  'w-full rounded-lg border bg-surface text-sm text-fg placeholder:text-fg-faint ' +
  'transition-colors duration-150 focus:outline-none focus:border-accent focus:shadow-focus ' +
  'disabled:cursor-not-allowed disabled:bg-surface-sunken disabled:text-fg-muted ' +
  // Grey only for a read-only input / textarea: buttons and selects also match :read-only.
  '[&:is(input,textarea):read-only]:bg-surface-subtle'

const controlSize = { sm: 'h-8 px-2.5 text-xs', md: 'h-10 px-3' } as const

/** Frame colour for a control's state. error wins over warning. */
export function controlTone(error?: boolean, warning?: boolean) {
  return error ? 'border-danger-solid bg-danger-soft' : warning ? 'border-warning-line bg-warning-soft' : 'border-line'
}

export function controlClass(error?: boolean, size: keyof typeof controlSize = 'md', warning?: boolean) {
  return cn(controlBase, controlSize[size], controlTone(error, warning))
}

export interface InputProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'size'> {
  error?: boolean
  /** Needs attention but is not wrong (over budget, over-receipt reason). error wins. */
  warning?: boolean
  /** sm for filters / table cells, md (default) for forms. */
  inputSize?: keyof typeof controlSize
  /** No border, fill or padding — for an input inside a composite control
   *  (search box in a picker) whose container draws the frame. */
  bare?: boolean
  /** A pre-filled default the user usually replaces (a suggested code, an
   *  address copied from the PO): clicking or tabbing into the field selects
   *  all of it, so typing replaces it instead of adding to it (ISS-0452 D). */
  selectOnFocus?: boolean
}

/** ISS-0447 A2: the least width of a date / month / time field, so its whole
 *  value and the picker icon always show ("December 2026" was cut to
 *  "December 202" in a w-36 month field). Set as an inline style, so no page
 *  class (w-28, max-w-…, min-w-0) can make the field narrower; a wider class
 *  still wins. */
export const DATE_FIELD_MIN_WIDTH: Partial<Record<string, string>> = {
  date: '9rem',
  month: '10.5rem',
  week: '10.5rem',
  time: '7.5rem',
  'datetime-local': '13rem',
}

/** Least width of a Select unless it is `narrow` (inline style: a page class
 *  cannot make it smaller; a wider class still wins). */
export const SELECT_MIN_WIDTH = '10rem'
export function selectWrapStyle(narrow?: boolean): React.CSSProperties | undefined {
  return narrow ? undefined : { minWidth: SELECT_MIN_WIDTH }
}

export const Input = React.forwardRef<HTMLInputElement, InputProps>(
  ({ className, error, warning, inputSize = 'md', bare, style, selectOnFocus, onFocus, onMouseDown, onMouseUp, ...props }, ref) => {
    const least = bare ? undefined : DATE_FIELD_MIN_WIDTH[props.type ?? '']
    // A click focuses, then its mouseup places the caret and drops the
    // selection: keep the selection made on focus for the mouseup of the
    // click that focused the field (a later click places the caret as usual).
    const clickFocus = React.useRef(false)
    return (
      <input
        className={cn(
          bare ? 'w-full bg-transparent text-sm text-fg placeholder:text-fg-faint focus:outline-none' : controlClass(error, inputSize, warning),
          className,
        )}
        style={least ? { ...style, minWidth: least } : style}
        aria-invalid={error || undefined}
        ref={ref}
        onMouseDown={(e) => {
          clickFocus.current = !!selectOnFocus && document.activeElement !== e.currentTarget
          onMouseDown?.(e)
        }}
        onFocus={(e) => {
          if (selectOnFocus) e.currentTarget.select()
          onFocus?.(e)
        }}
        onMouseUp={(e) => {
          if (clickFocus.current) { clickFocus.current = false; e.preventDefault() }
          onMouseUp?.(e)
        }}
        {...props}
      />
    )
  }
)
Input.displayName = 'Input'
