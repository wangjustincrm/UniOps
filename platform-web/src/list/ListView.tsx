// F5 `ListView` (FE §4.5.2): one mounted instance of a placement. Search, sort and page live in the instance, so two
// instances of the same placement with the same fixed values never share them (A-7). Sorting, search and paging are
// offered only where the generated `source` allows them. Columns and row actions other modules added are shown to who
// holds their permission; an added column loads after the list, in one request per page of rows.
import { keepPreviousData, useQueries, useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'

import type { FieldKind } from '../defs/types'
import type { ListQuery } from '../transport/send'
import { useT } from '../i18n/messages'
import { useHolds } from '../session/session'
import { Button, DataTable, Dialog, Link, Notice, Search, type DataTableColumn, type SortDescriptor } from '../ui'
import { recordKeys } from './keys'
import type { AddedColumn, RowAction } from './extension'
import { relatedQuery } from './relation'
import { fixedFilter, type FixedProps, type ListPlacement } from './placement'

/** Numbers line up by their digits; the field's kind decides, so no list says it again. */
const NUMBERS: readonly FieldKind[] = ['INT', 'DECIMAL', 'MONEY', 'QTY', 'PERCENT']

type Row = Record<string, unknown> & { id: string | number }

export const rowKey = (row: unknown): string => String((row as Row).id)

function display(kind: string, value: unknown, t: ReturnType<typeof useT>): ReactNode {
  if (value === null || value === undefined) return ''
  if (kind === 'BOOL') return value ? t('platform.yes') : t('platform.no')
  if (kind === 'INSTANT') return new Date(String(value)).toLocaleString('en-CA', { dateStyle: 'medium', timeStyle: 'short' })
  return String(value)
}

interface InstanceProps<TRecord, P extends string> {
  readonly placement: ListPlacement<TRecord, P>
  readonly label: string
  readonly toolbar?: ReactNode
  /** `row: "select"` placements only: the selected record's key, and what a chosen row does. */
  readonly selectedKey?: string | null
  readonly onSelect?: (row: TRecord) => void
  readonly autoFocusSearch?: boolean
}

export type ListViewProps<TRecord, P extends string = never> = InstanceProps<TRecord, P> & FixedProps<P>

export function ListView<TRecord, P extends string = never>({ fixed, ...props }: ListViewProps<TRecord, P>) {
  const filter = fixedFilter(props.placement, fixed)
  // Other fixed values are another list: a new instance, so page 7 or the rows of the previous parent never carry over.
  return <ListInstance key={JSON.stringify(filter)} {...props} filter={filter} />
}

function ListInstance<TRecord, P extends string>({ placement, label, toolbar, selectedKey, onSelect, autoFocusSearch, filter }:
  InstanceProps<TRecord, P> & { readonly filter: readonly string[] }) {
  const t = useT()
  const { list, pageSize: size } = placement
  const res = list.resource
  const selects = placement.row === 'select'
  if (selects !== Boolean(onSelect)) throw new Error(`view.row_use: ${placement.id} is "${placement.row}"`)
  const first = res.source.defaultSort[0]
  const [sort, setSort] = useState<SortDescriptor | undefined>(
    first ? { column: first.field, direction: first.desc ? 'descending' : 'ascending' } : undefined)
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const query: ListQuery = {
    ...(q ? { q } : {}), ...(filter.length ? { filter } : {}), page, size,
    ...(sort ? { sort: `${sort.direction === 'descending' ? '-' : ''}${String(sort.column)}` } : {}),
  }
  const result = useQuery({
    queryKey: recordKeys.list(res.key, query),
    queryFn: ({ signal }) => list.fetch(query, { signal }),
    placeholderData: keepPreviousData,
  })
  const rows = result.data?.items ?? []
  const holds = useHolds()
  const order = placement.order.filter((c) => typeof c === 'string' || holds(c.permission))
  const added = order.filter((c): c is AddedColumn => typeof c !== 'string')
  const ids = rows.map(rowKey)
  const related = useQueries({ queries: added.map((c) => ({ ...relatedQuery(c.related, ids), enabled: ids.length > 0 })) })
  const addedColumn = (c: AddedColumn): DataTableColumn<TRecord> => {
    const { kind } = c.related.resource.fields[c.show]
    const { data, isError } = related[added.indexOf(c)]
    return { id: c.name, label: t(c.label), sortable: false, align: NUMBERS.includes(kind) ? 'end' : 'start',
      // the list itself is fine: only this column says that its data is missing
      render: (row) => {
        if (data) return display(kind, (data.get(rowKey(row)) as Row | undefined)?.[c.show], t)
        return <span className="cell-state">{isError ? t('platform.list.unavailable') : '…'}</span>
      } }
  }
  const ownColumn = (name: string, i: number): DataTableColumn<TRecord> => ({
    id: name, label: t(res.fields[name].labelKey), sortable: res.source.sort.includes(name), isRowHeader: i === 0,
    align: NUMBERS.includes(res.fields[name].kind) ? 'end' : 'start',
    render: (row) => {
      const text = display(res.fields[name].kind, (row as unknown as Row)[name], t)
      return i === 0 && !selects && list.rowHref ? <Link href={list.rowHref(row)}>{text}</Link> : text
    },
  })
  const columns = order.map((c, i) => (typeof c === 'string' ? ownColumn(c, i) : addedColumn(c)))
  const actions = selects ? [] : placement.actions.filter((a) => holds(a.permission))
  const [acting, setActing] = useState<{ action: RowAction<TRecord>; row: TRecord } | null>(null)
  const nameOf = (row: TRecord) => String((row as unknown as Row)[res.titleField ?? placement.columns[0]] ?? rowKey(row))
  if (actions.length) {
    columns.push({ id: 'platform.actions', label: t('platform.list.actions'), sortable: false, render: (row) => (
      <div className="row-actions">
        {actions.map((a) => (
          <Button key={a.name} variant="secondary" aria-label={`${t(a.label)}: ${nameOf(row)}`}
            onPress={() => setActing({ action: a, row })}>{t(a.label)}</Button>
        ))}
      </div>
    ) })
  }
  const refresh = () => {
    void result.refetch()
    if (ids.length) for (const r of related) void r.refetch()
  }
  // A failed load with no rows to show says so and nothing more: "No records" would be a claim nobody checked.
  const unknown = result.isError && !result.data
  const total = result.data?.totalCount ?? 0
  const pages = Math.max(1, Math.ceil(total / size))
  return (
    <section className="list-view" data-placement={placement.id} aria-label={label} aria-busy={result.isFetching}>
      <div className="list-toolbar">
        {res.source.search ? (
          <Search label={t('platform.list.search')} value={q} autoFocus={autoFocusSearch} onSubmit={(v) => { setQ(v); setPage(1) }} />
        ) : null}
        <Button variant="secondary" onPress={refresh}>{t('platform.list.refresh')}</Button>
        {toolbar}
      </div>
      {result.isError ? <Notice tone="error">{t('platform.list.failed')}</Notice> : null}
      {unknown ? null : <DataTable label={label} columns={columns} rows={rows} rowKey={rowKey} sort={sort}
        onSortChange={(s) => { setSort(s); setPage(1) }} selectedKey={selectedKey} onSelectRow={onSelect}
        empty={result.isPending ? t('platform.list.loading') : t('platform.list.empty')} />}
      {unknown ? null : <nav className="pager" aria-label={`${label}: ${t('platform.list.pages')}`}>
        <Button variant="secondary" isDisabled={page <= 1} onPress={() => setPage(page - 1)}>{t('platform.list.previous')}</Button>
        <span>{t('platform.list.page_of', { page, pages })}</span>
        <Button variant="secondary" isDisabled={page >= pages} onPress={() => setPage(page + 1)}>{t('platform.list.next')}</Button>
      </nav>}
      {acting ? (
        <Dialog title={`${t(acting.action.label)}: ${nameOf(acting.row)}`} isOpen onOpenChange={() => setActing(null)}>
          <acting.action.content row={acting.row} close={() => setActing(null)} />
        </Dialog>
      ) : null}
    </section>
  )
}
