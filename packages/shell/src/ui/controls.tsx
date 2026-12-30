import React from 'react'
import { ChevronDown, Search, X } from 'lucide-react'
import { cn } from '../lib/cn'
import { controlBase, controlClass, controlTone, selectWrapStyle } from './input'
import { ThemedSelect } from './select-themed'
import { IconButton } from './button'

export interface TextareaProps extends React.TextareaHTMLAttributes<HTMLTextAreaElement> {
  error?: boolean
  /** Needs attention but is not wrong. error wins. */
  warning?: boolean
}

export const Textarea = React.forwardRef<HTMLTextAreaElement, TextareaProps>(
  ({ className, error, warning, rows = 3, ...props }, ref) => (
    <textarea
      ref={ref}
      rows={rows}
      aria-invalid={error || undefined}
      className={cn(controlBase, 'min-h-20 px-3 py-2', controlTone(error, warning), className)}
      {...props}
    />
  )
)
Textarea.displayName = 'Textarea'

export interface SelectProps extends Omit<React.SelectHTMLAttributes<HTMLSelectElement>, 'size'> {
  error?: boolean
  /** Needs attention but is not wrong. error wins. */
  warning?: boolean
  selectSize?: 'sm' | 'md'
  /** ISS-0447 C2: a Select is never narrower than SELECT_MIN_WIDTH (10rem), so
   *  a value like "Bank Transfer" is not cut by a w-28 on the page. narrow
   *  drops that least width for a short fixed list (a page size, Yes / No)
   *  that needs less. */
  narrow?: boolean
}

export type SelectLook = 'native' | 'themed'
const SelectLookContext = React.createContext<SelectLook>('themed')

/**
 * ISS-0432: every Select opens the theme-coloured list (select-themed.tsx)
 * instead of the browser's, in every app. look="native" keeps the browser's
 * own list for a part of a page that needs it.
 */
export function SelectLookProvider({ look, children }: { look: SelectLook; children: React.ReactNode }) {
  return <SelectLookContext.Provider value={look}>{children}</SelectLookContext.Provider>
}

/** Phones and tablets keep the native picker, which suits a finger better. */
function coarsePointer(): boolean {
  return typeof window !== 'undefined' && !!window.matchMedia?.('(pointer: coarse)').matches
}

/** Select: the themed list, or native inside SelectLookProvider look="native". */
export const Select = React.forwardRef<HTMLSelectElement, SelectProps>((props, ref) => {
  const look = React.useContext(SelectLookContext)
  return look === 'themed' && !props.multiple && !coarsePointer()
    ? <ThemedSelect ref={ref} {...props} />
    : <NativeSelect ref={ref} {...props} />
})
Select.displayName = 'Select'

/** Native select (keyboard, mobile pickers and form posts all keep working). */
const NativeSelect = React.forwardRef<HTMLSelectElement, SelectProps>(
  ({ className, error, warning, selectSize = 'md', narrow, children, ...props }, ref) => (
    // className sizes/positions the wrapper (e.g. "w-40", "w-full"); the select
    // fills it. Without a width it sizes to its options like a native <select>
    // (and still stretches in a flex column), so a converted toolbar filter does
    // not suddenly span the whole row. Never narrower than SELECT_MIN_WIDTH
    // unless narrow.
    <div className={cn('relative inline-block align-middle', className)} style={selectWrapStyle(narrow)}>
      <select
        ref={ref}
        aria-invalid={error || undefined}
        className={cn(controlClass(error, selectSize, warning), 'appearance-none pr-8')}
        {...props}
      >
        {children}
      </select>
      <ChevronDown aria-hidden className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-fg-faint" />
    </div>
  )
)
NativeSelect.displayName = 'NativeSelect'

export interface SearchInputProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'size' | 'type'> {
  inputSize?: 'sm' | 'md'
  /** Shows the one clear (×) button while there is text; it calls this.
   *  Escape in the box clears it too. */
  onClear?: () => void
}

/**
 * Text input with a leading search icon. Placeholder should be short: "Search".
 * One clear button only (ISS-0455 A): the browser's own × of a type="search"
 * field is hidden, and `onClear` adds the Shell's — a page never draws a
 * second one over it.
 */
export const SearchInput = React.forwardRef<HTMLInputElement, SearchInputProps>(
  ({ className, inputSize = 'md', placeholder = 'Search', onClear, onKeyDown, ...props }, ref) => {
    const hasText = props.value != null ? String(props.value) !== '' : false
    const showClear = !!onClear && hasText && !props.disabled && !props.readOnly
    return (
      <div className={cn('relative', className)}>
        <Search aria-hidden className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-fg-faint" />
        <input ref={ref} type="search" placeholder={placeholder}
          className={cn(controlClass(false, inputSize), 'pl-8 [&::-webkit-search-cancel-button]:appearance-none [&::-webkit-search-decoration]:appearance-none', showClear && 'pr-8')}
          onKeyDown={(e) => {
            if (e.key === 'Escape' && showClear) { e.preventDefault(); e.stopPropagation(); onClear!() }
            onKeyDown?.(e)
          }}
          {...props} />
        {showClear && (
          <IconButton type="button" label="Clear search" variant="subtle" size="icon-xs"
            className="absolute right-1.5 top-1/2 -translate-y-1/2" onClick={onClear}
            icon={<X aria-hidden className="h-3.5 w-3.5" />} />
        )}
      </div>
    )
  }
)
SearchInput.displayName = 'SearchInput'

interface CheckProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'type'> {
  label?: React.ReactNode
  description?: React.ReactNode
}

const checkBase =
  'h-4 w-4 shrink-0 cursor-pointer border-line-strong text-accent accent-accent ' +
  'focus-visible:shadow-focus disabled:cursor-not-allowed disabled:opacity-50'

function withLabel(control: React.ReactNode, label: React.ReactNode, description: React.ReactNode, disabled?: boolean, className?: string) {
  if (!label) return control
  return (
    <label className={cn('inline-flex items-start gap-2 text-sm text-fg', disabled ? 'cursor-not-allowed opacity-60' : 'cursor-pointer', className)}>
      <span className="flex h-5 items-center">{control}</span>
      <span className="min-w-0">
        {label}
        {description && <span className="block text-xs text-fg-muted">{description}</span>}
      </span>
    </label>
  )
}

export const Checkbox = React.forwardRef<HTMLInputElement, CheckProps>(
  ({ label, description, className, ...props }, ref) =>
    <>{withLabel(<input ref={ref} type="checkbox" className={cn(checkBase, 'rounded', !label && className)} {...props} />, label, description, props.disabled, className)}</>
)
Checkbox.displayName = 'Checkbox'

export const Radio = React.forwardRef<HTMLInputElement, CheckProps>(
  ({ label, description, className, ...props }, ref) =>
    <>{withLabel(<input ref={ref} type="radio" className={cn(checkBase, 'rounded-full', !label && className)} {...props} />, label, description, props.disabled, className)}</>
)
Radio.displayName = 'Radio'

export interface SwitchProps extends Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, 'onChange' | 'type'> {
  checked: boolean
  /** Called with the new value. */
  onCheckedChange?: (next: boolean) => void
  size?: 'sm' | 'md'
}

/** On/off toggle (role="switch"). Settings rows, not form submits: always type="button". */
export const Switch = React.forwardRef<HTMLButtonElement, SwitchProps>(
  ({ checked, onCheckedChange, onClick, size = 'md', className, disabled, ...props }, ref) => (
    <button
      ref={ref}
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      onClick={(e) => { onClick?.(e); if (!e.defaultPrevented) onCheckedChange?.(!checked) }}
      className={cn(
        'relative shrink-0 rounded-full transition-colors focus-visible:outline-none focus-visible:shadow-focus',
        'disabled:cursor-not-allowed disabled:opacity-50',
        size === 'sm' ? 'h-5 w-9' : 'h-6 w-11',
        checked ? 'bg-accent' : 'bg-line-strong',
        className,
      )}
      {...props}
    >
      <span className={cn(
        'absolute left-0.5 top-0.5 rounded-full bg-surface shadow-xs transition-transform',
        size === 'sm' ? 'h-4 w-4' : 'h-5 w-5',
        checked && (size === 'sm' ? 'translate-x-4' : 'translate-x-5'),
      )} />
    </button>
  )
)
Switch.displayName = 'Switch'

/** File picker: hidden native input behind a styled trigger. A page that hides
 *  the input (className "sr-only" or "hidden") and opens it from its own button
 *  gets no width: a visually hidden input that is still "w-full" stretches past
 *  the page and adds a sideways scrollbar (ISS-0323). */
export const FileInput = React.forwardRef<HTMLInputElement, Omit<React.InputHTMLAttributes<HTMLInputElement>, 'type'>>(
  ({ className, ...props }, ref) => {
    const visuallyHidden = /(^|\s)(sr-only|hidden)(\s|$)/.test(className ?? '')
    return (
      <input
        ref={ref}
        type="file"
        className={cn(
          !visuallyHidden && 'block w-full',
          'text-sm text-fg-secondary file:mr-3 file:h-8 file:cursor-pointer file:rounded-lg file:border file:border-line',
          'file:bg-surface file:px-3 file:text-xs file:font-medium file:text-fg-secondary hover:file:bg-surface-subtle',
          className,
        )}
        {...props}
      />
    )
  }
)
FileInput.displayName = 'FileInput'

export interface PickerTriggerProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  error?: boolean
  pickerSize?: 'sm' | 'md'
  /** Shown in the muted colour when there is no value. */
  placeholder?: React.ReactNode
}

/** A button that looks like an input: opens a picker (ERP material, vendor …). */
export const PickerTrigger = React.forwardRef<HTMLButtonElement, PickerTriggerProps>(
  ({ className, error, pickerSize = 'md', placeholder, children, type = 'button', ...props }, ref) => (
    <button
      ref={ref}
      type={type}
      className={cn(controlClass(error, pickerSize), 'truncate text-left', className)}
      {...props}
    >
      {children || <span className="text-fg-faint">{placeholder}</span>}
    </button>
  )
)
PickerTrigger.displayName = 'PickerTrigger'
