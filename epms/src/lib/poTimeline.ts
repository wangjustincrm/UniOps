import type { ApiEvent } from '@/services/pr'

/**
 * The name on a PO's first timeline step, "Procurement Officer — <name>"
 * (product decision 18/11/2026, ISS-0273; the PR / PA / agreement timelines
 * already name their creator):
 * - a PO mirrored from NC reads "NC import" (its creator is the sync account);
 * - a PO from the PMS history import keeps the role only: its creator was
 *   reconstructed by the import, not recorded (its events are flagged
 *   `reconstructed`, or its approvals are 'imported');
 * - any other PO names the user who created it in EPMS.
 */
export function poCreatorLabel(
  creator: { name?: string | null; fromNc?: boolean } | undefined,
  events: readonly Pick<ApiEvent, 'kind' | 'reconstructed'>[],
): string | undefined {
  if (creator?.fromNc) return 'NC import'
  if (events.some((e) => e.reconstructed || e.kind === 'imported')) return undefined
  return creator?.name ?? undefined
}
