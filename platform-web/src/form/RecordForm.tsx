// F1 `defineForm` + F5 `RecordForm` (FE §4.4): one form, written once, placed on a page or in a dialog.
//
// Placement settings are the only difference between places (D0-7 criterion): `fixed`, `onSaved`, `onCancel`,
// `autoFocus`. Focus, validation, error mapping and submit logic live here and never vary by placement.
//
// - Limits come from the generated definition (the request schema's `maxLength`/`pattern`, `required`, and the
//   field's `nullable`); the server enforces the same limits and its field errors land on the same fields.
// - Update sends `version` (the one the form read) and only the fields the user changed (contract §7.2).
// - One request per submit: the button is disabled while the request runs.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Controller, useForm } from 'react-hook-form'

import type { FieldKind, ResourceDef } from '../defs/types'
import { useT } from '../i18n/messages'
import { ApiProblem, ClientRefusal, type SendOptions } from '../transport/send'
import { Button, Notice, TextField } from '../ui'
import { recordKeys } from '../list/keys'

const TEXT_KINDS: readonly FieldKind[] = ['TEXT', 'CODE']

export interface FormApi<TRecord> {
  readonly create?: (body: never, options?: SendOptions) => Promise<TRecord>
  readonly update?: (id: never, body: never, options?: SendOptions) => Promise<TRecord>
}

export interface FormDef<TRecord> {
  readonly resource: ResourceDef<TRecord>
  readonly api: FormApi<TRecord>
  readonly fields: readonly string[]
}

/** The form's differences from the resource's defaults: which fields, in which order. */
export function defineForm<TRecord>(resource: ResourceDef<TRecord>, api: FormApi<TRecord>,
  options: { fields?: readonly string[] } = {}): FormDef<TRecord> {
  const fields = options.fields ?? Object.values(resource.fields).filter((f) => f.form).map((f) => f.name)
  for (const name of fields) {
    const f = resource.fields[name]
    if (!f) throw new Error(`form.field_unknown: ${resource.key}.${name}`)
    if (!TEXT_KINDS.includes(f.kind)) throw new Error(`form.kind_unsupported: ${resource.key}.${name} (${f.kind})`)
  }
  return { resource, api, fields }
}

type Values = Record<string, string>
interface Rec { readonly id: string | number; readonly version?: number; readonly [k: string]: unknown }

export interface RecordFormProps<TRecord> {
  readonly form: FormDef<TRecord>
  readonly mode: 'create' | 'update'
  readonly record?: TRecord
  /** Create only: members every create from this place sends and the user does not see (the parent's key). */
  readonly fixed?: Readonly<Record<string, unknown>>
  readonly onSaved: (record: TRecord) => void
  readonly onCancel?: () => void
  readonly autoFocus?: boolean
}

export function RecordForm<TRecord>({ form, mode, record, fixed, onSaved, onCancel, autoFocus }: RecordFormProps<TRecord>) {
  const t = useT()
  const qc = useQueryClient()
  const res = form.resource
  const limits = res.inputs[mode] ?? {}
  const fields = form.fields.filter((n) => res.fields[n].form?.on.includes(mode))
  for (const n of Object.keys(fixed ?? {})) {
    if (mode !== 'create' || !limits[n] || fields.includes(n)) throw new Error(`form.fixed_unknown: ${res.key}.${n} (${mode})`)
  }
  const current = record as unknown as Rec | undefined
  const initial: Values = Object.fromEntries(fields.map((n) => [n, String(current?.[n] ?? '')]))
  const { control, handleSubmit, setError, setFocus } = useForm<Values>({
    defaultValues: initial, mode: 'onSubmit', reValidateMode: 'onChange', shouldFocusError: true,
  })
  const [formError, setFormError] = useState<string | null>(null)

  const save = useMutation({
    mutationFn: async (values: Values): Promise<TRecord | null> => {
      if (mode === 'create') {
        const body = { ...Object.fromEntries(fields.map((n) => [n, values[n]])), ...fixed }
        return form.api.create!(body as never)
      }
      const changed = Object.fromEntries(fields.filter((n) => values[n] !== initial[n]).map((n) => [n, values[n]]))
      if (Object.keys(changed).length === 0) return null
      return form.api.update!(String(current!.id) as never, { version: current!.version, ...changed } as never)
    },
    onSuccess: (saved) => {
      if (saved === null) {
        setFormError(t('platform.form.nothing_changed'))
        return
      }
      const s = saved as unknown as Rec
      qc.setQueryData(recordKeys.get(res.key, String(s.id)), saved)
      void qc.invalidateQueries({ queryKey: recordKeys.lists(res.key) })
      onSaved(saved)
    },
    onError: (e) => {
      if (e instanceof ApiProblem) {
        const fieldErrors = e.errors.filter((er) => typeof er.loc[0] === 'string' && fields.includes(String(er.loc[0])))
        for (const er of fieldErrors) {
          setError(String(er.loc[0]), { type: 'server', message: t(`error.${er.code}`, stringParams(er.params)) })
        }
        if (fieldErrors.length) setFocus(String(fieldErrors[0].loc[0]))
        else setFormError(`${t(`error.${e.code}`)}${e.correlationId ? ` (${t('platform.reference')}: ${e.correlationId})` : ''}`)
      } else if (e instanceof ClientRefusal) {
        setFormError(t(`error.${e.code}`))
      } else {
        setFormError(t('error.client.network'))
      }
    },
  })

  const rules = (name: string) => {
    const meta = res.fields[name]
    const lim = limits[name]
    const required = Boolean(lim?.required) || !meta.nullable
    return {
      validate: (v: string) => {
        if (required && v.trim() === '') return t('error.field.required')
        if (lim?.maxLength !== undefined && v.length > lim.maxLength) return t('error.field.too_long', { max: lim.maxLength })
        if (lim?.pattern !== undefined && v !== '' && !new RegExp(lim.pattern).test(v)) return t(`error.field.pattern.${res.key}.${name}`)
        return true
      },
    }
  }

  return (
    <form noValidate className="record-form" onSubmit={(ev) => {
      setFormError(null)
      void handleSubmit((values) => save.mutate(values))(ev)
    }}>
      {formError ? <Notice tone="error">{formError}</Notice> : null}
      {fields.map((name, i) => (
        <Controller key={name} name={name} control={control} rules={rules(name)} render={({ field, fieldState }) => (
          <TextField name={name} label={t(res.fields[name].labelKey)} value={field.value} onChange={field.onChange}
            onBlur={field.onBlur} inputRef={field.ref} error={fieldState.error?.message}
            isRequired={Boolean(limits[name]?.required) || !res.fields[name].nullable}
            maxLength={limits[name]?.maxLength} autoFocus={autoFocus && i === 0} />
        )} />
      ))}
      <div className="form-actions">
        <Button type="submit" isDisabled={save.isPending}>{t(mode === 'create' ? 'platform.form.create' : 'platform.form.save')}</Button>
        {onCancel ? <Button variant="secondary" onPress={onCancel}>{t('platform.form.cancel')}</Button> : null}
      </div>
    </form>
  )
}

function stringParams(params: Readonly<Record<string, unknown>>): Record<string, string | number> {
  return Object.fromEntries(Object.entries(params).map(([k, v]) => [k, typeof v === 'number' ? v : String(v)]))
}
