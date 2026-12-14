// The filter bar (row 9a): one control per field the list offers, chosen by the field's kind and the operators the
// server publishes for it (contract §6.4). Numbers, dates and instants get "from" and "to" (>= and <=; an instant is
// filtered by whole business days); yes/no and choices get a list; text gets "is". Rules are applied together with
// Apply, so typing never sends a request per key. Nothing the server would refuse is sent: a value of the wrong form
// stays on screen with its error.
import { useState, type FormEvent } from 'react'

import type { FieldMeta, ResourceDef } from '../defs/types'
import { useT } from '../i18n/messages'
import { Button, ChoiceField, InputField } from '../ui'
import { controlsOf, RANGE, type FilterRule } from './state'

const NUMBER_TEXT = /^-?(0|[1-9][0-9]*)(\.[0-9]+)?$/

type Draft = Readonly<Record<string, string>>  // `<field>:<op>` → what is typed

function wire(meta: FieldMeta, text: string): { value?: unknown; error?: boolean } {
  if (text === '') return {}
  switch (meta.kind) {
    case 'INT': return /^-?[0-9]+$/.test(text) ? { value: Number(text) } : { error: true }
    case 'DECIMAL': case 'MONEY': case 'QTY': case 'PERCENT': return NUMBER_TEXT.test(text) ? { value: text } : { error: true }
    case 'INSTANT': return { value: { day: text } }
    case 'BOOL': return { value: text === 'true' }
    default: return { value: text }
  }
}

function shown(meta: FieldMeta, value: unknown): string {
  if (meta.kind === 'INSTANT') return (value as { day?: string }).day ?? ''
  return typeof value === 'boolean' ? String(value) : String(value ?? '')
}

export function FilterBar({ id, resource, fields, applied, onApply }: {
  readonly id: string; readonly resource: ResourceDef; readonly fields: readonly string[]
  readonly applied: readonly FilterRule[]; readonly onApply: (rules: readonly FilterRule[]) => void }) {
  const t = useT()
  const start = (): Draft => Object.fromEntries(applied.map((r) => [`${r.field}:${r.op}`, shown(resource.fields[r.field], r.value)]))
  const [draft, setDraft] = useState<Draft>(start)
  const [errors, setErrors] = useState<readonly string[]>([])
  const set = (key: string, v: string) => setDraft({ ...draft, [key]: v })
  function apply(e: FormEvent) {
    e.preventDefault()
    const rules: FilterRule[] = []
    const wrong: string[] = []
    for (const field of fields) {
      const meta = resource.fields[field]
      for (const { op } of controlsOf(meta)) {
        const key = `${field}:${op}`
        const { value, error } = wire(meta, draft[key] ?? '')
        if (error) wrong.push(key)
        else if (value !== undefined) rules.push({ field, op, value })
      }
    }
    setErrors(wrong)
    if (wrong.length === 0) onApply(rules)
  }
  function clear() {
    setDraft({})
    setErrors([])
    onApply([])
  }
  return (
    <form className="filter-bar" aria-label={t('platform.filter.title')} onSubmit={apply}>
      {fields.map((field) => {
        const meta = resource.fields[field]
        const label = t(meta.labelKey)
        const controls = controlsOf(meta)
        return (
          <fieldset key={field}>
            <legend>{label}</legend>
            {controls.map(({ op, slot }) => {
              const key = `${field}:${op}`
              const cid = `${id}-${field}-${slot}`
              const text = t(`platform.filter.${slot}`)
              if (meta.kind === 'BOOL' || meta.kind === 'ENUM') {
                const options = meta.kind === 'BOOL'
                  ? [{ value: 'true', label: t('platform.yes') }, { value: 'false', label: t('platform.no') }]
                  : (meta.enum ?? []).map((o) => ({ value: o.value, label: t(o.labelKey) }))
                return <ChoiceField key={key} id={cid} label={text} value={draft[key] ?? ''} onChange={(v) => set(key, v)}
                  options={[{ value: '', label: t('platform.filter.any') }, ...options]} />
              }
              return (
                <div key={key}>
                  <InputField id={cid} label={text} value={draft[key] ?? ''} onChange={(v) => set(key, v)}
                    type={meta.kind === 'INSTANT' || meta.kind === 'DATE' ? 'date' : 'text'}
                    inputMode={meta.kind === 'INT' ? 'numeric' : RANGE.has(meta.kind) ? 'decimal' : undefined} />
                  {errors.includes(key) ? <p className="field-error" role="alert">{t('platform.filter.number')}</p> : null}
                </div>
              )
            })}
          </fieldset>
        )
      })}
      <div className="form-actions">
        <Button type="submit">{t('platform.filter.apply')}</Button>
        <Button variant="secondary" onPress={clear}>{t('platform.filter.clear')}</Button>
      </div>
    </form>
  )
}
