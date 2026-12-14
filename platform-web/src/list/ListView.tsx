// F5 `ListView` (FE §4.5.2): one mounted instance of a placement. Search, sort and page live in the instance, so two
// instances of the same placement with the same fixed values never share them (A-7). Sorting, search and paging are
// offered only where the generated `source` allows them. Columns and row actions other modules added are shown to who
// holds their permission; an added column loads after the list, in one request per page of rows.
import { keepPreviousData, useQueries, useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'

import type { FieldKind, ResourceDef } from '../defs/types'
import type { ListQuery } from '../transport/send'
import { useT } from '../i18n/messages'
import { useHolds } from '../session/session'
import { Button, ChoiceField, DataTable, Dialog, Link, Notice, Search, type DataTableColumn } from '../ui'
import { recordKeys } from './keys'
import type { AddedColumn, RowAction } from './extension'
import { relatedQuery } from './relation'
import { fieldText } from '../record/value'
import { fixedFilter, type FixedProps, type ListPlacement } from './placement'
import { FilterBar } from './FilterBar'
import { fromParams, ruleText, sortText, useListState, type ListState } from './state'

/** Numbers line up by their digits; the field's kind decides, so no list says it again. */
const NUMBERS: readonly FieldKind[] = ['INT', 'DECIMAL', 'MONEY', 'QTY', 'PERCENT']

type Row = Record<string, unknown> & { id: string | number }

export const rowKey = (row: unknown): string => String((row as Row).id)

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
  // Another placement or other fixed values is another list: a new instance, so the previous list's sort, page or
  // filters never carry over (a route change renders the next page's list in the same place of the tree).
  return <ListInstance key={`${props.placement.id}|${JSON.stringify(filter)}`} {...props} filter={filter} />
}

function ListInstance<TRecord, P extends string>({ placement, label, toolbar, selectedKey, onSelect, autoFocusSearch, filter }:
  InstanceProps<TRecord, P> & { readonly filter: readonly string[] }) {
  const t = useT()
  const { list } = placement
  const res = list.resource
  const selects = placement.row === 'select'
  if (selects !== Boolean(onSelect)) throw new Error(`view.row_use: ${placement.id} is "${placement.row}"`)
  const first = res.source.defaultSort[0]
  const defaults: ListState = { q: '', page: 1, size: placement.pageSize, filters: [],
    sort: first ? { column: first.field, direction: first.desc ? 'descending' : 'ascending' } : undefined }
  const [state, setState] = useListState(placement.state, defaults,
    (p) => fromParams(p, res as ResourceDef, placement.filters, defaults))
  const { q, sort, page, size } = state
  const change = (next: Partial<ListState>) => setState({ ...state, page: 1, ...next })
  const rules = [...filter, ...state.filters.map(ruleText)]
  const query: ListQuery = {
    ...(q ? { q } : {}), ...(rules.length ? { filter: rules } : {}), page, size,
    ...(sort ? { sort: sortText(sort) } : {}),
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
    const meta = c.related.resource.fields[c.show]
    const { data, isError } = related[added.indexOf(c)]
    return { id: c.name, label: t(c.label), sortable: false, align: NUMBERS.includes(meta.kind) ? 'end' : 'start',
      // the list itself is fine: only this column says that its data is missing
      render: (row) => {
        if (data) return fieldText(meta, data.get(rowKey(row)) ?? {}, t)
        return <span className="cell-state">{isError ? t('platform.list.unavailable') : '…'}</span>
      } }
  }
  const ownColumn = (name: string, i: number): DataTableColumn<TRecord> => ({
    id: name, label: t(res.fields[name].labelKey), sortable: res.source.sort.includes(name), isRowHeader: i === 0,
    align: NUMBERS.includes(res.fields[name].kind) ? 'end' : 'start',
    render: (row) => {
      const text = fieldText(res.fields[name], row, t)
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
          <Search label={t('platform.list.search')} value={q} autoFocus={autoFocusSearch} onSubmit={(v) => change({ q: v })} />
        ) : null}
        <Button variant="secondary" onPress={refresh}>{t('platform.list.refresh')}</Button>
        {toolbar}
      </div>
      {placement.filters.length ? (
        <FilterBar id={`${placement.id}-filter`} resource={res as ResourceDef} fields={placement.filters} applied={state.filters}
          onApply={(filters) => change({ filters })} />
      ) : null}
      {result.isError ? <Notice tone="error">{t('platform.list.failed')}</Notice> : null}
      {unknown ? null : <DataTable label={label} columns={columns} rows={rows} rowKey={rowKey} sort={sort}
        onSortChange={(s) => change({ sort: s })} selectedKey={selectedKey} onSelectRow={onSelect}
        empty={result.isPending ? t('platform.list.loading') : t('platform.list.empty')} />}
      {unknown ? null : <nav className="pager" aria-label={`${label}: ${t('platform.list.pages')}`}>
        <Button variant="secondary" isDisabled={page <= 1} onPress={() => setState({ ...state, page: page - 1 })}>{t('platform.list.previous')}</Button>
        <span>{t('platform.list.page_of', { page, pages })}</span>
        <Button variant="secondary" isDisabled={page >= pages} onPress={() => setState({ ...state, page: page + 1 })}>{t('platform.list.next')}</Button>
        {placement.state === 'url' ? (
          <ChoiceField id={`${placement.id}-size`} label={t('platform.list.page_size')} value={String(size)}
            options={res.source.limits.pageSizes.map((n) => ({ value: String(n), label: String(n) }))}
            onChange={(v) => change({ size: Number(v) })} />
        ) : null}
      </nav>}
      {acting ? (
        <Dialog title={`${t(acting.action.label)}: ${nameOf(acting.row)}`} isOpen onOpenChange={() => setActing(null)}>
          <acting.action.content row={acting.row} close={() => setActing(null)} />
        </Dialog>
      ) : null}
    </section>
  )
}
