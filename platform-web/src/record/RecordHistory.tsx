// F5 `RecordHistory`: what was changed on a record, by whom and when, newest first (contract §11 `history`).
//
// Each entry is one save or one step. A document's lines appear as their own entries ("Line 2"). A field is shown with
// the record's own label and formatting; a field the record does not publish is not shown, and a hidden field only says
// that it changed. A reference is named when it is the record's current one. The list is read again whenever the record's version changes, so a save or a step appears at once.
import { useInfiniteQuery } from '@tanstack/react-query'

import type { FieldMeta, Paged, RecordEnvelope, RefLabel, ResourceDef } from '../defs/types'
import { useT } from '../i18n/messages'
import type { ListQuery, SendOptions } from '../transport/send'
import { Button, Notice } from '../ui'
import { fieldText } from './value'

/** One field of one entry (`ChangeOut`). */
export interface HistoryChange {
  readonly field: string
  readonly old?: unknown
  readonly new?: unknown
  readonly masked?: boolean
  readonly truncated?: boolean
}

/** One save or step on the record or one of its lines (`ChangeSetOut`). */
export interface HistoryEntry {
  readonly id: string
  readonly op: string
  readonly action?: string | null
  readonly reason?: string | null
  readonly actorName?: string | null
  readonly createdAt: string
  readonly part?: { readonly resource: string; readonly id: string; readonly lineNo?: number | null } | null
  readonly changes: readonly HistoryChange[]
}

export interface RecordHistoryProps<TRecord extends RecordEnvelope> {
  readonly resource: ResourceDef<TRecord>
  /** The resource's generated proxy functions; `history` is the one read here. */
  readonly api: { readonly history: (id: never, query?: ListQuery, options?: SendOptions) => Promise<Paged<HistoryEntry>> }
  readonly record: TRecord
  readonly pageSize?: number
  /** In a tab that already says "History": the heading is kept for screen readers only. */
  readonly inTab?: boolean
}

const OPS = new Set(['create', 'update', 'delete'])
const LIFECYCLE = new Set(['deactivate', 'reactivate'])

export function RecordHistory<TRecord extends RecordEnvelope>({ resource, api, record, pageSize = 20, inTab = false }: RecordHistoryProps<TRecord>) {
  const t = useT()
  const headingClass = inTab ? 'visually-hidden' : undefined
  const read = api.history as (id: string | number, query?: ListQuery, options?: SendOptions) => Promise<Paged<HistoryEntry>>
  const pages = useInfiniteQuery({
    queryKey: [resource.key, 'history', String(record.id), record.version ?? null],
    queryFn: ({ pageParam, signal }) => read(record.id, { size: pageSize, ...(pageParam ? { after: pageParam } : {}) }, { signal }),
    initialPageParam: '',
    getNextPageParam: (last) => last.nextAfter ?? undefined,
  })

  function what(e: HistoryEntry): string {
    const step = e.action?.startsWith(`${resource.key}.`) ? e.action.slice(resource.key.length + 1) : null
    const action = step ? resource.actions.find((a) => a.id === step) : undefined
    const op = t(`platform.history.op.${OPS.has(e.op) ? e.op : 'update'}`)
    if (e.part) return t('platform.history.line', { n: e.part.lineNo ?? '–', what: op })
    if (action) return t(action.label)
    if (step && LIFECYCLE.has(step)) return t(`platform.history.op.${step}`)
    return op
  }

  function metaOf(e: HistoryEntry, field: string): FieldMeta | undefined {
    const fields = e.part ? resource.parts.find((p) => p.resource === e.part?.resource)?.fields : resource.fields
    return fields?.[field]
  }

  const refs = (record as { readonly _refs?: Readonly<Record<string, RefLabel | null>> })._refs ?? {}
  function value(meta: FieldMeta, c: HistoryChange, side: 'old' | 'new'): string {
    // a reference is named when it is the one the record holds now; an earlier one is shown as stored
    const ref = meta.kind === 'REF' && refs[meta.name]?.id === c[side] ? { [meta.name]: refs[meta.name] } : {}
    const text = fieldText(meta, { [meta.name]: c[side], _refs: ref }, t) || '–'
    return c.truncated && c[side] != null ? `${text}…` : text
  }

  if (pages.isPending) return <section className="record-history"><h2 className={headingClass}>{t('platform.history.title')}</h2><p>{t('platform.list.loading')}</p></section>
  if (pages.isError) return <section className="record-history"><h2 className={headingClass}>{t('platform.history.title')}</h2><Notice tone="error">{t('platform.history.failed')}</Notice></section>
  const entries = pages.data.pages.flatMap((p) => p.items)
  return (
    <section className="record-history" aria-labelledby={`history-${resource.key}`}>
      <h2 id={`history-${resource.key}`} className={headingClass}>{t('platform.history.title')}</h2>
      {entries.length === 0 ? <p>{t('platform.history.empty')}</p> : (
        <ol className="history-list">
          {entries.map((e) => (
            <li key={e.id} className="history-entry">
              <p className="history-head">
                <strong>{what(e)}</strong>
                <span>{e.actorName ?? t('platform.history.someone')}</span>
                <time dateTime={e.createdAt}>{new Date(e.createdAt).toLocaleString('en-CA', { dateStyle: 'medium', timeStyle: 'short' })}</time>
              </p>
              {e.reason ? <p className="history-reason">{t('platform.history.reason', { reason: e.reason })}</p> : null}
              <ul className="history-changes">
                {e.changes.flatMap((c) => {
                  const meta = metaOf(e, c.field)
                  if (!meta) return []
                  const shown = c.masked ? t('platform.history.hidden')
                    : e.op === 'create' ? value(meta, c, 'new')
                    : e.op === 'delete' ? value(meta, c, 'old')
                    : t('platform.history.from_to', { old: value(meta, c, 'old'), new: value(meta, c, 'new') })
                  return [<li key={c.field}><span className="history-field">{t(meta.labelKey)}</span> {shown}</li>]
                })}
              </ul>
            </li>
          ))}
        </ol>
      )}
      {pages.hasNextPage ? (
        <Button variant="secondary" isDisabled={pages.isFetchingNextPage} onPress={() => void pages.fetchNextPage()}>
          {t('platform.history.older')}
        </Button>
      ) : null}
    </section>
  )
}
