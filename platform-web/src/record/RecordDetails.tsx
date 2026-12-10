// F5 `RecordDetails`: a record's fields to read, named and formatted by the generated definition.
import { Fragment } from 'react'

import type { ResourceDef } from '../defs/types'
import { useT } from '../i18n/messages'
import { fieldText } from './value'

export function RecordDetails<TRecord>({ resource, record, fields }: {
  readonly resource: ResourceDef<TRecord>; readonly record: TRecord; readonly fields: readonly (keyof TRecord & string)[] }) {
  const t = useT()
  return (
    <dl className="details">
      {fields.map((name) => {
        const meta = resource.fields[name]
        if (!meta) throw new Error(`view.field_unknown: ${resource.key}.${name}`)
        return <Fragment key={name}><dt>{t(meta.labelKey)}</dt><dd>{fieldText(meta, record, t) || '–'}</dd></Fragment>
      })}
    </dl>
  )
}
