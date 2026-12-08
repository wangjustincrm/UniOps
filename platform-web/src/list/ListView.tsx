// F1 `defineList` + F5 `ListView` (FE §4.5): a placement of a resource's list. The definition names only its
// differences (columns, the row link); sorting, search and paging come from the generated `source` and are
// offered only where the server allows them.
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'

import type { ListQuery, SendOptions } from '../transport/send'
import type { Paged, ResourceDef } from '../defs/types'
import { useT } from '../i18n/messages'
import { Button, DataTable, Link, Notice, Search, type DataTableColumn, type SortDescriptor } from '../ui'
import { recordKeys } from './keys'

export interface ListDef<TRecord> {
  readonly resource: ResourceDef<TRecord>
  readonly fetch: (query?: ListQuery, options?: SendOptions) => Promise<Paged<TRecord>>
  readonly columns: readonly string[]
  readonly rowHref?: (row: TRecord) => string
  readonly pageSize?: number
}

export function defineList<TRecord>(resource: ResourceDef<TRecord>,
  fetch: (query?: ListQuery, options?: SendOptions) => Promise<Paged<TRecord>>,
  options: { columns: readonly string[]; rowHref?: (row: TRecord) => string; pageSize?: number }): ListDef<TRecord> {
  for (const c of options.columns) if (!resource.fields[c]) throw new Error(`list.column_unknown: ${resource.key}.${c}`)
  return { resource, fetch, ...options }
}

type Row = Record<string, unknown> & { id: string | number }

function display(kind: string, value: unknown, t: ReturnType<typeof useT>): ReactNode {
  if (value === null || value === undefined) return ''
  if (kind === 'BOOL') return value ? t('platform.yes') : t('platform.no')
  if (kind === 'INSTANT') return new Date(String(value)).toLocaleString('en-CA', { dateStyle: 'medium', timeStyle: 'short' })
  return String(value)
}

export function ListView<TRecord>({ list, label, toolbar }: { list: ListDef<TRecord>; label: string; toolbar?: ReactNode }) {
  const t = useT()
  const res = list.resource
  const first = res.source.defaultSort[0]
  const [sort, setSort] = useState<SortDescriptor | undefined>(
    first ? { column: first.field, direction: first.desc ? 'descending' : 'ascending' } : undefined)
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const size = list.pageSize ?? res.source.limits.defaultPageSize
  const query: ListQuery = {
    ...(q ? { q } : {}), page, size,
    ...(sort ? { sort: `${sort.direction === 'descending' ? '-' : ''}${String(sort.column)}` } : {}),
  }
  const result = useQuery({
    queryKey: recordKeys.list(res.key, query),
    queryFn: ({ signal }) => list.fetch(query, { signal }),
    placeholderData: keepPreviousData,
  })
  const columns: DataTableColumn<TRecord>[] = list.columns.map((name, i) => ({
    id: name, label: t(res.fields[name].labelKey), sortable: res.source.sort.includes(name), isRowHeader: i === 0,
    render: (row) => {
      const text = display(res.fields[name].kind, (row as unknown as Row)[name], t)
      return i === 0 && list.rowHref ? <Link href={list.rowHref(row)}>{text}</Link> : text
    },
  }))
  const total = result.data?.totalCount ?? 0
  const pages = Math.max(1, Math.ceil(total / size))
  return (
    <section className="list-view" aria-busy={result.isFetching}>
      <div className="list-toolbar">
        {res.source.search ? <Search label={t('platform.list.search')} value={q} onSubmit={(v) => { setQ(v); setPage(1) }} /> : null}
        <Button variant="secondary" onPress={() => void result.refetch()}>{t('platform.list.refresh')}</Button>
        {toolbar}
      </div>
      {result.isError ? <Notice tone="error">{t('platform.list.failed')}</Notice> : null}
      <DataTable label={label} columns={columns} rows={result.data?.items ?? []}
        rowKey={(r) => String((r as unknown as Row).id)} sort={sort}
        onSortChange={(s) => { setSort(s); setPage(1) }}
        empty={result.isPending ? t('platform.list.loading') : t('platform.list.empty')} />
      <nav className="pager" aria-label={t('platform.list.pages')}>
        <Button variant="secondary" isDisabled={page <= 1} onPress={() => setPage(page - 1)}>{t('platform.list.previous')}</Button>
        <span>{t('platform.list.page_of', { page, pages })}</span>
        <Button variant="secondary" isDisabled={page >= pages} onPress={() => setPage(page + 1)}>{t('platform.list.next')}</Button>
      </nav>
    </section>
  )
}
