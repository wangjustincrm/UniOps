// The lines of a document inside its own form (contract §7.5/§7.6): drafts on the page, one body to the server.
//
// Written once for every document with lines; a form only names which line fields it shows (`defineForm` `lines`).
// - A new line carries a `_key` the page makes up; a saved line carries its `id`. Errors come back on the same key:
//   `loc: ["lines", <id or _key>, <field>]`, so they land on the line and field the user wrote.
// - Create sends `lines.add` only. Update sends `add`, `update` (only the fields that changed) and `remove`.
// - Limits come from the generated part definition, the same as the document's own fields.
import type { FieldMeta, InputLimits, PartDef } from '../defs/types'

export const LINES = 'lines'
/** The most line operations in one save; the server refuses more (`lines.too_many`). */
export const MAX_LINE_OPS = 500

export interface LineDraft {
  /** The saved line's id, or the page's `_key` for a new line. */
  readonly key: string
  readonly saved: boolean
  readonly values: Readonly<Record<string, string>>
  /** What the server holds, for a saved line: only changed fields are sent. */
  readonly initial: Readonly<Record<string, string>> | null
}

export interface LinesDef {
  readonly part: PartDef
  readonly fields: readonly string[]
}

const LINE_KINDS: readonly FieldMeta['kind'][] = ['TEXT', 'CODE', 'DECIMAL', 'QTY', 'MONEY', 'PERCENT', 'INT']

/** Checks a form's `lines` option against the generated part: every named field exists and is written in a form. */
export function defineLines(resourceKey: string, parts: readonly PartDef[], fields: readonly string[]): LinesDef {
  const part = parts.find((p) => p.field === LINES)
  if (!part) throw new Error(`form.lines_unknown: ${resourceKey} has no lines`)
  if (fields.length === 0) throw new Error(`form.lines_empty: ${resourceKey}`)
  for (const name of fields) {
    const f = part.fields[name]
    if (!f) throw new Error(`form.field_unknown: ${part.resource}.${name}`)
    if (f.system || !f.form) throw new Error(`form.field_not_written: ${part.resource}.${name}`)
    if (!LINE_KINDS.includes(f.kind)) throw new Error(`form.kind_unsupported: ${part.resource}.${name} (${f.kind})`)
  }
  return { part, fields }
}

let counter = 0
/** A `_key` for a new line: unique on this page, matches the server's pattern. */
export const newLineKey = () => `n${++counter}`

export function newLine(def: LinesDef): LineDraft {
  return { key: newLineKey(), saved: false, values: Object.fromEntries(def.fields.map((n) => [n, ''])), initial: null }
}

export function savedLines(def: LinesDef, lines: unknown): LineDraft[] {
  if (!Array.isArray(lines)) return []
  return lines.map((line: Readonly<Record<string, unknown>>) => {
    const values = Object.fromEntries(def.fields.map((n) => [n, line[n] === null || line[n] === undefined ? '' : String(line[n])]))
    return { key: String(line.id), saved: true, values, initial: values }
  })
}

const wireValue = (meta: FieldMeta, v: string) => (v === '' && meta.nullable ? null : v)

/** Fields of a saved line whose value the user changed. */
export function changedFields(def: LinesDef, line: LineDraft): string[] {
  return def.fields.filter((n) => line.values[n] !== line.initial?.[n])
}

/** The `lines` member of a create or update body, or `undefined` when nothing about the lines changed. */
export function linesBody(def: LinesDef, mode: 'create' | 'update', drafts: readonly LineDraft[],
  before: readonly LineDraft[]): Record<string, unknown> | undefined {
  const fieldsOf = (line: LineDraft, names: readonly string[]) =>
    Object.fromEntries(names.map((n) => [n, wireValue(def.part.fields[n], line.values[n])]))
  const add = drafts.filter((l) => !l.saved).map((l) => ({ _key: l.key, ...fieldsOf(l, def.fields) }))
  if (mode === 'create') return { add }
  const update = drafts.filter((l) => l.saved).map((l) => [l, changedFields(def, l)] as const)
    .filter(([, names]) => names.length > 0).map(([l, names]) => ({ id: l.key, ...fieldsOf(l, names) }))
  const kept = new Set(drafts.map((l) => l.key))
  const remove = before.filter((l) => !kept.has(l.key)).map((l) => l.key)
  if (add.length + update.length + remove.length === 0) return undefined
  return { add, update, remove }
}

export function linesChanged(def: LinesDef, drafts: readonly LineDraft[], before: readonly LineDraft[]): boolean {
  return linesBody(def, 'update', drafts, before) !== undefined
}

type Translate = (key: string, params?: Record<string, string | number>) => string
/** line key → field → message */
export type LineErrors = Readonly<Record<string, Readonly<Record<string, string>>>>

/** The page's own check before sending: the same limits the server applies, on the fields the user can fix. */
export function checkLines(def: LinesDef, mode: 'create' | 'update', drafts: readonly LineDraft[], t: Translate): LineErrors {
  const out: Record<string, Record<string, string>> = {}
  for (const line of drafts) {
    const limits: Readonly<Record<string, InputLimits>> = (line.saved ? def.part.inputs.update : def.part.inputs.create) ?? {}
    // a saved line is checked on what the user changed; a new line on every field (all of it is sent)
    const names = line.saved && mode === 'update' ? changedFields(def, line) : def.fields
    for (const name of names) {
      const meta = def.part.fields[name]
      const lim = limits[name]
      const v = line.values[name]
      const required = Boolean(lim?.required) || !meta.nullable
      const message = required && v.trim() === '' ? t('error.field.required')
        : lim?.maxLength !== undefined && v.length > lim.maxLength ? t('error.field.too_long', { max: lim.maxLength })
          : lim?.pattern !== undefined && v !== '' && !new RegExp(lim.pattern).test(v) ? t(`error.field.pattern.${def.part.resource}.${name}`)
            : null
      if (message) (out[line.key] ??= {})[name] = message
    }
  }
  return out
}

export function countErrors(errors: LineErrors): number {
  return Object.values(errors).reduce((n, e) => n + Object.keys(e).length, 0)
}
