import type { ReactNode } from 'react'
import { cn } from '../lib/cn'
import { Badge, type BadgeProps } from './shell'
import { SHOWN_ONLY_TIP } from './markDef'

/** A mark a list can find (user 2026-12-23: "if something is not searchable and it is only a label we need to show it
 *  differently"): what it is called, and the list filter that finds the rows carrying it. Declared once beside the
 *  list's columns; the cell shows it (`<Mark of={…}>`) and the column's search offers it (column meta `marks`). */
export interface MarkDef {
  label: string
  /** A filter on a /meta field of the list (a resource Filter; primitives do not import resource); its chip says `label`. */
  filter: MarkFilter
}
export interface MarkFilter { field: string; op: string; value: unknown; label?: string }

/** What a mark's `of` says — the one decision every label in a list cell makes:
 *  - a MarkDef: a mark the list can find (its column's search offers it);
 *  - 'column': the cell's own value of the column's field (the column's search finds it as it is);
 *  - null: shown only, nothing finds it — drawn grey and dashed, with a tip saying so. */
export type MarkOf = MarkDef | 'column' | null


/** A label in a list cell (never a plain Badge there: test markRule). Searchable: a coloured badge, as before. Shown
 *  only: grey, dashed, no fill, and its tip says it can't be searched — so nobody looks for it in the search. */
export function Mark({ of, tone = 'neutral', className, title, children }: {
  of: MarkOf
  tone?: BadgeProps['variant']
  className?: string
  title?: string
  children: ReactNode
}) {
  if (of === null) {
    return (
      <span data-mark="shown-only" title={title ? `${title} · ${SHOWN_ONLY_TIP}` : SHOWN_ONLY_TIP}
        className={cn('inline-flex items-center rounded-full border border-dashed border-neutral-300 px-2 py-0.5 text-xs font-medium text-neutral-500', className)}>
        {children}
      </span>
    )
  }
  return <span data-mark="searchable" title={title} className="inline-flex"><Badge variant={tone} className={className}>{children}</Badge></span>
}
