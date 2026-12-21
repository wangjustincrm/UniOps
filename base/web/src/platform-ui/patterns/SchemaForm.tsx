import { useReportUnsaved } from '../primitives/unsaved'
import { ChangedElsewhere, SaveAgain } from './ChangedElsewhere'
import { useEditVersion, whatChanged } from './editVersion'
import type { WithheldSince } from './withheldChange'
import { useId, useContext, useMemo, useState, type ReactNode } from 'react'
import { Controller, useForm, useWatch, type FieldValues, type Resolver, type UseFormReturn } from 'react-hook-form'
import type { z } from 'zod'
import { Autocomplete } from '../primitives/Autocomplete'
import { Checkbox } from '../primitives/Checkbox'
import { MultiChoice } from '../primitives/MultiChoice'
import { DayChips, PresetNumber, Segmented } from '../primitives/ChoiceControls'
import type { ComboOption } from '../primitives/Combobox'
import { DateInput, DateTimeInput, NumberInput, Textarea } from '../primitives/FieldInputs'
import { FilePicker } from '../primitives/FilePicker'
import { fileProblem, sizeText } from './fileField'
import { Select } from '../primitives/Select'
import { TagInput } from '../primitives/TagInput'
import { Button, FormField, Input } from '../primitives/shell'
import { ErrorMessage } from './ErrorMessage'
import { useAfterAction, useReadAgain, type ActionOptions } from './useAction'
import { ReadOnlyContext } from './recordNav'
import { isStale } from '../resource/businessError'
import { applyServerError, editable, emptyToNull, hiddenFields, notShown, prepare, resetAround, toInputs, withDefaultsWhenHidden } from './formValues'
import { Section } from './Section'
import { zodResolver } from './zodResolver'
import { ActionBar } from '../primitives/Layout'
import { cn } from '../lib/cn'
import { formatDate, formatDateTime } from '../primitives/format'
import { DisabledReason } from '../help'
import { Lock } from 'lucide-react'

// Each type has its control: select → Select, checkbox → Checkbox, number →
// NumberInput, date → DateInput ("YYYY-MM-DD", a string), textarea →
// Textarea, reference → Autocomplete over `loadOptions` (a code of another
// record, e.g. an item or a partner), multiselect → CheckboxList over
// `options` (an array of values), segmented → Segmented over a few short
// `options`, days → DayChips (an array of values; `options` default to the week),
// presets → PresetNumber (a number: a few usual `options`, or Custom), note → a
// line computed from the values (`note`; no value of its own), tags → TagInput (an array of
// typed values, e.g. addresses; what is typed and not yet added is added when the box loses focus).
export type FieldType = 'text' | 'email' | 'number' | 'textarea' | 'checkbox' | 'select' | 'date' | 'reference' | 'multiselect' | 'segmented' | 'days'
  | 'presets' | 'note' | 'tags' | 'datetime' | 'file'

export interface FieldSpec {
  name: string
  label: string
  type?: FieldType
  options?: { value: string; label: string }[]
  /** The options when they depend on the other values (instead of `options`). */
  optionsFor?: (values: FieldValues) => { value: string; label: string }[]
  /** reference fields: the options for what was typed. */
  loadOptions?: (query: string) => Promise<ComboOption[]>
  required?: boolean
  /** What one value is, in a message: "Enter an email address" (default: the label, in lower case). */
  noun?: string
  /** A required field left empty says this instead ("Choose what the rule waits for"). */
  emptyMessage?: string
  /** Under the field; a function when it depends on the values. */
  hint?: string | ((values: FieldValues) => string)
  /** A select with one starts empty showing it, and offers no "—" to choose nothing again. */
  placeholder?: string
  /** Shown but not editable (e.g. a code that is immutable after creation). */
  readOnly?: boolean
  /** With `readOnly`: why this person may not change it (field access: it names the role), behind a lock beside the
   *  value (DisabledReason: hover, focus or tap). */
  readOnlyReason?: string
  /** The titled group it is in (in the order the groups first appear). */
  section?: string
  /** In the collapsed "Advanced" group of its section (it opens by itself on an error). */
  advanced?: boolean
  /** Whether it applies to these values. When not, it is neither shown nor
   *  validated, and its value is not sent; what was typed comes back if it
   *  applies again. */
  showWhen?: (values: FieldValues) => boolean
  /** With `showWhen`: a value the server needs whether or not it is shown, sent at its starting value. */
  alwaysSent?: boolean
  /** select / segmented: the value is a number (an id), null for none — the form takes and gives
   *  numbers, so a page never converts to and from the option's text. */
  numeric?: boolean
  /** type note: the line, from the current values. */
  note?: (values: FieldValues) => ReactNode
  /** type file: the types offered (as an input's accept: ".csv,.xlsx") and the largest size, both checked before
   *  submit with the reason on the field. The value handed to onSubmit is the File; the caller sends it. */
  accept?: string
  maxBytes?: number
}

/** A file field: choose (keyboard reachable), its name and size, × to clear. */
function FileField({ id, value, onChange, accept, label, disabled, invalid }: {
  id: string; value: unknown; onChange: (f: File | null) => void; accept?: string; label: string; disabled?: boolean; invalid?: boolean
}) {
  const file = value instanceof File ? value : null
  return (
    <div id={id} className="flex flex-wrap items-center gap-2" aria-invalid={invalid || undefined}>
      <FilePicker label={label} accept={accept} onFile={onChange} disabled={disabled}>{file ? 'Choose another file' : 'Choose a file'}</FilePicker>
      <span className="min-w-0 break-all text-sm text-neutral-700">{file ? `${file.name} · ${sizeText(file.size)}` : 'No file chosen'}</span>
      {file && !disabled && (
        <Button type="button" variant="ghost" size="sm" aria-label={`Clear ${label}`} onClick={() => onChange(null)}>×</Button>
      )}
    </div>
  )
}

export interface SchemaFormProps {
  schema: z.ZodType<FieldValues, FieldValues>
  fields: FieldSpec[]
  defaultValues: Record<string, unknown>
  /** With `changesOnly`, `values` holds only the fields the user changed, so
   *  an update never touches the rest; a cleared optional field is sent as
   *  null (which clears it on the server). */
  onSubmit: (values: Record<string, unknown>, edit: { version: number | undefined }) => unknown | Promise<unknown>
  /** A versioned record's version: kept from when the edit started and handed to onSubmit; a newer
   *  one arriving is taken when nothing is typed, else said (useEditVersion). */
  version?: number
  /** Lets a newer version that changed none of the fields this form edits be taken around what is typed: says whether
   *  something kept from this person may have changed (useWithheldSince; CrudPage gives it). */
  withheldSince?: WithheldSince
  changesOnly?: boolean
  submitLabel?: string
  onCancel?: () => void
  errorMessages?: Record<string, string>
  /** Field names in the server's messages → the words this form uses. */
  fieldLabels?: Record<string, string>
  /** View only: every field disabled, no submit (a reader's view of a record). */
  readOnly?: boolean
  /** A second way to submit the same values (e.g. "Confirm and send"), beside the main one. */
  alsoSubmit?: { label: string; onSubmit: SchemaFormProps['onSubmit'] }
  /** After it saved, as an action button: what to say (the status row), what to read again, what then
   *  (e.g. close the dialog). Nothing is read again unless named. */
  done?: ActionOptions['done']
  invalidates?: ActionOptions['invalidates']
  after?: ActionOptions['after']
}

/** A config form generated from a zod schema and a field list. Config forms
 *  only — order screens are hand-built.
 *
 *  Before validation, an empty number or select is null (a cleared optional
 *  number is null, never 0; a blank optional select is accepted) and a number
 *  input's text becomes a number. */
export function SchemaForm({
  schema, fields, defaultValues, onSubmit, changesOnly, submitLabel = 'Save', onCancel, errorMessages, fieldLabels, readOnly: ownReadOnly, version, withheldSince, alsoSubmit,
  done, invalidates, after,
}: SchemaFormProps) {
  // The record is open in its own tab: this copy (a list's sheet) shows its form read-only (RecordSheet says where to change it).
  const readOnlyHere = useContext(ReadOnlyContext) !== null
  const readOnly = ownReadOnly || readOnlyHere
  const afterAction = useAfterAction()
  const readAgain = useReadAgain()
  const resolver = useMemo<Resolver<FieldValues>>(() => {
    const inner = zodResolver(schema, (v) => hiddenFields(fields, v))
    const start = toInputs(defaultValues, fields)
    return (values, ctx, opts) => inner(prepare(withDefaultsWhenHidden(values, fields, start), fields), ctx, opts)
  }, [schema, fields, defaultValues])
  const form = useForm<FieldValues>({
    resolver,
    defaultValues: toInputs(defaultValues, fields),
  })
  const [error, setError] = useState<unknown>(null)
  const { errors, isSubmitting, dirtyFields, isDirty } = form.formState
  useReportUnsaved(isDirty)
  const theirs = (of: FieldSpec[]) => {
    const now = toInputs(defaultValues, fields)
    return whatChanged(of.map((f) => ({ label: f.label, before: form.formState.defaultValues?.[f.name], now: now[f.name] })))
  }
  const [again, setAgain] = useState(false)  // a save was refused, and the form then took the new version by itself
  const edit = useEditVersion(version, isDirty, {
    editedChanged: () => theirs(editable(fields)), withheldSince,
    reload: (keepTyped) => {
      resetAround(form, toInputs(defaultValues, fields), keepTyped ? Object.keys(dirtyFields) : [])
      if (isStale(error)) { setError(null); setAgain(keepTyped) }
    },
  })

  const submitWith = (send: SchemaFormProps['onSubmit']) => form.handleSubmit(async (values) => {
    setError(null)
    setAgain(false)
    const off = notShown(fields, form.getValues())
    // A file of the wrong type or too large: said on its field, nothing sent.
    let refused = false
    for (const f of fields.filter((x) => x.type === 'file' && !off.includes(x.name))) {
      const why = fileProblem(f, values[f.name])
      if (why) { form.setError(f.name, { message: why }); refused = true }
    }
    if (refused) return
    const out = changesOnly
      ? Object.fromEntries(Object.keys(dirtyFields).filter((k) => !off.includes(k)).map((k) => [k, emptyToNull(values[k])]))
      : Object.fromEntries(Object.entries(values).map(([k, v]) => [k, emptyToNull(v)]))
    try {
      const saved = await send(out, { version: edit.seen })
      // What was saved is the form's new starting point: not "unsaved", and a later change of the
      // record (our own new version) is no edit elsewhere (user 2026-11-12: "Discard your changes?"
      // and "Someone else changed" right after a save).
      // (A form closed by its onSubmit is gone: these then change nothing.)
      form.reset(form.getValues())
      const v = (saved as { version?: unknown } | null | undefined)?.version
      if (typeof v === 'number') edit.adopt(v)
      if (done || invalidates || after) await afterAction(saved, { done, invalidates, refreshes: false, after })
    } catch (e) {
      // A refusal names its field (details.field), or several
      // (details.errors: [{field, message}] for a request the server's
      // schema refused); each message goes next to its input.
      // A field not on screen cannot show it: then it is said under the form.
      // The record had moved: it is read again, what was typed stays, and ChangedElsewhere says what changed.
      readAgain(e, invalidates)
      if (!applyServerError(form, fields.filter((f) => !off.includes(f.name)), e, errorMessages, fieldLabels)) setError(e)
    }
  })
  const submit = submitWith(onSubmit)

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4">
      {edit.changedElsewhere && <ChangedElsewhere onReload={edit.takeTheirs} changed={theirs(fields)} />}
      {again && !edit.changedElsewhere && <SaveAgain />}
      <SchemaFields form={form} fields={fields} readOnly={readOnly} />
      {typeof errors.root?.message === 'string' && (
        <p role="alert" className="text-sm text-danger-700">{errors.root.message}</p>
      )}
      <ErrorMessage error={error} messages={errorMessages} fieldLabels={fieldLabels} />
      <ActionBar>
        {onCancel && (
          <Button type="button" variant="secondary" onClick={onCancel} disabled={isSubmitting}>{readOnly ? 'Close' : 'Cancel'}</Button>
        )}
        {!readOnly && alsoSubmit && (
          <Button type="button" variant="secondary" disabled={isSubmitting} onClick={(e) => submitWith(alsoSubmit.onSubmit)(e)}>{alsoSubmit.label}</Button>
        )}
        {!readOnly && <Button type="submit" disabled={isSubmitting}>{isSubmitting ? 'Saving…' : submitLabel}</Button>}
      </ActionBar>
    </form>
  )
}

/** The collapsed part of a group; it opens by itself when a field in it has an error. */
function Advanced({ failed, children }: { failed: boolean; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <details open={open || failed} onToggle={(e) => setOpen(e.currentTarget.open)} className="flex flex-col">
      <summary className="cursor-pointer text-sm font-medium text-neutral-600">Advanced</summary>
      <div className="mt-3 flex flex-col gap-4">{children}</div>
    </details>
  )
}

/** The field types a read-only form shows as text (a reference and a file keep their control: it knows the label). */
const READS_AS_TEXT = new Set<string>(['text', 'email', 'number', 'textarea', 'checkbox', 'select', 'date', 'datetime', 'multiselect',
  'segmented', 'presets', 'days', 'tags'])

/** A field's value in words: an option's label, Yes / No, a date as it is typed (never through Date), a list joined. */
export function readText(f: FieldSpec, v: unknown): string {
  const label = (x: unknown) => f.options?.find((o) => String(o.value) === String(x))?.label ?? String(x)
  if (f.type === 'checkbox') return v ? 'Yes' : 'No'
  if (v === null || v === undefined || v === '') return ''
  if (Array.isArray(v)) return v.map(label).join(', ')
  if (f.type === 'datetime') return formatDateTime(String(v))
  if (f.type === 'date') return formatDate(String(v))
  if (f.options) return label(v)
  return String(v)
}

/** A read-only value: text a person reads (and copies), labelled by its field (an <output> is labelable). */
function ReadValue({ id, text, multiline }: { id: string; text: string; multiline?: boolean }) {
  return (
    <output id={id} data-read-only-value
      className={cn('block min-h-9 break-words py-2 text-sm text-neutral-900', multiline && 'whitespace-pre-wrap')}>
      {text || <span className="text-neutral-600">—</span>}
    </output>
  )
}

/** The fields of a SchemaForm on a react-hook-form form — also the header of
 *  a MasterDetailForm. Each FieldSpec type has its primitive (see FieldType);
 *  those with a `section` are grouped under its title, `advanced` ones collapsed,
 *  and one whose `showWhen` says no is left out. */
export function SchemaFields({ form, fields, readOnly }: {
  form: UseFormReturn<FieldValues>; fields: FieldSpec[]; readOnly?: boolean
}) {
  const own = useId()  // two forms on one page: a label names its own form's field
  const { errors } = form.formState
  const values = useWatch({ control: form.control })
  const hidden = notShown(fields, values)
  const shown = fields.filter((f) => !hidden.includes(f.name))
  const renderFields = (group: FieldSpec[]) => (
    <>
      {group.map((spec) => {
        const f = spec.optionsFor ? { ...spec, options: spec.optionsFor(values) } : spec
        if (f.type === 'note') return <p key={f.name} className="text-sm font-medium text-neutral-700">{f.note?.(values)}</p>
        const id = `${own}-${f.name}`
        const err = emptyOrInvalid(f, values[f.name], errorOf(errors[f.name]))
        const common = { id, disabled: readOnly || f.readOnly, 'aria-invalid': err ? true : undefined,
          // the visible "*" is not read out; the control says it (UX round 4 L4)
          'aria-required': f.required && !(readOnly || f.readOnly) ? true : undefined }
        let control
        if (common.disabled && READS_AS_TEXT.has(f.type ?? 'text')) {
          // Read-only: the value as text in the normal text colour (AA on white), not a grey disabled input (UX round 2 H4).
          control = <ReadValue id={id} text={readText(f, values[f.name])} multiline={f.type === 'textarea'} />
        } else if (f.type === 'checkbox') {
          control = (
            <Controller control={form.control} name={f.name} render={({ field }) => (
              <Checkbox id={id} checked={!!field.value} onCheckedChange={field.onChange} onBlur={field.onBlur}
                disabled={common.disabled} aria-invalid={common['aria-invalid']} />
            )} />
          )
        } else if (f.type === 'multiselect') {
          control = (
            <Controller control={form.control} name={f.name} render={({ field }) => (
              <MultiChoice label={f.label} options={f.options ?? []} values={Array.isArray(field.value) ? field.value : []}
                onChange={field.onChange} loadOptions={f.loadOptions} placeholder={f.placeholder} disabled={common.disabled} />
            )} />
          )
        } else if (f.type === 'tags') {
          control = (
            <Controller control={form.control} name={f.name} render={({ field }) => (
              <TagsControl label={f.label} values={Array.isArray(field.value) ? field.value : []} onChange={field.onChange}
                disabled={common.disabled} />
            )} />
          )
        } else if (f.type === 'segmented') {
          control = (
            <Controller control={form.control} name={f.name} render={({ field }) => (
              <Segmented id={id} value={field.value || null} onChange={field.onChange} onBlur={field.onBlur} options={f.options ?? []}
                disabled={common.disabled} aria-label={f.label} aria-invalid={common['aria-invalid']} />
            )} />
          )
        } else if (f.type === 'presets') {
          control = (
            <Controller control={form.control} name={f.name} render={({ field }) => (
              <PresetNumber id={id} value={field.value} onChange={field.onChange} onBlur={field.onBlur} options={f.options ?? []}
                disabled={common.disabled} aria-label={f.label} aria-invalid={common['aria-invalid']} />
            )} />
          )
        } else if (f.type === 'days') {
          control = (
            <Controller control={form.control} name={f.name} render={({ field }) => (
              <DayChips values={Array.isArray(field.value) ? field.value : []} onChange={field.onChange} options={f.options}
                disabled={common.disabled} aria-label={f.label} />
            )} />
          )
        } else if (f.type === 'select') {
          control = (
            <Controller control={form.control} name={f.name} render={({ field }) => (
              <Select id={id} value={field.value || null} onChange={(v) => field.onChange(v ?? '')} onBlur={field.onBlur}
                options={f.options ?? []} emptyLabel={f.placeholder ? undefined : '—'} placeholder={f.placeholder ?? '—'} disabled={common.disabled}
                aria-invalid={common['aria-invalid']} />
            )} />
          )
        } else if (f.type === 'reference') {
          control = (
            <Controller control={form.control} name={f.name} render={({ field }) => (
              <Autocomplete id={id} value={field.value || null} onChange={(v) => field.onChange(v ?? '')} onBlur={field.onBlur}
                loadOptions={f.loadOptions ?? (async () => [])} placeholder={f.placeholder} disabled={common.disabled}
                aria-label={f.label} aria-invalid={common['aria-invalid']} />
            )} />
          )
        } else if (f.type === 'datetime') {
          control = (
            <Controller control={form.control} name={f.name} render={({ field }) => (
              <DateTimeInput id={id} value={field.value || null} onChange={(v) => field.onChange(v ?? '')} onBlur={field.onBlur}
                disabled={common.disabled} aria-label={f.label} aria-invalid={common['aria-invalid']} />
            )} />
          )
        } else if (f.type === 'file') {
          control = (
            <Controller control={form.control} name={f.name} render={({ field }) => (
              <FileField id={id} value={field.value} onChange={(v) => { field.onChange(v); form.clearErrors(f.name) }} accept={f.accept}
                label={f.label} disabled={common.disabled} invalid={common['aria-invalid']} />
            )} />
          )
        } else if (f.type === 'textarea') {
          control = <Textarea {...common} {...form.register(f.name)} placeholder={f.placeholder} />
        } else if (f.type === 'number') {
          control = <NumberInput {...common} placeholder={f.placeholder} {...form.register(f.name)} />
        } else if (f.type === 'date') {
          control = <DateInput {...common} {...form.register(f.name)} />
        } else if (f.type === 'email') {
          control = <Input {...common} type="email" placeholder={f.placeholder} {...form.register(f.name)} />
        } else {
          control = <Input {...common} placeholder={f.placeholder} {...form.register(f.name)} />
        }
        if (common.disabled && f.readOnlyReason) {
          control = (
            <div className="flex items-start gap-1">
              <div className="min-w-0 flex-1">{control}</div>
              <DisabledReason hint title="Read only" reason={f.readOnlyReason}>
                <button type="button" aria-label={`${f.label}: why read only`}
                  className="mt-2 inline-flex shrink-0 items-center rounded p-0.5 text-neutral-600 hover:bg-neutral-100">
                  <Lock aria-hidden className="h-4 w-4" />
                </button>
              </DisabledReason>
            </div>
          )
        }
        return (
          <FormField key={f.name} label={f.label} htmlFor={id} required={f.required && !common.disabled} hint={typeof f.hint === 'function' ? f.hint(values) : f.hint} error={typeof err === 'string' ? err : undefined}>
            {control}
          </FormField>
        )
      })}
    </>
  )
  const body = (group: FieldSpec[]) => {
    const advanced = group.filter((f) => f.advanced)
    return (
      <>
        {renderFields(group.filter((f) => !f.advanced))}
        {advanced.length > 0 && <Advanced failed={advanced.some((f) => errors[f.name])}>{renderFields(advanced)}</Advanced>}
      </>
    )
  }
  if (!fields.some((f) => f.section)) return body(shown)
  const titles = [...new Set(shown.map((f) => f.section))]
  return (
    <>
      {titles.map((t) => {
        const group = shown.filter((f) => f.section === t)
        return t ? <Section key={t} title={t} className="gap-4">{body(group)}</Section> : <div key="" className="flex flex-col gap-4">{body(group)}</div>
      })}
    </>
  )
}


/** TagInput in a form: the typed value that was not added yet is added when focus leaves the box (Save too). */
function TagsControl({ label, values, onChange, disabled }: {
  label: string; values: string[]; onChange: (v: string[]) => void; disabled?: boolean
}) {
  const [draft, setDraft] = useState('')
  if (disabled) return <p className="text-sm text-neutral-700">{values.length ? values.join(', ') : '—'}</p>
  return (
    <div onBlur={(e) => {
      if (e.currentTarget.contains(e.relatedTarget as Node | null)) return
      const v = draft.trim()
      if (v && !values.includes(v)) onChange([...values, v])
      if (v) setDraft('')
    }}>
      <TagInput label={label} values={values} onChange={onChange} draft={draft} onDraftChange={setDraft} />
    </div>
  )
}


const CHOSEN: ReadonlySet<FieldType> = new Set<FieldType>(['select', 'reference', 'multiselect', 'segmented', 'days', 'presets', 'date', 'datetime', 'file'])

/** A required field left empty says so in one generic way, whatever the schema's message ("Enter an email address",
 *  "Choose a status"); a value that is there but wrong keeps the schema's message (UX round 4 M5). */
export function emptyOrInvalid(f: FieldSpec, value: unknown, message: string | undefined): string | undefined {
  if (!message || !f.required) return message
  const empty = value === undefined || value === null || (typeof value === 'string' && !value.trim()) || (Array.isArray(value) && !value.length)
  if (!empty) return message
  if (f.emptyMessage) return f.emptyMessage
  const noun = f.noun ?? f.label.toLowerCase()
  return `${CHOSEN.has(f.type ?? 'text') ? 'Choose' : 'Enter'} ${/^[aeiou]/i.test(noun) ? 'an' : 'a'} ${noun}`
}

/** A field's message; for a list (tags, multiselect) the first of its items' messages. */
function errorOf(e: unknown): string | undefined {
  if (!e || typeof e !== 'object') return undefined
  const own = (e as { message?: unknown }).message
  if (typeof own === 'string' && own) return own
  const items = Array.isArray(e) ? e : Object.values(e as Record<string, unknown>)
  for (const x of items) {
    const m = x && typeof x === 'object' ? (x as { message?: unknown }).message : undefined
    if (typeof m === 'string' && m) return m
  }
  return undefined
}
