// F5 `RecordLines`: a document's lines to read, as a table named and formatted by the generated part definition.
import type { ResourceDef } from '../defs/types'
import { useT } from '../i18n/messages'
import { DataTable } from '../ui'
import { fieldText } from './value'

const NUMBERS = new Set(['INT', 'DECIMAL', 'MONEY', 'QTY', 'PERCENT'])

export function RecordLines<TRecord>({ resource, record, fields }: {
  readonly resource: ResourceDef<TRecord>; readonly record: TRecord; readonly fields: readonly string[] }) {
  const t = useT()
  const part = resource.parts.find((p) => p.field === 'lines')
  if (!part) throw new Error(`view.lines_unknown: ${resource.key}`)
  for (const name of fields) if (!part.fields[name]) throw new Error(`view.field_unknown: ${part.resource}.${name}`)
  const rows = ((record as Readonly<Record<string, unknown>>).lines ?? []) as readonly Readonly<Record<string, unknown>>[]
  return (
    <section className="record-lines">
      <h2>{t(part.labelPlural)}</h2>
      <DataTable label={t(part.labelPlural)} rows={rows} rowKey={(r) => String(r.id)} empty={t('platform.lines.empty')}
        columns={[
          { id: '#', label: '#', sortable: false, align: 'end', render: (r) => String(r.lineNo ?? '') },
          ...fields.map((name, i) => ({
            id: name, label: t(part.fields[name].labelKey), sortable: false, isRowHeader: i === 0,
            align: NUMBERS.has(part.fields[name].kind) ? 'end' as const : 'start' as const,
            render: (r: Readonly<Record<string, unknown>>) => fieldText(part.fields[name], r, t) || '–',
          })),
        ]} />
    </section>
  )
}
