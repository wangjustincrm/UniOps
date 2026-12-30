export const OPERATE = 'sales.order.operate'
/** The Sales Clerk's key (user 2026-12-14): new manual orders, and its own (sales-api own_orders.py). An operator holds
 *  it through sales.order.operate (usePermissions INCLUDED_IN). */
export const CREATE = 'sales.order.create'
/** The key a change of this manual order needs: its creator's sales.order.create, anyone else's sales.order.operate. */
export const draftKey = (o: { mine?: boolean }): string => (o.mine ? CREATE : OPERATE)
// What a refused submit says (user 2026-11-13: a manual order needs its carrier before it goes).
export const SUBMIT_ERRORS: Record<string, string> = {
  'order.carrier': 'Choose how it ships first: Edit draft → Ships by.',
  'order.carrier_express': 'Purolator Express is not offered: Edit draft → choose Purolator or LTL.',
  'order.lines_invalid': 'Fix every line first: Edit draft.',
}
