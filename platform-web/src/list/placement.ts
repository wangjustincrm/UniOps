// F1 `defineList` and `definePlacement` (FE §4.1.6): a list is defined once; every place it appears is a placement
// that states only its differences. Both run at module scope, so a wrong name stops at import, not on a click.
//
// The fixed filter's shape (field and operator) belongs to the placement; the values come from JSX (`fixed`).
// What other modules add to a placement is in extension.ts.
// The filter bar's fields are the list's (`filters`); a placement may show fewer. `state: "url"` keeps a page list's
// search, sort, page, size and filters in the page URL (state.ts). Not offered yet: saved layouts, multi selection.
import type { FilterOp, Paged, ResourceDef } from '../defs/types'
import type { ListQuery, SendOptions } from '../transport/send'
import type { AddedColumn, RowAction } from './extension'
import { controlsOf, type StateMode } from './state'

export type ListFetch<TRecord> = (query?: ListQuery, options?: SendOptions) => Promise<Paged<TRecord>>

export interface ListDef<TRecord> {
  readonly resource: ResourceDef<TRecord>
  readonly fetch: ListFetch<TRecord>
  readonly columns: readonly string[]
  readonly rowHref?: (row: TRecord) => string
  readonly pageSize?: number
  /** The filter bar's fields, in this sequence. */
  readonly filters?: readonly string[]
}

/** What a row does here: `open` links its first column to the record; `select` hands the row to the placement's owner. */
export type RowUse = 'open' | 'select'

export type FilterValue = string | number | boolean | readonly (string | number)[]

export interface ListPlacement<TRecord, P extends string = never> {
  readonly id: string
  readonly list: ListDef<TRecord>
  readonly row: RowUse
  readonly columns: readonly string[]
  readonly pageSize: number
  /** The filter bar's fields here (empty: no bar). */
  readonly filters: readonly string[]
  readonly state: StateMode
  readonly fixedParams: { readonly [F in P]: { readonly op: FilterOp } }
  /** Own columns (field names) and the ones other modules added, in display sequence. */
  readonly order: readonly (string | AddedColumn)[]
  /** Row actions other modules added. Not shown where a row is chosen (`row: 'select'`). */
  readonly actions: readonly RowAction<TRecord>[]
  /** What `extendPlacement` could not place as asked; the app's test expects none. */
  readonly problems: readonly string[]
}

/** The values of a placement's fixed filter: required as soon as the placement declares one, refused otherwise. */
export type FixedProps<P extends string> = [P] extends [never]
  ? { readonly fixed?: undefined }
  : { readonly fixed: { readonly [F in P]: FilterValue } }

export function defineList<TRecord>(resource: ResourceDef<TRecord>, fetch: ListFetch<TRecord>,
  options: { columns: readonly string[]; rowHref?: (row: TRecord) => string; pageSize?: number; filters?: readonly string[] }): ListDef<TRecord> {
  for (const c of options.columns) if (!resource.fields[c]) throw new Error(`view.field_unknown: ${resource.key}.${c}`)
  checkPageSize(resource, options.pageSize)
  for (const f of options.filters ?? []) {
    const meta = resource.fields[f]
    if (!meta) throw new Error(`view.field_unknown: ${resource.key}.${f}`)
    // a personal value would travel in the page URL (contract §6.6); the server refuses to filter by it anyway
    if (meta.maskable) throw new Error(`view.filter_sensitive: ${resource.key}.${f}`)
    if (!resource.source.filter.includes(f) || controlsOf(meta).length === 0) throw new Error(`view.filter_unsupported: ${resource.key}.${f}`)
  }
  return { resource, fetch, ...options }
}

export function definePlacement<TRecord, P extends string = never>(list: ListDef<TRecord>, spec: {
  readonly id: string
  readonly row?: RowUse
  /** A subset of the list's columns, in this sequence. */
  readonly columns?: readonly string[]
  readonly pageSize?: number
  readonly fixedParams?: { readonly [F in P]: { readonly op: FilterOp } }
  /** A subset of the list's filter bar fields; `[]` shows no bar. */
  readonly filters?: readonly string[]
  /** `url`: the page's main list, kept in the URL; one per page. */
  readonly state?: StateMode
}): ListPlacement<TRecord, P> {
  const res = list.resource
  const columns = spec.columns ?? list.columns
  for (const c of columns) if (!list.columns.includes(c)) throw new Error(`view.prop_unknown: ${spec.id}.${c}`)
  if (columns.length === 0) throw new Error(`view.columns_empty: ${spec.id}`)
  checkPageSize(res, spec.pageSize)
  const fixedParams = (spec.fixedParams ?? {}) as ListPlacement<TRecord, P>['fixedParams']
  for (const [field, { op }] of Object.entries<{ op: FilterOp }>(fixedParams)) {
    if (!res.source.filter.includes(field)) throw new Error(`view.fixed_not_filterable: ${spec.id}.${field}`)
    if (!res.fields[field].ops.includes(op)) throw new Error(`view.fixed_op: ${spec.id}.${field} ${op}`)
  }
  const filters = spec.filters ?? list.filters ?? []
  for (const f of filters) if (!(list.filters ?? []).includes(f)) throw new Error(`view.prop_unknown: ${spec.id}.${f}`)
  for (const f of Object.keys(fixedParams)) {
    if (filters.includes(f)) throw new Error(`view.filter_fixed: ${spec.id}.${f}`)  // a fixed value is not the user's to change
  }
  if (spec.state === 'url' && (spec.row ?? 'open') === 'select') throw new Error(`view.state_url_select: ${spec.id}`)
  return { id: spec.id, list, row: spec.row ?? 'open', columns, fixedParams, order: columns, actions: [], problems: [],
    filters, state: spec.state ?? 'local',
    pageSize: spec.pageSize ?? list.pageSize ?? res.source.limits.defaultPageSize }
}

function checkPageSize(res: Pick<ResourceDef, 'key' | 'source'>, size: number | undefined): void {
  if (size !== undefined && !res.source.limits.pageSizes.includes(size)) throw new Error(`view.page_size: ${res.key} ${size}`)
}

/** The fixed values as wire filter rules (contract §6.2). A missing value is an error, never a wider list. */
export function fixedFilter(placement: { readonly id: string; readonly fixedParams: Readonly<Record<string, { readonly op: FilterOp }>> }, fixed: Readonly<Record<string, unknown>> = {}): string[] {
  for (const name of Object.keys(fixed)) {
    if (!placement.fixedParams[name]) throw new Error(`view.fixed_undeclared: ${placement.id}.${name}`)
  }
  return Object.entries(placement.fixedParams).map(([name, { op }]) => {
    const value = fixed[name]
    if (value === undefined || value === null) throw new Error(`view.fixed_missing: ${placement.id}.${name}`)
    return `${name}:${op}:${JSON.stringify(value)}`
  })
}
