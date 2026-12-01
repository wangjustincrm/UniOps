import { ArrowUpDown, Filter, Rows3 } from 'lucide-react'
import type { ChipKind } from '../primitives/ChipBar'

/** The kinds of a list's chips, defined once (the header's group button takes the group icon from here). */
export const QUERY_KINDS: Record<'filter' | 'group' | 'sort', ChipKind> = {
  filter: { icon: <Filter aria-hidden className="h-3 w-3" />, tone: 'border-primary-200 bg-primary-50 text-primary-700', order: 1, label: 'Search' },
  group: { icon: <Rows3 aria-hidden className="h-3 w-3" />, tone: 'border-neutral-300 bg-neutral-100 text-neutral-800', order: 2, label: 'Group', joiner: '›' },
  sort: { icon: <ArrowUpDown aria-hidden className="h-3 w-3" />, tone: 'border-neutral-200 bg-white text-neutral-600', order: 3, label: 'Sort' },
}
