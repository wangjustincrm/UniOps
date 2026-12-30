import React, { useId } from 'react'
import { cn } from '../lib/cn'
import { Label } from './label'
import { Input } from './input'
import { Textarea, Select, SearchInput } from './controls'
import { TimeInput } from './time-input'

interface FormFieldProps {
  label: React.ReactNode
  required?: boolean
  error?: string | null
  hint?: React.ReactNode
  className?: string
  children: React.ReactNode
  htmlFor?: string
}

/** Controls the label can point at by id without asking the page for one. */
const LINKABLE = new Set<unknown>([Input, TimeInput, Textarea, Select, SearchInput, 'input', 'select', 'textarea'])

/**
 * Label + control + hint/error, stacked. The standard way to lay out a field.
 *
 * Without `htmlFor`, a single Shell Input / Textarea / Select / SearchInput (or
 * a plain input / select / textarea) inside gets an id and the label points at
 * it, so clicking the label focuses the field and a screen reader reads the
 * label as the field's name (ISS-0350). Other children (pickers, groups) keep
 * their own labelling; pass `htmlFor` for them.
 */
export function FormField({ label, required, error, hint, className, children, htmlFor }: FormFieldProps) {
  const autoId = useId()
  let body = children
  let target = htmlFor
  if (!target && React.isValidElement(children) && LINKABLE.has(children.type)) {
    const own = (children.props as { id?: string }).id
    target = own ?? autoId
    if (!own) body = React.cloneElement(children as React.ReactElement<{ id?: string }>, { id: autoId })
  }
  return (
    <div className={cn('flex flex-col gap-1.5', className)}>
      <Label htmlFor={target} required={required}>{label}</Label>
      {body}
      {hint && !error && <p className="text-xs text-fg-muted">{hint}</p>}
      {error && <p className="text-xs text-danger-fg" role="alert">{error}</p>}
    </div>
  )
}
