// F5 `RecordDetails`: a record's fields to read, named and formatted by the generated definition.
//
// A field the server withheld (`_masked`) reads "Hidden". Who holds the field's reveal permission gets a button that
// asks the server for that one value (`reveal`, audited on the server) and shows it here only: it is never written
// into the cached record, so it is gone when the record is read again or the page is left.
import { Fragment, useState } from 'react'

import type { RecordEnvelope, ResourceDef } from '../defs/types'
import { useT } from '../i18n/messages'
import { useHolds } from '../session/session'
import type { SendOptions } from '../transport/send'
import { Button } from '../ui'
import { fieldText } from './value'

type Reveal = (id: never, body: { field: string }, options?: SendOptions) => Promise<{ readonly value?: unknown }>

export function RecordDetails<TRecord>({ resource, record, fields, api }: {
  readonly resource: ResourceDef<TRecord>; readonly record: TRecord; readonly fields: readonly (keyof TRecord & string)[]
  /** The resource's generated proxy functions; with `reveal`, a masked field can be shown to who may see it. */
  readonly api?: { readonly reveal?: Reveal } }) {
  const t = useT()
  const holds = useHolds()
  const env = record as unknown as RecordEnvelope
  const here = `${String(env.id)}:${String(env.version ?? '')}`
  const [shown, setShown] = useState<{ readonly at: string; readonly values: Readonly<Record<string, unknown>> }>({ at: here, values: {} })
  const values = shown.at === here ? shown.values : {}
  const [asking, setAsking] = useState<string | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  async function reveal(name: string) {
    setAsking(name)
    setFailed(null)
    try {
      const read = api!.reveal as unknown as (id: string | number, body: { field: string }) => Promise<{ readonly value?: unknown }>
      const answer = await read(env.id, { field: name })
      setShown({ at: here, values: { ...values, [name]: answer.value ?? null } })
    } catch {
      setFailed(name)
    } finally {
      setAsking(null)
    }
  }
  return (
    <dl className="details">
      {fields.map((name) => {
        const meta = resource.fields[name]
        if (!meta) throw new Error(`view.field_unknown: ${resource.key}.${name}`)
        const masked = env._masked?.includes(name) ?? false
        const label = t(meta.labelKey)
        if (!masked) return <Fragment key={name}><dt>{label}</dt><dd>{fieldText(meta, record, t) || '–'}</dd></Fragment>
        const open = name in values
        const may = Boolean(api?.reveal && meta.reveal && holds(meta.reveal))
        return (
          <Fragment key={name}>
            <dt>{label}</dt>
            <dd className="masked-value">
              <span>{open ? fieldText(meta, { [name]: values[name] }, t) || '–' : t('platform.field.hidden')}</span>
              {may && !open ? (
                <Button variant="secondary" size="sm" isDisabled={asking === name} aria-label={t('platform.field.reveal_named', { field: label })}
                  onPress={() => void reveal(name)}>{t('platform.field.reveal')}</Button>
              ) : null}
              {failed === name ? <span role="alert">{t('platform.field.reveal_failed')}</span> : null}
            </dd>
          </Fragment>
        )
      })}
    </dl>
  )
}
