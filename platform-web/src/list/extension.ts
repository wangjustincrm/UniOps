// What another module adds to a list it does not own (FE §4.1.5, FD-20): columns read through a relation, and row
// actions. The list's module does not know the extension. The app's composition joins them with `extendPlacement`,
// placement by placement: nothing registers itself. An extension only adds; it cannot remove or replace what the
// list's own module defined.
import type { ComponentType } from 'react'

import type { ResourceDef } from '../defs/types'
import type { ListPlacement } from './placement'
import type { Relation } from './relation'

/** A column whose values are a field of a related record. Never sortable, filterable or searched: those belong to the
 *  list's own server query. */
export interface AddedColumn {
  /** `<module>.<name>`, so two modules never collide (A-5). */
  readonly name: string
  readonly label: string
  /** Without it the column is not shown and its data is not requested. The server checks again. */
  readonly permission: string | null
  readonly related: Relation<any>
  readonly show: string
}

export interface RowActionProps<TRecord> { readonly row: TRecord; readonly close: () => void }

/** A button on every row that opens a dialog with the module's own content. */
export interface RowAction<TRecord> {
  readonly name: string
  readonly label: string
  readonly permission: string | null
  readonly content: ComponentType<RowActionProps<TRecord>>
}

/** The list a contributor edits: entries are addressed by name. */
export interface AddList<T extends { readonly name: string }, TAnchor extends string> {
  add(item: T): void
  addAfter(anchor: TAnchor, item: T): void
  addBefore(anchor: TAnchor, item: T): void
}

type Own<T extends { readonly name: string }, M extends string> = Omit<T, 'name'> & { readonly name: `${M}.${string}` }

export interface ListExtension<TRecord> {
  readonly module: string
  readonly resource: ResourceDef<TRecord>
  readonly columns?: (list: AddList<AddedColumn, string>) => void
  readonly actions?: readonly RowAction<TRecord>[]
}

export function defineListExtension<TRecord, M extends string>(resource: ResourceDef<TRecord>, spec: {
  readonly module: M
  readonly columns?: (list: AddList<Own<AddedColumn, M>, (keyof TRecord & string) | `${string}.${string}`>) => void
  readonly actions?: readonly Own<RowAction<TRecord>, M>[]
}): ListExtension<TRecord> {
  return { resource, module: spec.module, columns: spec.columns as ListExtension<TRecord>['columns'], actions: spec.actions }
}

/** A placement plus what other modules add to it. Same id, columns, page size and fixed filter; the additions are
 *  checked here, at module scope. */
export function extendPlacement<TRecord, P extends string>(base: ListPlacement<TRecord, P>,
  extensions: readonly ListExtension<TRecord>[]): ListPlacement<TRecord, P> {
  const order: (string | AddedColumn)[] = [...base.order]
  const actions = [...base.actions]
  const problems = [...base.problems]
  const nameOf = (c: string | AddedColumn) => (typeof c === 'string' ? c : c.name)
  const claim = (module: string, name: string, taken: readonly string[]) => {
    if (!name.startsWith(`${module}.`)) throw new Error(`extension.name_prefix: ${base.id} ${name} must start with "${module}."`)
    if (taken.includes(name)) throw new Error(`extension.name_taken: ${base.id} ${name}`)
  }
  for (const ext of extensions) {
    if (ext.resource.key !== base.list.resource.key) throw new Error(`extension.resource: ${base.id} lists ${base.list.resource.key}, ${ext.module} extends ${ext.resource.key}`)
    const put = (item: AddedColumn, anchor?: string, offset = 0) => {
      claim(ext.module, item.name, order.map(nameOf))
      if (!item.related.resource.fields[item.show]) throw new Error(`view.field_unknown: ${item.related.resource.key}.${item.show}`)
      let at = order.length
      if (anchor !== undefined) {
        const i = order.findIndex((c) => nameOf(c) === anchor)
        // A column its own module removed must not stop the app: the addition goes last, and the app's test sees it (A-5).
        if (i < 0) problems.push(`view.prop_unknown: ${base.id} ${item.name} is placed next to "${anchor}", which is not there`)
        // never before the first column: that one names and opens the row
        else at = Math.max(1, i + offset)
      }
      order.splice(at, 0, item)
    }
    ext.columns?.({ add: (i) => put(i), addAfter: (a, i) => put(i, a, 1), addBefore: (a, i) => put(i, a) })
    for (const action of ext.actions ?? []) {
      claim(ext.module, action.name, actions.map((a) => a.name))
      actions.push(action)
    }
  }
  for (const p of problems.slice(base.problems.length)) console.warn(`[platform-web] ${p}`)
  return { ...base, order, actions, problems }
}
