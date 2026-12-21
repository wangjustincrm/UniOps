import { z } from 'zod'
import type { FieldValues } from 'react-hook-form'
import { enumLabel, type LiveRule, type TableSettingsDoc } from '../resource/listMeta'
import type { TableSettingsCandidate } from '../resource/tableSettingsApi'
import type { FieldSpec } from './SchemaForm'

// The table settings document ↔ the Table settings form (TableSettingsDialog): up to four rules (a field, a test, its
// values — a multi-select for a field with fixed values), then the timing. The server checks it all again.

const MAX_RULES = 4
const OPS: { value: LiveRule['op']; label: string }[] = [
  { value: 'in', label: 'is any of' }, { value: 'eq', label: 'is' }, { value: 'is_null', label: 'is empty' }, { value: 'not_null', label: 'is not empty' },
]
const valuesField = (i: number, c: TableSettingsCandidate) => `rule${i}_v_${c.name}`
const takesValue = (op: unknown) => op === 'eq' || op === 'in'
const isFlag = (c: TableSettingsCandidate) => c.type === 'bool'
const FLAG = [{ value: 'true', label: 'Yes' }, { value: 'false', label: 'No' }]
/** The values chosen in a rule's values field: a list (multi-select) or one (a flag's select). */
const chosen = (raw: unknown): string[] => (Array.isArray(raw) ? raw.map(String) : raw ? [String(raw)] : [])

/** The form's fields: up to four rules (a field, a test, its values), then the timing. */
export function fieldsOf(candidates: TableSettingsCandidate[]): FieldSpec[] {
  const out: FieldSpec[] = []
  const enumOf = (name: unknown) => candidates.find((c) => c.name === name && c.enum_values.length > 0)
  for (let i = 0; i < MAX_RULES; i++) {
    const shown = (v: FieldValues) => i === 0 || !!v[`rule${i - 1}_field`]
    const section = 'In progress when any of these is true'
    out.push({ name: `rule${i}_field`, label: `Rule ${i + 1}: field`, type: 'select', section, showWhen: shown,
      options: candidates.map((c) => ({ value: c.name, label: c.label })),
      ...(i === 0 ? { hint: 'No field: the list is not refreshed by itself.' } : {}) })
    out.push({ name: `rule${i}_op`, label: `Rule ${i + 1}: test`, type: 'select', section, options: OPS,
      showWhen: (v) => shown(v) && !!v[`rule${i}_field`] })
    for (const c of candidates.filter((x) => x.enum_values.length > 0)) {
      out.push({ name: valuesField(i, c), label: `Rule ${i + 1}: ${isFlag(c) ? 'value' : 'values'}`, section,
        ...(isFlag(c) ? { type: 'select' as const, options: FLAG }
          : { type: 'multiselect' as const, options: c.enum_values.map((x) => ({ value: x, label: enumLabel(c, x) })) }),
        showWhen: (v) => shown(v) && v[`rule${i}_field`] === c.name && takesValue(v[`rule${i}_op`]) })
    }
    out.push({ name: `rule${i}_text`, label: `Rule ${i + 1}: values`, type: 'text', section, hint: 'Several values: separate them with a comma.',
      showWhen: (v) => shown(v) && !!v[`rule${i}_field`] && !enumOf(v[`rule${i}_field`]) && takesValue(v[`rule${i}_op`]) })
  }
  const timing = 'Timing'
  const live = (v: FieldValues) => !!v.rule0_field
  out.push({ name: 'every_seconds', label: 'Refresh every (seconds)', type: 'number', section: timing, showWhen: live, hint: '5 to 60.' })
  out.push({ name: 'no_limit', label: 'Keep refreshing while rows are in progress, however long', type: 'checkbox', section: timing, showWhen: live })
  out.push({ name: 'stop_after_quiet_minutes', label: 'Stop after this many minutes with no change', type: 'number', section: timing,
    showWhen: (v) => live(v) && !v.no_limit, hint: '1 to 30. Refresh starts it again.' })
  return out
}

/** The document as the form's starting values. */
export function valuesOf(doc: TableSettingsDoc, candidates: TableSettingsCandidate[]): Record<string, unknown> {
  const out: Record<string, unknown> = { every_seconds: doc.live?.every_seconds ?? 5, no_limit: doc.live ? doc.live.stop_after_quiet_minutes === null : false,
    stop_after_quiet_minutes: doc.live?.stop_after_quiet_minutes ?? 3 }
  for (let i = 0; i < MAX_RULES; i++) {
    const r = doc.live?.in_progress[i]
    out[`rule${i}_field`] = r?.field ?? ''
    out[`rule${i}_op`] = r?.op ?? 'in'
    out[`rule${i}_text`] = r && takesValue(r.op) ? (Array.isArray(r.value) ? r.value.join(', ') : String(r.value ?? '')) : ''
    for (const c of candidates.filter((x) => x.enum_values.length > 0)) {
      const now = r?.field === c.name && takesValue(r.op) ? chosen(r.value) : []
      out[valuesField(i, c)] = isFlag(c) ? (now[0] ?? 'true') : now
    }
  }
  return out
}

/** The form's values as the document (a rule per chosen field; none: nothing is followed). */
export function docOf(v: Record<string, unknown>, candidates: TableSettingsCandidate[]): TableSettingsDoc {
  const rules: LiveRule[] = []
  for (let i = 0; i < MAX_RULES; i++) {
    const field = v[`rule${i}_field`]
    if (typeof field !== 'string' || !field) break
    const op = (v[`rule${i}_op`] ?? 'in') as LiveRule['op']
    const c = candidates.find((x) => x.name === field)
    const values = c?.enum_values.length ? chosen(v[valuesField(i, c)])
      : String(v[`rule${i}_text`] ?? '').split(',').map((s) => s.trim()).filter(Boolean)
    rules.push({ field, op, value: op === 'in' ? values : op === 'eq' ? (values[0] ?? null) : null })
  }
  if (!rules.length) return { schema: 1, live: null }
  return { schema: 1, live: { in_progress: rules, every_seconds: Number(v.every_seconds),
    stop_after_quiet_minutes: v.no_limit ? null : Number(v.stop_after_quiet_minutes) } }
}

/** What the form checks before it sends (the server checks it all again). */
export function schemaOf(candidates: TableSettingsCandidate[]) {
  return z.record(z.string(), z.unknown()).superRefine((v, ctx) => {
    for (let i = 0; i < MAX_RULES; i++) {
      const field = v[`rule${i}_field`]
      if (typeof field !== 'string' || !field) break
      const c = candidates.find((x) => x.name === field)
      const op = v[`rule${i}_op`] as LiveRule['op']
      if (c && !c.ops.includes(op)) ctx.addIssue({ code: 'custom', path: [`rule${i}_op`], message: `${c.label} allows: ${c.ops.map((o) => OPS.find((x) => x.value === o)?.label).join(', ')}` })
      if (!takesValue(op)) continue
      const name = c?.enum_values.length ? valuesField(i, c) : `rule${i}_text`
      const n = c?.enum_values.length ? chosen(v[name]).length : String(v[name] ?? '').split(',').filter((s) => s.trim()).length
      if (n === 0) ctx.addIssue({ code: 'custom', path: [name], message: 'Choose at least one value' })
      else if (op === 'eq' && n > 1) ctx.addIssue({ code: 'custom', path: [name], message: '"is" takes one value: use "is any of" for several' })
    }
    if (!v.rule0_field) return
    const every = Number(v.every_seconds)
    if (!Number.isInteger(every) || every < 5 || every > 60) ctx.addIssue({ code: 'custom', path: ['every_seconds'], message: '5 to 60 seconds' })
    const quiet = Number(v.stop_after_quiet_minutes)
    if (!v.no_limit && (!Number.isInteger(quiet) || quiet < 1 || quiet > 30)) ctx.addIssue({ code: 'custom', path: ['stop_after_quiet_minutes'], message: '1 to 30 minutes' })
  })
}
