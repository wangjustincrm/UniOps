import type { MarkDef, MarkFilter } from './Mark'

/** A mark the list can find: `mark('Overdue', { field: 'days_late', op: 'gt', value: '0' })` (see Mark). */
export const mark = (label: string, filter: Omit<MarkFilter, 'label'>): MarkDef => ({ label, filter: { ...filter, label } })

/** What a shown-only mark's tip says. */
export const SHOWN_ONLY_TIP = "Shown only: this can't be searched"
