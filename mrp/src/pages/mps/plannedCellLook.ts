// How a Planned cell WITH production looks: its background and the first part
// of its tooltip. Kept out of ProductionMatrix.tsx so plannedCellLook.verify.ts
// can run it without React.

export const FROZEN_NOTE = 'Frozen — materials for this month are already purchased'

/** First match wins: an unmet demand is red wherever it is; a frozen month is
 *  grey like its empty cells, whatever else is true of it (ISS-0408,
 *  FR-PLN-02). */
export function plannedCellTone(cell: {
  gap: boolean
  isFrozen: boolean
  shortfall: boolean
  isMaintenance: boolean
}): string {
  if (cell.gap) return 'bg-danger-soft text-danger-fg'
  if (cell.isFrozen) return 'bg-surface-strong text-fg-secondary'
  if (cell.shortfall) return 'bg-warning-soft text-warning-fg'
  if (cell.isMaintenance) return 'bg-surface-strong text-fg-secondary'
  return 'bg-success-soft text-fg'
}

/** Joins the parts of a tooltip; a frozen cell says so first. */
export function plannedCellTitle(
  isFrozen: boolean, ...parts: (string | null | undefined)[]
): string | undefined {
  return [isFrozen ? FROZEN_NOTE : null, ...parts].filter(Boolean).join(' · ') || undefined
}
