// One record read by its key, under the key every form and action refreshes.
import { useQuery } from '@tanstack/react-query'

import type { ResourceDef } from '../defs/types'
import { recordKeys } from '../list/keys'
import type { SendOptions } from '../transport/send'

export function useRecord<TRecord>(resource: ResourceDef<TRecord>, api: { readonly get: (id: string, options?: SendOptions) => Promise<TRecord> },
  id: string | null) {
  return useQuery({
    queryKey: recordKeys.get(resource.key, id ?? ''),
    queryFn: ({ signal }) => api.get(id!, { signal }),
    enabled: id !== null,
  })
}
