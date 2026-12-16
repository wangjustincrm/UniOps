import type { PpeItem, PpeRequest } from '@/services/api'

/** The sizes a visitor starts with (VMS-PR-041): M and shoe covers. */
export function blankPpeItem(visitorId: string): PpeItem {
  return {
    visitor_id: visitorId,
    clothing_size: 'M',
    footwear: 'shoe_covers',
    shoe_size: null,
  }
}

/** One item per visitor now on the visit: what was chosen for them, or the
 *  default sizes. The form shows these and the visit saves these, so a visitor
 *  added after "PPE needed" was ticked is never left out (ISS-0394). */
export function ppeItemsFor(request: PpeRequest, visitorIds: string[]): PpeItem[] {
  const byVisitor = new Map((request.items ?? []).map((it) => [it.visitor_id, it]))
  return visitorIds.map((id) => byVisitor.get(id) ?? blankPpeItem(id))
}
