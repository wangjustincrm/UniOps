// F5 `PickerDialog` and `RefPicker` (FE §4.1.6, A-6): choosing a record uses a placement of the resource's own list, so
// its columns, search, sort and paging are never written a second time. The dialog's list is a fresh instance on every
// open; the chosen value belongs to the caller.
import { useId, useState, type Attributes, type Ref } from 'react'

import { useT } from '../i18n/messages'
import { Button, Dialog, RequiredMark } from '../ui'
import { ListView, rowKey, type ListViewProps } from './ListView'
import type { FixedProps, ListPlacement } from './placement'

interface PickerDialogBase<TRecord, P extends string> {
  readonly placement: ListPlacement<TRecord, P>
  readonly title: string
  readonly isOpen: boolean
  readonly onOpenChange: (open: boolean) => void
  readonly selectedKey?: string | null
  readonly onPick: (row: TRecord) => void
}
export type PickerDialogProps<TRecord, P extends string = never> = PickerDialogBase<TRecord, P> & FixedProps<P>

/** Single selection: choosing a row (click, or Enter/Space on it) picks it and closes. Multi selection is a later step. */
export function PickerDialog<TRecord, P extends string = never>(p: PickerDialogProps<TRecord, P>) {
  const t = useT()
  const { placement, fixed, title, isOpen, onOpenChange, selectedKey, onPick } = p
  // TypeScript cannot rebuild the conditional `fixed` member from its parts; the caller's props were checked as a whole
  const list = { placement, fixed, label: title, selectedKey, autoFocusSearch: true,
    onSelect: (row: TRecord) => { onPick(row); onOpenChange(false) } } as unknown as Attributes & ListViewProps<TRecord, P>
  return (
    <Dialog title={title} isOpen={isOpen} onOpenChange={onOpenChange} size="wide">
      <ListView<TRecord, P> {...list} />
      <div className="form-actions">
        <Button variant="secondary" onPress={() => onOpenChange(false)}>{t('platform.form.cancel')}</Button>
      </div>
    </Dialog>
  )
}

/** A reference as a form holds it: the key, and the label to show for it. */
export interface RefValue {
  readonly id: string
  readonly label: string | null
}

interface RefPickerBase<TRecord, P extends string> {
  readonly placement: ListPlacement<TRecord, P>
  readonly label: string
  readonly value: RefValue | null
  readonly onChange: (value: RefValue | null) => void
  readonly isRequired?: boolean
  readonly isDisabled?: boolean
  /** In a form: what is wrong, and where focus goes to correct it. Without `error` no line is reserved for one. */
  readonly error?: string | null
  readonly inputRef?: Ref<HTMLButtonElement>
  readonly onBlur?: () => void
}
export type RefPickerProps<TRecord, P extends string = never> = RefPickerBase<TRecord, P> & FixedProps<P>

export function RefPicker<TRecord, P extends string = never>(p: RefPickerProps<TRecord, P>) {
  const t = useT()
  const id = useId()
  const [open, setOpen] = useState(false)
  const { placement, fixed, label, value, onChange, isRequired, isDisabled, error, inputRef, onBlur } = p
  const titleField = placement.list.resource.titleField
  const dialog = { placement, fixed, title: label, isOpen: open, onOpenChange: setOpen, selectedKey: value?.id ?? null,
    onPick: (row: TRecord) => {
      const text = titleField ? (row as Record<string, unknown>)[titleField] : null
      onChange({ id: rowKey(row), label: text === null || text === undefined ? null : String(text) })
    } } as unknown as Attributes & PickerDialogProps<TRecord, P>
  return (
    <div role="group" aria-labelledby={`${id}-label`} className="field ref-picker">
      <span id={`${id}-label`} className="field-label">{label}{isRequired ? <RequiredMark text={t('platform.form.required')} /> : null}</span>
      <div className="ref-picker-row">
        <span id={`${id}-value`} className="ref-picker-value">{value ? value.label ?? value.id : t('platform.picker.none')}</span>
        {/* two pickers on one page: each button is named with its own field */}
        <Button id={`${id}-choose`} variant="secondary" aria-labelledby={`${id}-choose ${id}-label`}
          aria-describedby={error ? `${id}-value ${id}-error` : `${id}-value`} ref={inputRef} onBlur={onBlur} isDisabled={isDisabled} onPress={() => setOpen(true)}>{t('platform.picker.choose')}</Button>
        {value && !isRequired && !isDisabled ? (
          <Button id={`${id}-clear`} variant="secondary" aria-labelledby={`${id}-clear ${id}-label`}
            onPress={() => onChange(null)}>{t('platform.picker.clear')}</Button>
        ) : null}
      </div>
      {error !== undefined ? <div className="field-error-slot">{error ? <span id={`${id}-error`} className="field-error">{error}</span> : null}</div> : null}
      <PickerDialog<TRecord, P> {...dialog} />
    </div>
  )
}
