// How a field's value reads as text, for every list and record page: decided by the field's generated kind.
// Numbers keep every digit the server sent (a decimal comes as text, never through a float); thousands are grouped, and
// money shows its column's decimals (`precision`; without one, two). Other numbers show the decimals the server sent: a
// quantity of 2.5 is not "2.500". A day (DATE) is shown as written: never parsed as a time, which moves it a day.
import type { FieldMeta, RefLabel } from '../defs/types'
import type { useT } from '../i18n/messages'

export function fieldText(meta: FieldMeta, record: unknown, t: ReturnType<typeof useT>): string {
  const row = record as Readonly<Record<string, unknown>> & { readonly _refs?: Readonly<Record<string, RefLabel | null>>;
    readonly _masked?: readonly string[] }
  if (row._masked?.includes(meta.name)) return t('platform.field.hidden')  // withheld, which is not "empty"
  const value = row[meta.name]
  if (value === null || value === undefined) return ''
  if (meta.kind === 'BOOL') return value ? t('platform.yes') : t('platform.no')
  if (meta.kind === 'INSTANT') return new Date(String(value)).toLocaleString('en-CA', { dateStyle: 'medium', timeStyle: 'short' })
  if (meta.kind === 'REF') return row._refs?.[meta.name]?.label ?? String(value)
  if (meta.kind === 'INT' || meta.kind === 'DECIMAL' || meta.kind === 'QTY' || meta.kind === 'MONEY' || meta.kind === 'PERCENT') {
    const scale = meta.kind === 'MONEY' ? meta.precision?.[1] ?? 2 : 0
    return numberText(String(value), scale)
  }
  const option = meta.enum?.find((o) => o.value === value)
  return option ? t(option.labelKey) : String(value)
}

/** "1267.5" → "1,267.50" (money); text that is not a plain number is shown as it came. */
export function numberText(raw: string, minFraction: number): string {
  const m = /^(-?)([0-9]+)(?:\.([0-9]+))?$/.exec(raw)
  if (!m) return raw
  const fraction = (m[3] ?? '').padEnd(minFraction, '0')
  return `${m[1]}${m[2].replace(/\B(?=([0-9]{3})+(?![0-9]))/g, ',')}${fraction ? `.${fraction}` : ''}`
}
