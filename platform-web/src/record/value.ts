// How a field's value reads as text, for every list and record page: decided by the field's generated kind.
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
  const option = meta.enum?.find((o) => o.value === value)
  return option ? t(option.labelKey) : String(value)
}
