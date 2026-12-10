// A relation: the records of one resource that belong to the rows of another (a note of a category), read through the
// related resource's own list. Many rows are one request (`<by>:in:[…]`), never one request per row. The database of
// neither module joins the other's tables (D0-1); the join happens here.
import { useQuery } from '@tanstack/react-query'

import type { ResourceDef } from '../defs/types'
import type { SendOptions } from '../transport/send'
import { recordKeys } from './keys'
import type { ListFetch } from './placement'

/** Keys per request: keeps the URL well under the usual 8 KB limit of a proxy. */
const CHUNK = 50

export interface Relation<TRelated = unknown> {
  readonly resource: ResourceDef<TRelated>
  readonly fetch: ListFetch<TRelated>
  /** The related record's field that holds the row's key; at most one related record per key. */
  readonly by: string
}

export function defineRelation<TRelated>(resource: ResourceDef<TRelated>, fetch: ListFetch<TRelated>,
  spec: { readonly by: keyof TRelated & string }): Relation<TRelated> {
  if (!resource.source.filter.includes(spec.by) || !resource.fields[spec.by].ops.includes('in')) {
    throw new Error(`view.related_not_filterable: ${resource.key}.${spec.by} needs the list filter "in"`)
  }
  return { resource, fetch, by: spec.by }
}

/** Query of the related records of `ids`, as a map keyed by the row's key. Under the related resource's list keys, so
 *  saving a related record refreshes it. */
export function relatedQuery<TRelated>(relation: Relation<TRelated>, ids: readonly string[]) {
  const { resource, by } = relation
  return {
    queryKey: recordKeys.list(resource.key, { relatedBy: by, ids }),
    queryFn: async ({ signal }: { signal: AbortSignal }) => {
      const chunks: (readonly string[])[] = []
      for (let i = 0; i < ids.length; i += CHUNK) chunks.push(ids.slice(i, i + CHUNK))
      const parts = await Promise.all(chunks.map((part) => readChunk(relation, part, { signal })))
      return new Map(parts.flat())
    },
  }
}

async function readChunk<TRelated>({ resource, fetch, by }: Relation<TRelated>, ids: readonly string[], options: SendOptions) {
  const { pageSizes, maxPageSize } = resource.source.limits
  const size = pageSizes.find((s) => s >= ids.length) ?? maxPageSize
  const { items } = await fetch({ filter: [`${by}:in:${JSON.stringify(ids)}`], page: 1, size }, options)
  const found = items.map((item): [string, TRelated] => [String((item as Record<string, unknown>)[by]), item])
  // Two records for one key would show one of them as if it were the only one.
  if (new Set(found.map(([id]) => id)).size !== found.length) throw new Error(`view.related_not_single: ${resource.key}.${by}`)
  return found
}

/** The one related record of a row, or null. Read fresh every time it is mounted (a form needs the current version). */
export function useRelated<TRelated>(relation: Relation<TRelated>, id: string) {
  return useQuery({ ...relatedQuery(relation, [id]), select: (found) => found.get(id) ?? null, staleTime: Infinity, gcTime: 0 })
}
